/**
 * Punctual Cloudflare Worker Cron Trigger for Tiny Genius & Zinker pipelines.
 * Eliminates GitHub Actions' 4-6h schedule: lag by dispatching workflow_dispatch
 * at exact UTC minutes aligned to IST slot schedules (free tier: ~100k req/day).
 *
 * Required Worker secret:
 *   GH_DISPATCH_TOKEN  — fine-grained GitHub PAT with Actions: Read and write
 * Optional Worker vars (defaults in wrangler.toml):
 *   GH_OWNER, GH_REPO, GH_REF
 */

const SCHEDULE = [
  // Daily script preparation (05:47 & 07:47 IST = 00:17 & 02:17 UTC)
  { h: 0, m: 17, wf: "tiny_genius_pipeline.yml", inputs: { action: "create_scripts", slot: "all" } },
  { h: 2, m: 17, wf: "tiny_genius_pipeline.yml", inputs: { action: "create_scripts", slot: "all" } },
  { h: 0, m: 17, wf: "zinker_pipeline.yml", inputs: { action: "create_scripts", slot: "all" } },
  { h: 2, m: 17, wf: "zinker_pipeline.yml", inputs: { action: "create_scripts", slot: "all" } },

  // Tiny Genius regular Shorts slots (+1h retry pair; slot_1_0730 runs at 09:30/10:30 IST)
  { h: 4, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_1_0730", due_gate: "true" } },
  { h: 5, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_1_0730", due_gate: "true" } },
  { h: 7, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_2_1230", due_gate: "true" } },
  { h: 8, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_2_1230", due_gate: "true" } },
  { h: 11, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_4_1630", due_gate: "true" } },
  { h: 12, m: 0, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_4_1630", due_gate: "true" } },
  { h: 13, m: 30, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_5_1900", due_gate: "true" } },
  { h: 14, m: 30, wf: "tiny_genius_pipeline.yml", inputs: { action: "run_catchup", slot: "slot_5_1900", due_gate: "true" } },

  // Zinker regular Shorts slots (+1h retry pair)
  { h: 3, m: 30, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "morning_0900", due_gate: "true" } },
  { h: 4, m: 30, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "morning_0900", due_gate: "true" } },
  { h: 9, m: 0, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "afternoon_1430", due_gate: "true" } },
  { h: 10, m: 0, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "afternoon_1430", due_gate: "true" } },
  { h: 14, m: 30, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "evening_2000", due_gate: "true" } },
  { h: 15, m: 30, wf: "zinker_pipeline.yml", inputs: { action: "run_catchup", slot: "evening_2000", due_gate: "true" } },

  // Zinker Originals manga inventory/daily slot (11:30 IST = 06:00 UTC, between morning & afternoon Shorts)
  { h: 6, m: 0, wf: "zinker_originals.yml", inputs: { mode: "daily" }, sendTargetDate: false },

  // Weekly Sunday analytics (Sun 21:25 IST = 15:55 UTC)
  { h: 15, m: 55, dow: 0, wf: "weekly_sunday_analytics.yml", inputs: { channel: "all", dry_run: "false" }, sendTargetDate: false },

  // Daily long video step (22:20 IST = 16:50 UTC) & nightly bonus (23:00 IST = 17:30 UTC)
  { h: 16, m: 50, wf: "tiny_genius_pipeline.yml", inputs: { action: "long_step", slot: "all" } },
  { h: 16, m: 50, wf: "zinker_pipeline.yml", inputs: { action: "long_step", slot: "all" } },
  { h: 17, m: 30, wf: "tiny_genius_pipeline.yml", inputs: { action: "nightly", slot: "all" } },
  { h: 17, m: 30, wf: "zinker_pipeline.yml", inputs: { action: "nightly", slot: "all" } },

  // Zinker Originals weekly compilation (Sun 23:10 IST = 17:40 UTC; queues after nightly on zinker-pipeline)
  { h: 17, m: 40, dow: 0, wf: "zinker_originals.yml", inputs: { mode: "weekly" }, sendTargetDate: false },

  // Read-only health watchdog (08:43, 15:43, 21:43 IST); dispatch injects target_date (IST).
  { h: 3, m: 13, wf: "daily_watchdog.yml", inputs: {}, sendTargetDate: true },
  { h: 10, m: 13, wf: "daily_watchdog.yml", inputs: {}, sendTargetDate: true },
  { h: 16, m: 13, wf: "daily_watchdog.yml", inputs: {}, sendTargetDate: true },
];

function istDateString(date) {
  const ist = new Date(date.getTime() + 330 * 60 * 1000);
  return ist.toISOString().slice(0, 10);
}

async function dispatch(env, job, targetDate) {
  const url = `https://api.github.com/repos/${env.GH_OWNER}/${env.GH_REPO}/actions/workflows/${job.wf}/dispatches`;
  const inputs =
    job.sendTargetDate === false
      ? { ...job.inputs }
      : { ...job.inputs, target_date: targetDate };
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "shorts-punctual-scheduler/1.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: env.GH_REF || "main", inputs }),
  });
  console.log(
    JSON.stringify({
      workflow: job.wf,
      action: job.inputs.action || job.inputs.mode || (job.inputs.channel ? "sunday_analytics" : "watchdog"),
      slot: job.inputs.slot || "",
      target_date: job.sendTargetDate === false ? "" : targetDate,
      status: resp.status,
      ok: resp.ok,
    })
  );
  return resp.ok;
}

export default {
  async scheduled(controller, env) {
    if (!env.GH_DISPATCH_TOKEN) {
      throw new Error("Missing GH_DISPATCH_TOKEN secret");
    }
    const now = new Date(controller.scheduledTime);
    const h = now.getUTCHours();
    const m = now.getUTCMinutes();
    const dow = now.getUTCDay();
    const targetDate = istDateString(now);
    const due = SCHEDULE.filter(
      (j) => j.h === h && j.m === m && (j.dow === undefined || j.dow === dow)
    );
    if (!due.length) return;
    const results = await Promise.all(due.map((j) => dispatch(env, j, targetDate)));
    if (results.some((ok) => !ok)) {
      throw new Error("One or more GitHub workflow dispatches failed");
    }
  },
};
