// One Cloudflare timer owns primary dispatch and one receipt-gated retry.
// UTC times, paired with the individual slot instead of a channel-wide count.
function dailySlots(entries) {
  const slots = {"00:15": {action: "create_scripts", ist: "05:45"}};
  for (const [index, [start, retry, slot]] of entries.entries()) {
    for (const time of [start, retry]) {
      const ms = Date.parse("2000-01-01T" + time + ":00Z") + 19800000;
      slots[time] = {slot, due: index + 1, retry: time === retry,
        ist: new Date(ms).toISOString().slice(11,16)};
    }
  }
  return slots;
}
const TINY_GENIUS_UTC_SLOTS = dailySlots([
  ["02:00","03:00","slot_1_0730"],
  ["07:00","08:00","slot_2_1230"],
  ["11:00","12:00","slot_4_1630"],
  ["13:30","14:30","slot_5_1900"],
]);
const ZINKER_UTC_SLOTS = dailySlots([
  ["03:30","04:30","morning_0900"],
  ["09:00","10:00","afternoon_1430"],
  ["14:30","15:30","evening_2000"],
]);

const DEDUPE_WINDOW_MIN = 25;
const TRIGGER_COOLDOWN_MS = 10_000;
const _recentTriggers = new Map();

const ALLOWED_ACTIONS = new Set([
  "run_catchup",
  "run_slot",
  "render_only",
  "schedule_days",
  "sync_playlists",
  "replenish_playlists",
  "preflight",
  "auth_check",
  "dry_run",
  "regenerate_ep",
  "collect_analytics",
  "sunday_analytics",
  "prepare_script_batch",
  "trend_daily",
  "token_health",
  "create_scripts",
  "long_step",
  "long_prep",
  "long_publish",
  "long_status",
]);

const ALLOWED_SLOTS = new Set([
  "all",
  "morning",
  "afternoon",
  "slot_1_0730",
  "slot_2_1230",
  "slot_2_1030",
  "slot_3_1330",
  "slot_4_1630",
  "slot_5_1900",
  "slot_6_2100",
  "morning_0900",
  "afternoon_1430",
  "evening_2000",
]);

const IGNORED_RUN_TITLE_RE = /\b(dry[-_ ]?run|preflight|auth[-_ ]?check|token[-_ ]?health)\b/i;

function timingSafeEqual(a, b) {
  const enc = new TextEncoder();
  const ba = enc.encode(String(a || ""));
  const bb = enc.encode(String(b || ""));
  const maxLen = Math.max(ba.length, bb.length);
  let diff = ba.length ^ bb.length;
  for (let i = 0; i < maxLen; i += 1) {
    diff |= (ba[i] || 0) ^ (bb[i] || 0);
  }
  return diff === 0;
}

function authorizeBearerRequest(request, env) {
  const secret = (env.CRON_TRIGGER_SECRET || "").trim();
  if (!secret) {
    return jsonResponse({ ok: false, error: "CRON_TRIGGER_SECRET is not configured." }, 403);
  }
  const auth = request.headers.get("Authorization") || "";
  if (!timingSafeEqual(auth, `Bearer ${secret}`)) {
    return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
  }
  return null;
}

/**
 * Return true if `workflowFile` already has a valid scheduled/catchup run created in `windowMin` minutes.
 * Ignores failed/cancelled runs and dry_run/preflight/token_health runs. Fail-open on API errors.
 */
