import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

const ALLOWED_EMAIL = (
  Deno.env.get("SUPABASE_ADMIN_EMAIL") || "tiny.genius.tiny@gmail.com"
).trim().toLowerCase();

const ALLOWED_OWNER = "manitejagaddam";
const ALLOWED_REPO = "tiny-genius-shorts";
const ALLOWED_WORKFLOW = "tiny_genius_pipeline.yml";
const PINNED_REF = "main";

const DEFAULT_ORIGINS = [
  "https://tiny-genius-shorts.manitejagaddam.workers.dev",
  "http://localhost:5173",
  "http://127.0.0.1:8787",
  "http://localhost:8787",
];

const ALLOWED_ORIGINS = new Set(
  [
    ...DEFAULT_ORIGINS,
    ...(Deno.env.get("ALLOWED_ORIGINS") || "").split(","),
    Deno.env.get("STUDIO_ORIGIN") || "",
  ]
    .map((s) => s.trim().replace(/\/+$/, ""))
    .filter(Boolean)
);

const ALLOWED_ACTIONS = new Set([
  "run_catchup",
  "run_slot",
  "schedule_days",
  "sync_playlists",
  "replenish_playlists",
  "preflight",
  "dry_run",
  "generate_poster",
  "regenerate_ep",
  "collect_analytics",
  "sunday_analytics",
  "prepare_script_batch",
  "trend_daily",
  "token_health",
]);

const ALLOWED_SLOTS = new Set([
  "all",
  "morning",
  "afternoon",
  "slot_1_0730",
  "slot_4_1630",
  "slot_5_1900",
]);

const ALLOWED_IG_MODES = new Set(["queue", "publish_now", "skip"]);
const ALLOWED_BOOLS = new Set(["true", "false"]);

function buildCorsHeaders(req: Request): { headers: Record<string, string>; originAllowed: boolean } {
  const rawOrigin = (req.headers.get("Origin") || "").trim().replace(/\/+$/, "");
  const headers: Record<string, string> = {
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
    Vary: "Origin",
  };
  if (!rawOrigin) {
    return { headers, originAllowed: true };
  }
  const originAllowed = ALLOWED_ORIGINS.has(rawOrigin);
  if (originAllowed) {
    headers["Access-Control-Allow-Origin"] = rawOrigin;
  }
  return { headers, originAllowed };
}

