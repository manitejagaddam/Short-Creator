/**
 * Cloudflare Worker Cron Dispatcher + Static Studio Asset Server
 *
 * Uses periodic Cron Triggers to dispatch GitHub Actions `run_catchup`:
 *   - Tiny Genius (`tinygenius/wrangler.jsonc`, every 2 hours at :00 UTC):
 *       Active IST catch-up ticks at 02:00..18:00 UTC (07:30..23:30 IST),
 *       covering all 6 daily slots (07:30, 10:30, 13:30, 16:30, 19:00, 21:00 IST).
 *   - Zinker (`zinker/wrangler.jsonc`, every 3 hours at :00 UTC):
 *       Active IST catch-up ticks at 06:00..18:00 UTC (11:30..23:30 IST),
 *       covering all 3 daily slots (09:00, 14:30, 20:00 IST).
 *
 * De-duplication (IMPORTANT): the GitHub workflows ALSO have native `schedule:` crons
 * (tiny: 02:04/05:04/08:04/11:04/13:34/15:34 UTC; zinker: 03:17/08:47/14:47 UTC). This worker's ticks
 * therefore overlap the same slots. To avoid dispatching the same slot twice, `scheduled()` first asks
 * GitHub whether the target workflow already has a run created within `DEDUPE_WINDOW_MIN` minutes
 * (any event: schedule / workflow_dispatch) and skips the dispatch if so. The lookup is fail-open
 * (an API error still dispatches). A native cron that fires AFTER this worker's tick cannot be
 * seen here, so it still runs -- but the workflow's early "anything due?" gate
 * (`core/scripts/due_check.py`, enabled for these dispatches via `due_gate: "true"`) makes that second
 * run finish in seconds without installing Playwright/ffmpeg when nothing is due.
 * NOTE: `due_gate` must exist as a workflow_dispatch input (added to tiny_genius_pipeline.yml and
 * zinker_pipeline.yml); redeploy this worker only after those workflow changes are on the default branch,
 * otherwise GitHub rejects the dispatch with HTTP 422.
 *
 * Required Wrangler Secret:
 *   - `GITHUB_TOKEN`: Fine-grained PAT with `Actions: Read & Write` on the repo.
 * Optional Wrangler Secret:
 *   - `CRON_TRIGGER_SECRET`: Bearer token for manual HTTP `POST /api/cron/trigger`.
 */

const TINY_GENIUS_UTC_SLOTS = {
  "02:00": { slot: "catchup_0730", ist: "07:30 IST" },
  "04:00": { slot: "catchup_0930", ist: "09:30 IST" },
  "06:00": { slot: "catchup_1130", ist: "11:30 IST" },
  "08:00": { slot: "catchup_1330", ist: "13:30 IST" },
  "10:00": { slot: "catchup_1530", ist: "15:30 IST" },
  "12:00": { slot: "catchup_1730", ist: "17:30 IST" },
  "14:00": { slot: "catchup_1930", ist: "19:30 IST" },
  "16:00": { slot: "catchup_2130", ist: "21:30 IST" },
  "18:00": { slot: "catchup_2330", ist: "23:30 IST" },
};

const ZINKER_UTC_SLOTS = {
  "06:00": { slot: "catchup_1130", ist: "11:30 IST" },
  "09:00": { slot: "catchup_1430", ist: "14:30 IST" },
  "12:00": { slot: "catchup_1730", ist: "17:30 IST" },
  "15:00": { slot: "catchup_2030", ist: "20:30 IST" },
  "18:00": { slot: "catchup_2330", ist: "23:30 IST" },
};

const DEDUPE_WINDOW_MIN = 25;

/**
 * Return true if `workflowFile` already has a run created in the last `windowMin` minutes.
 * Fail-open: any error (rate limit, network) returns false so the dispatch still happens.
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
      `/runs?per_page=5&created=${encodeURIComponent(">=" + since)}`;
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
    return Number(data.total_count || 0) > 0;
  } catch (_err) {
    return false;
  }
}

export function utcKeyFromTimestamp(scheduledTime) {
  const d = new Date(scheduledTime || Date.now());
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const rawMin = d.getUTCMinutes();
  // Snap jittered seconds/minutes to nearest :00 or :30 slot boundary
  const snappedMin = rawMin < 15 || rawMin >= 45 ? "00" : "30";
  const adjDate = new Date(d.getTime());
  if (rawMin >= 45) {
    adjDate.setUTCHours(adjDate.getUTCHours() + 1);
  }
  const finalHh = String(adjDate.getUTCHours()).padStart(2, "0");
  return `${finalHh}:${snappedMin}`;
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
    const channelMode = String(env.CHANNEL_MODE || "both").trim().toLowerCase();
    const utcKey = utcKeyFromTimestamp(event.scheduledTime);
    const jobs = resolveSchedulesForUtcKey(utcKey, channelMode);

    if (jobs.length === 0) {
      console.log(`[cron] ${utcKey} UTC (${channelMode}): no slot scheduled.`);
      return;
    }

    const work = Promise.allSettled(
      jobs.map(async (job) => {
        const wf = env[job.workflowEnvKey] || job.defaultWorkflow;
        if (await hasRecentRun(env, wf, DEDUPE_WINDOW_MIN, event.scheduledTime || Date.now())) {
          console.log(`[cron] ${utcKey} UTC (${job.ist}): ${job.channel} already ran in the last ${DEDUPE_WINDOW_MIN}m -> skipping duplicate dispatch.`);
          return { workflowFile: wf, skipped: "recent_run" };
        }
        console.log(`[cron] ${utcKey} UTC (${job.ist}): triggering ${job.channel} -> ${wf} (slot=${job.slot})`);
        return dispatchWorkflow(env, wf, {
          action: "run_catchup",
          slot: "all",
          dry_run: "false",
          due_gate: "true",
        });
      })
    ).then((results) => {
      for (const r of results) {
        if (r.status === "rejected") {
          console.error("[cron] Dispatch error:", r.reason?.message || r.reason);
        } else {
          console.log("[cron] Dispatched OK:", JSON.stringify(r.value));
        }
      }
    });

    ctx.waitUntil(work);
  },

  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (url.pathname === "/api/cron/status" && request.method === "GET") {
      const mode = String(env.CHANNEL_MODE || "both").trim().toLowerCase();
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
      const secret = (env.CRON_TRIGGER_SECRET || "").trim();
      if (!secret) {
        return jsonResponse({ ok: false, error: "CRON_TRIGGER_SECRET is not configured." }, 403);
      }
      const auth = request.headers.get("Authorization") || "";
      if (auth !== `Bearer ${secret}`) {
        return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
      }

      let body = {};
      try {
        body = await request.json();
      } catch {
        body = {};
      }
      const mode = String(env.CHANNEL_MODE || "both").trim().toLowerCase();
      const target = String(body.channel || (mode === "both" ? "both" : mode)).toLowerCase();
      const slot = String(body.slot || "all");
      const dryRun = body.dry_run ? "true" : "false";
      const action = String(body.action || "run_catchup");

      if (mode !== "both" && target !== mode) {
        return jsonResponse({ ok: false, error: `This worker is isolated to channel '${mode}'.` }, 403);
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
