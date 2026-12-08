import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";
import { corsHeaders } from "jsr:@supabase/supabase-js@2/cors";

const ALLOWED_EMAIL = (
  Deno.env.get("SUPABASE_ADMIN_EMAIL") || "tiny.genius.tiny@gmail.com"
).trim().toLowerCase();

const ALLOWED_OWNER = "manitejagaddam";
const ALLOWED_REPO = "tiny-genius-shorts";
const ALLOWED_WORKFLOW = "tiny_genius_pipeline.yml";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders });
  }

  try {
    const authHeader = req.headers.get("Authorization") || "";
    if (!authHeader.startsWith("Bearer ")) {
      return jsonResponse({ error: "Missing Bearer authorization token." }, 401);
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
      return jsonResponse({ error: "Unauthorized session." }, 401);
    }

    if ((user.email || "").trim().toLowerCase() !== ALLOWED_EMAIL) {
      return jsonResponse({ error: "Forbidden: creator account mismatch." }, 403);
    }

    const ghPat = (Deno.env.get("GITHUB_ACTIONS_PAT") || "").trim();
    if (!ghPat) {
      return jsonResponse(
        {
          error:
            "GITHUB_ACTIONS_PAT secret is not set in Supabase Edge Function Secrets yet.",
          code: "MISSING_GITHUB_SECRET",
        },
        412
      );
    }

    const payload = await req.json().catch(() => ({}));
    const op = String(payload?.op || "dispatch");
    const owner = String(payload?.owner || ALLOWED_OWNER).trim();
    const repo = String(payload?.repo || ALLOWED_REPO).trim();
    const workflow = String(payload?.workflow || ALLOWED_WORKFLOW).trim();
    const ref = String(payload?.ref || "main").trim();

    if (owner !== ALLOWED_OWNER || repo !== ALLOWED_REPO || workflow !== ALLOWED_WORKFLOW) {
      return jsonResponse({ error: "Repository or workflow is not allowlisted." }, 403);
    }

    const ghHeaders = {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${ghPat}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "tiny-genius-supabase-edge",
    };

    if (op === "runs") {
      const ghRes = await fetch(
        `https://api.github.com/repos/${owner}/${repo}/actions/runs?per_page=15`,
        { headers: ghHeaders }
      );
      const text = await ghRes.text();
      if (!ghRes.ok) {
        return jsonResponse(
          { error: `GitHub runs error (${ghRes.status}): ${text}` },
          ghRes.status
        );
      }
      const data = JSON.parse(text || "{}");
      return jsonResponse({ ok: true, workflow_runs: data.workflow_runs || [] });
    }

    if (op === "dispatch") {
      const inputs = payload?.inputs || {};
      const ghRes = await fetch(
        `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflow}/dispatches`,
        {
          method: "POST",
          headers: { ...ghHeaders, "Content-Type": "application/json" },
          body: JSON.stringify({
            ref,
            inputs: {
              action: String(inputs.action || "run_catchup"),
              day: String(inputs.day ?? ""),
              date: String(inputs.date ?? ""),
              slot: String(inputs.slot || "all"),
              schedule_days: String(inputs.schedule_days ?? ""),
              ig_schedule_mode: String(inputs.ig_schedule_mode || "queue"),
              dry_run: String(inputs.dry_run || "false"),
            },
          }),
        }
      );

      if (!ghRes.ok) {
        const errText = await ghRes.text();
        return jsonResponse(
          {
            error: `GitHub dispatch failed (${ghRes.status}): ${errText}`,
          },
          ghRes.status
        );
      }

      return jsonResponse({ ok: true, mode: "supabase_edge" });
    }

    return jsonResponse({ error: `Unsupported operation: ${op}` }, 400);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return jsonResponse({ error: msg }, 500);
  }
});