function jsonResponse(body: unknown, status = 200, corsHeaders: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

function validateWorkflowInputs(raw: unknown): { ok: true; inputs: Record<string, string> } | { ok: false; error: string } {
  const src = raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
  const action = String(src.action ?? "run_catchup").trim();
  if (!ALLOWED_ACTIONS.has(action)) {
    return { ok: false, error: "Invalid workflow action." };
  }

  const slot = String(src.slot ?? "all").trim();
  if (!ALLOWED_SLOTS.has(slot)) {
    return { ok: false, error: "Invalid workflow slot." };
  }

  const igScheduleMode = String(src.ig_schedule_mode ?? "queue").trim();
  if (!ALLOWED_IG_MODES.has(igScheduleMode)) {
    return { ok: false, error: "Invalid ig_schedule_mode." };
  }

  const dryRun = String(src.dry_run ?? "false").trim().toLowerCase();
  if (!ALLOWED_BOOLS.has(dryRun)) {
    return { ok: false, error: "Invalid dry_run flag." };
  }

  const day = String(src.day ?? "").trim();
  if (day !== "" && (!/^\d{1,3}$/.test(day) || Number(day) < 1 || Number(day) > 365)) {
    return { ok: false, error: "Invalid day parameter." };
  }

  const date = String(src.date ?? "").trim();
  if (date !== "" && !/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    return { ok: false, error: "Invalid date parameter (expected YYYY-MM-DD)." };
  }

  const scheduleDays = String(src.schedule_days ?? "").trim();
  if (scheduleDays !== "" && (!/^\d{1,2}$/.test(scheduleDays) || Number(scheduleDays) < 1 || Number(scheduleDays) > 30)) {
    return { ok: false, error: "Invalid schedule_days parameter (1-30)." };
  }

  const out: Record<string, string> = {
    action,
    day,
    date,
    slot,
    schedule_days: scheduleDays,
    ig_schedule_mode: igScheduleMode,
    dry_run: dryRun,
  };

  if (src.ep !== undefined && String(src.ep).trim() !== "") {
    const ep = String(src.ep).trim();
    if (!/^\d{1,6}$/.test(ep) || Number(ep) < 1) {
      return { ok: false, error: "Invalid ep parameter." };
    }
    out.ep = ep;
  }

  if (src.force !== undefined) {
    const force = String(src.force).trim().toLowerCase();
    if (!ALLOWED_BOOLS.has(force)) {
      return { ok: false, error: "Invalid force flag." };
    }
    out.force = force;
  }

  if (src.due_gate !== undefined) {
    const dueGate = String(src.due_gate).trim().toLowerCase();
    if (!ALLOWED_BOOLS.has(dueGate)) {
      return { ok: false, error: "Invalid due_gate flag." };
    }
    out.due_gate = dueGate;
  }

  return { ok: true, inputs: out };
}

Deno.serve(async (req: Request) => {
  const { headers: corsHeaders, originAllowed } = buildCorsHeaders(req);
  if (!originAllowed) {
    return jsonResponse({ error: "Origin not allowed." }, 403, corsHeaders);
  }
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }
  if (req.method !== "POST") {
    return jsonResponse({ error: "Method not allowed." }, 405, corsHeaders);
  }

  try {
    const authHeader = req.headers.get("Authorization") || "";
    if (!authHeader.startsWith("Bearer ")) {
      return jsonResponse({ error: "Missing Bearer authorization token." }, 401, corsHeaders);
    }

    const supabaseUrl = Deno.env.get("SUPABASE_URL") || "";
    const supabaseAnonKey =
      Deno.env.get("SUPABASE_ANON_KEY") ||
      Deno.env.get("SUPABASE_PUBLISHABLE_KEY") ||
      "";

    const supabase = createClient(supabaseUrl, supabaseAnonKey, {
      global: { headers: { Authorization: authHeader } },
    });

    const {
      data: { user },
      error: authErr,
    } = await supabase.auth.getUser();

    if (authErr || !user) {
      return jsonResponse({ error: "Unauthorized session." }, 401, corsHeaders);
    }

    const userEmail = (user.email || "").trim().toLowerCase();
    const isConfirmed = Boolean(user.email_confirmed_at || (user as { confirmed_at?: string }).confirmed_at);
    if (userEmail !== ALLOWED_EMAIL || user.is_anonymous === true || !isConfirmed) {
      return jsonResponse({ error: "Forbidden: verified creator account required." }, 403, corsHeaders);
    }

    const ghPat = (Deno.env.get("GITHUB_ACTIONS_PAT") || "").trim();
    if (!ghPat) {
      return jsonResponse(
        {
          error: "Server dispatch secret is not configured.",
          code: "MISSING_GITHUB_SECRET",
        },
        412,
        corsHeaders
      );
    }

    const payload = await req.json().catch(() => null);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      return jsonResponse({ error: "Invalid JSON payload." }, 400, corsHeaders);
    }

    const p = payload as Record<string, unknown>;
    const op = String(p.op || "dispatch").trim();
    const owner = String(p.owner || ALLOWED_OWNER).trim();
    const repo = String(p.repo || ALLOWED_REPO).trim();
    const workflow = String(p.workflow || ALLOWED_WORKFLOW).trim();

    if (owner !== ALLOWED_OWNER || repo !== ALLOWED_REPO || workflow !== ALLOWED_WORKFLOW) {
      return jsonResponse({ error: "Repository or workflow is not allowlisted." }, 403, corsHeaders);
    }
    if (p.ref !== undefined && String(p.ref).trim() !== "" && String(p.ref).trim() !== PINNED_REF) {
      return jsonResponse({ error: "Workflow ref is pinned to main." }, 400, corsHeaders);
    }

    const ghHeaders = {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${ghPat}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "tiny-genius-supabase-edge",
    };

    if (op === "runs") {
      const ghRes = await fetch(
        `https://api.github.com/repos/${ALLOWED_OWNER}/${ALLOWED_REPO}/actions/runs?per_page=15`,
        { headers: ghHeaders }
      );
      if (!ghRes.ok) {
        return jsonResponse(
          { error: `GitHub runs request failed (${ghRes.status}).` },
          ghRes.status >= 500 ? 502 : ghRes.status,
          corsHeaders
        );
      }
      const data = await ghRes.json().catch(() => ({}));
      return jsonResponse({ ok: true, workflow_runs: data.workflow_runs || [] }, 200, corsHeaders);
    }

    if (op === "dispatch") {
      const validated = validateWorkflowInputs(p.inputs);
      if (!validated.ok) {
        return jsonResponse({ error: validated.error }, 400, corsHeaders);
      }
      const ghRes = await fetch(
        `https://api.github.com/repos/${ALLOWED_OWNER}/${ALLOWED_REPO}/actions/workflows/${ALLOWED_WORKFLOW}/dispatches`,
        {
          method: "POST",
          headers: { ...ghHeaders, "Content-Type": "application/json" },
          body: JSON.stringify({
            ref: PINNED_REF,
            inputs: validated.inputs,
          }),
        }
      );

      if (!ghRes.ok) {
        return jsonResponse(
          { error: `GitHub workflow dispatch failed (${ghRes.status}).` },
          ghRes.status >= 500 ? 502 : ghRes.status,
          corsHeaders
        );
      }

      return jsonResponse({ ok: true, mode: "supabase_edge" }, 200, corsHeaders);
    }

    return jsonResponse({ error: "Unsupported operation." }, 400, corsHeaders);
  } catch {
    return jsonResponse({ error: "Internal dispatch error." }, 500, corsHeaders);
  }
});