export async function hasRecentRun(env, workflowFile, windowMin = DEDUPE_WINDOW_MIN, nowMs = Date.now()) {
  try {
    const owner = (env.GITHUB_OWNER || "manitejagaddam").trim();
    const repo = (env.GITHUB_REPO || "tiny-genius-shorts").trim();
    const token = (env.GITHUB_TOKEN || "").trim();
    if (!token) return false;
    const since = new Date(nowMs - windowMin * 60 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const url =
      `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${encodeURIComponent(workflowFile)}` +
      `/runs?per_page=10&created=${encodeURIComponent(">=" + since)}`;
    const resp = await fetch(url, {
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "User-Agent": "TinyGenius-Zinker-Cloudflare-Cron/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
      },
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    const runs = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
    return runs.some((run) => {
      if (!run) return false;
      if (run.event !== "schedule" && run.event !== "workflow_dispatch") return false;
      if (run.status === "completed" || run.conclusion) {
        return false;
      }
      if (IGNORED_RUN_TITLE_RE.test(String(run.display_title || run.name || ""))) {
        return false;
      }
      return true;
    });
  } catch (_err) {
    return false;
  }
}

export function utcKeyFromTimestamp(ms) {
  return new Date(ms).toISOString().slice(11, 16);
}

export function needsRetry(episodes, ms, due) {
  const ist = t => new Date(t + 19800000).toISOString().slice(0, 10);
  const today = ist(ms);
  const delivered = new Set();
  for (const e of episodes) {
    if (!e.youtube_url || e.slot === "bonus_2300") continue;
    const stamp = Date.parse(e.youtube_scheduled_at || e.youtube_uploaded_at || e.last_uploaded_at);
    if (Number.isFinite(stamp) && ist(stamp) === today) delivered.add(e.youtube_url);
  }
  return delivered.size < due;
}

async function missing(env, job, ms) {
  const url = job.channel === "tiny_genius" ? env.TINY_GENIUS_COUNTER : env.ZINKER_COUNTER;
  if (!url) throw new Error("Missing private receipt counter");
  const response = await fetch(url, {cache: "no-store", redirect: "error"}).catch(() => null);
  if (!response?.ok) throw new Error("Receipt check unavailable");
  const day = new Date(ms + 19800000).toISOString().slice(0, 10);
  const receipts = await response.json();
  const slots = receipts.slots?.[day];
  if (Array.isArray(slots)) return !slots.includes(job.slot);
  const count = receipts[day] ?? 0;
  if (!Number.isInteger(count) || count < 0) throw new Error("Invalid receipt count");
  return count < job.due;
}

export function resolveSchedulesForUtcKey(utcKey, channelMode = "both") {
  const mode = String(channelMode || "both").trim().toLowerCase();
  const jobs = [];
  if ((mode === "tiny_genius" || mode === "both") && TINY_GENIUS_UTC_SLOTS[utcKey]) {
    jobs.push({
      channel: "tiny_genius",
      workflowEnvKey: "TINY_GENIUS_WORKFLOW",
      defaultWorkflow: "tiny_genius_pipeline.yml",
      ...TINY_GENIUS_UTC_SLOTS[utcKey],
    });
  }
  if ((mode === "zinker" || mode === "both") && ZINKER_UTC_SLOTS[utcKey]) {
    jobs.push({
      channel: "zinker",
      workflowEnvKey: "ZINKER_WORKFLOW",
      defaultWorkflow: "zinker_pipeline.yml",
      ...ZINKER_UTC_SLOTS[utcKey],
    });
  }
  return jobs;
}

export async function dispatchWorkflow(env, workflowFile, inputs) {
  const owner = (env.GITHUB_OWNER || "manitejagaddam").trim();
  const repo = (env.GITHUB_REPO || "tiny-genius-shorts").trim();
  const ref = (env.GITHUB_REF || "main").trim();
  const token = (env.GITHUB_TOKEN || "").trim();

  if (!token) {
    throw new Error("Missing GITHUB_TOKEN secret in Cloudflare Worker environment.");
  }

  const url = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${encodeURIComponent(
    workflowFile
  )}/dispatches`;

  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "User-Agent": "TinyGenius-Zinker-Cloudflare-Cron/1.0",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref, inputs }),
  });

  if (!resp.ok) {
    const errText = (await resp.text()).slice(0, 300);
    throw new Error(`GitHub dispatch failed for ${workflowFile} (${resp.status}): ${errText}`);
  }
  return { workflowFile, status: resp.status, inputs };
}

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload, null, 2), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

export default {
  async scheduled(event, env, ctx) {
    const channelMode = String(env.SCHEDULE_MODE || env.CHANNEL_MODE || "both").trim().toLowerCase();
    const utcKey = utcKeyFromTimestamp(event.scheduledTime);
    const jobs = resolveSchedulesForUtcKey(utcKey, channelMode);

    if (jobs.length === 0) {
      console.log(`[cron] ${utcKey} UTC (${channelMode}): no slot scheduled.`);
      return;
    }

    const work = Promise.allSettled(
      jobs.map(async (job) => {
        const wf = env[job.workflowEnvKey] || job.defaultWorkflow;
        if (job.action === "create_scripts") {
          return dispatchWorkflow(env, wf, {action:job.action, slot:"all", dry_run:"false"});
        }
        // The runner also checks current receipts. A counter outage must not
        // prevent the primary job from starting.
        if (!(await missing(env, job, event.scheduledTime).catch(() => true))) return;
        if (job.retry && await hasRecentRun(env, wf, 60, event.scheduledTime || Date.now())) {
          console.log(`[cron] ${utcKey} UTC (${job.ist}): ${job.channel} has an active run -> skipping duplicate dispatch.`);
          return { workflowFile: wf, skipped: "recent_run" };
        }
        console.log(`[cron] ${utcKey} UTC (${job.ist}): triggering ${job.channel} -> ${wf} (due=${job.due})`);
        return dispatchWorkflow(env, wf, {
          action: job.action || "run_catchup",
          slot: job.slot,
          dry_run: "false",
          due_gate: "true",
        });
      })
    ).then((results) => {
      for (const r of results) {
        if (r.status === "rejected") {
          console.error("[cron] Dispatch error:", r.reason?.message || r.reason);
        } else if (r.value) {
          console.log("[cron] Dispatched OK:", JSON.stringify(r.value));
        }
      }
    });

    ctx.waitUntil(work);
  },

  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (url.pathname === "/api/cron/status" && request.method === "GET") {
      const authErr = authorizeBearerRequest(request, env);
      if (authErr) return authErr;
      const mode = String(env.SCHEDULE_MODE || env.CHANNEL_MODE || "both").trim().toLowerCase();
      const schedules = {};
      if (mode === "tiny_genius" || mode === "both") {
        schedules.tiny_genius = TINY_GENIUS_UTC_SLOTS;
      }
      if (mode === "zinker" || mode === "both") {
        schedules.zinker = ZINKER_UTC_SLOTS;
      }
      return jsonResponse({
        ok: true,
        channel_mode: mode,
        repo: `${env.GITHUB_OWNER || "manitejagaddam"}/${env.GITHUB_REPO || "tiny-genius-shorts"}`,
        github_token_configured: Boolean((env.GITHUB_TOKEN || "").trim()),
        schedules_utc: schedules,
      });
    }

    if (url.pathname === "/api/cron/trigger" && request.method === "POST") {
      const authErr = authorizeBearerRequest(request, env);
      if (authErr) return authErr;

      let body = {};
      try {
        body = await request.json();
      } catch {
        body = {};
      }
      const mode = String(env.CHANNEL_MODE || "both").trim().toLowerCase();
      const target = String(body.channel || (mode === "both" ? "both" : mode)).trim().toLowerCase();
      const slot = String(body.slot || "all").trim();
      const dryRun = body.dry_run ? "true" : "false";
      const action = String(body.action || "run_catchup").trim();

      if (!ALLOWED_ACTIONS.has(action)) {
        return jsonResponse({ ok: false, error: `Unsupported action '${action}'.` }, 400);
      }
      if (!ALLOWED_SLOTS.has(slot)) {
        return jsonResponse({ ok: false, error: `Unsupported slot '${slot}'.` }, 400);
      }
      if (mode !== "both" && target !== mode) {
        return jsonResponse({ ok: false, error: `This worker is isolated to channel '${mode}'.` }, 403);
      }

      const rateKey = `${target}:${action}:${slot}:${dryRun}`;
      const nowMs = Date.now();
      const lastHit = _recentTriggers.get(rateKey) || 0;
      if (nowMs - lastHit < TRIGGER_COOLDOWN_MS) {
        return jsonResponse(
          { ok: false, error: "Trigger rate-limited; retry after cooldown." },
          429
        );
      }
      _recentTriggers.set(rateKey, nowMs);
      if (_recentTriggers.size > 100) {
        for (const [k, ts] of _recentTriggers.entries()) {
          if (nowMs - ts >= TRIGGER_COOLDOWN_MS) _recentTriggers.delete(k);
        }
      }

      const dispatches = [];
      if (target === "tiny_genius" || target === "both") {
        dispatches.push(
          dispatchWorkflow(env, env.TINY_GENIUS_WORKFLOW || "tiny_genius_pipeline.yml", {
            action,
            slot,
            dry_run: dryRun,
          })
        );
      }
      if (target === "zinker" || target === "both") {
        dispatches.push(
          dispatchWorkflow(env, env.ZINKER_WORKFLOW || "zinker_pipeline.yml", {
            action,
            slot,
            dry_run: dryRun,
          })
        );
      }
      if (dispatches.length === 0) {
        return jsonResponse({ ok: false, error: "Invalid channel (use tiny_genius, zinker, or both)." }, 400);
      }

      try {
        const results = await Promise.all(dispatches);
        return jsonResponse({ ok: true, dispatched: results });
      } catch (err) {
        return jsonResponse({ ok: false, error: err?.message || String(err) }, 502);
      }
    }

    if (env.ASSETS) {
      return env.ASSETS.fetch(request);
    }
    return new Response("Tiny Genius & Zinker Cloudflare Cron Worker is active.", { status: 200 });
  },
};
