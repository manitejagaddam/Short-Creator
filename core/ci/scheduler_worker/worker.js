import { reserve, reconcile, used } from "./budget.js";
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

export const SCHEDULE = [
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

  // Single recovery opportunity after the daily serial, in parallel with Tiny Genius.
  { h: 7, m: 0, wf: "zinker_originals.yml", inputs: { mode: "daily" }, sendTargetDate: false },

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
  if (inputs.mode || inputs.channel) inputs.scheduler_date = targetDate;
  const resp = await fetch(url, {
    signal: AbortSignal.timeout(7000),
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2026-03-10",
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
  if (!resp.ok) throw new Error("Dispatch refused");
  const { workflow_run_id: id } = await resp.json();
  if (!Number.isSafeInteger(id)) throw new Error("No run ID");
  return id;
}

const channels = ["tiny_genius_pipeline.yml", "zinker_pipeline.yml"];
const receipt = "Verify both platform receipts for the requested Short";

async function github(env, path) {
  const url = "https://api.github.com/repos/" + env.GH_OWNER + "/" + env.GH_REPO + "/actions/" + path;
  const response = await fetch(url, {
    headers: { Authorization: "Bearer " + env.GH_DISPATCH_TOKEN, "User-Agent": "shorts-scheduler" },
    signal: AbortSignal.timeout(7000)
  });
  if (!response.ok) throw new Error("GitHub status " + response.status);
  return response.json();
}

// A live report for one channel covers only that channel, even when a
// later scheduled request asks for both. Preview titles have a distinct suffix.
async function analyticsTarget(job, runs, day, getJobs) {
  const pending = new Set(job.inputs.channel === "all" ? ["tiny_genius", "zinker"] : [job.inputs.channel]);
  for (const run of runs) {
    if (!pending.size) break;
    if (run.path !== ".github/workflows/" + job.wf) continue;
    const covered = [...pending].filter(channel =>
      run.display_title === channel + " / " + day || run.display_title === "all / " + day);
    if (!covered.length) continue;
    if (run.status !== "completed" || run.conclusion === "success") {
      for (const channel of covered) pending.delete(channel);
    } else if (getJobs) {
      const { jobs } = await getJobs(run.id);
      for (const channel of covered) {
        const name = channel.replace("_", "-") + "-sunday-analytics / run-pipeline";
        if (jobs.some(j => j.run_attempt === run.run_attempt && j.name === name &&
            j.conclusion === "success")) pending.delete(channel);
      }
    }
  }
  return pending.size === 2 ? "all" : [...pending][0];
}

export async function needed(job, runs, day, verified) {
  const { action, slot } = job.inputs;
  const matching = (wf, type, key) => runs.filter(r =>
    r.path === ".github/workflows/" + wf &&
    r.display_title === [type, key, day, "false"].join(" / "));
  const find = (...args) => matching(...args)[0];
  const delivered = async matches => {
    for (const run of matches) {
      if (run.status === "completed" && await verified(run, receipt)) return true;
    }
    return false;
  };
  if (job.wf === "daily_watchdog.yml") {
    // Keep the final audit for independent receipt checks and issue resolution.
    if (job.h === 16) return true;
    for (const wf of channels) {
      if (!await verified(find(wf, "create_scripts", "all"), "Scheduler scripts verified")) return true;
    }
    for (const item of SCHEDULE) {
      if (item.inputs.action !== "run_catchup" || item.h * 60 + item.m > job.h * 60 + job.m) continue;
      if (!await delivered(matching(item.wf, "run_catchup", item.inputs.slot))) return true;
    }
    return false;
  }
  if (job.inputs.channel) return Boolean(await analyticsTarget(job, runs, day));
  if (job.inputs.mode) {
    const label = job.inputs.mode;
    return !runs.some(r => r.path === ".github/workflows/" + job.wf &&
      r.display_title === label + " / " + day &&
      (r.status !== "completed" || r.conclusion === "success"));
  }
  const matches = matching(job.wf, action, slot);
  const prior = matches[0];
  if (matches.some(r => r.status !== "completed")) return false;
  if (action === "create_scripts") return !await verified(prior, "Scheduler scripts verified");
  if (action === "run_catchup") return !await delivered(matches);
  if (matches.some(r => r.conclusion === "success")) return false;
  if (action === "nightly") {
    return await verified(find(job.wf, "long_step", "all"), "Scheduler bonus verified");
  }
  return true;
}

export async function selectJobs(due, day, runs, getJobs) {
  const verified = async (run, name) => {
    if (!run || run.status !== "completed") return false;
    const { jobs } = await getJobs(run.id);
    return jobs.some(j => j.run_attempt === run.run_attempt &&
      j.steps?.some(s => s.name === name && s.conclusion === "success"));
  };
  const selected = await Promise.all(due.map(async job => {
    if (job.inputs.channel) {
      const channel = await analyticsTarget(job, runs, day, getJobs);
      return channel && {...job, inputs: {...job.inputs, channel}};
    }
    return await needed(job, runs, day, verified) ? job : null;
  }));
  return selected.filter(Boolean);
}

// One private, serial coordinator for both channels. Only IDs, timestamps and
// counters are durable. Never store job responses, secrets or episode data.
export class MinuteBudget {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
  }

  async fetch(request) {
    const now = new Date(Number(new URL(request.url).pathname.slice(1)));
    return this.ctx.blockConcurrencyWhile(async () => {
      await this.tick(now);
      return new Response("ok");
    });
  }

  async tick(now) {
    const env = this.env;
    const day = istDateString(now);
    const month = now.toISOString().slice(0,7);
    const storage = this.ctx.storage;
    const ledger = await storage.get(month) || {
      start: month + "-01T00:00:00Z", spent:0, holds:{}, counted:{}, ticks:{}
    };
    // First rollout is during a public month. Future months start at UTC midnight.
    if (env.BUDGET_START > ledger.start) ledger.start = env.BUDGET_START;
    const cache = new Map();
    const readJobs = id => {
      if (!cache.has(id)) cache.set(id, github(env, "runs/" + id + "/jobs?filter=all&per_page=100"));
      return cache.get(id);
    };
    const runs = [];
    for (let page=1; page<=5; page++) {
      const { workflow_runs: pageRuns } = await github(env, "runs?per_page=50&page=" + page);
      runs.push(...pageRuns);
      if (pageRuns.length < 50 || pageRuns.some(r => r.id === ledger.latest) ||
          pageRuns.at(-1).created_at < ledger.start) break;
      if (page === 5) throw new Error("Review unusual workflow volume before dispatch");
    }
    const pending = runs.filter(r => r.created_at >= ledger.start &&
      r.status === "completed" && ledger.counted[r.id]?.attempt !== r.run_attempt);
    // Limit subrequests per invocation. A backlog is drained before dispatch.
    const batch = pending.slice(-16);
    for (let i=0; i<batch.length; i+=4)
      await Promise.all(batch.slice(i,i+4).map(r => readJobs(r.id)));
    await reconcile(ledger, [...batch, ...runs.filter(r => r.status !== "completed")], readJobs);
    if (pending.length === batch.length && runs.length) ledger.latest = runs[0].id;
    await storage.put(month, ledger);
    if (pending.length > batch.length) throw new Error("Reconciliation backlog");
    const selected = await selectJobs(dueAt(now), day,
      runs.filter(r => r.head_branch === env.GH_REF && r.event === "workflow_dispatch"), readJobs);
    const accepted = [];
    for (const job of selected) {
      const key = reserve(ledger, job, now);
      if (key) accepted.push({job,key});
      else console.warn("Duplicate or budget deferred", job.wf, used(ledger));
    }
    // Commit before external side effects, including when the POST times out.
    await storage.put(month, ledger);
    const results = await Promise.allSettled(accepted.map(async ({job,key}) => {
      const id = await dispatch(env, job, day);
      ledger.holds[key].id = id;
    }));
    await storage.put(month, ledger);
    console.log("Monthly runner minutes", month, ledger.spent, "including holds", used(ledger));
    if (results.some(r => r.status === "rejected")) throw new Error("Dispatch failed");
  }
}

function dueAt(now) {
  return SCHEDULE.filter(j => j.h === now.getUTCHours() && j.m === now.getUTCMinutes() &&
    (j.dow === undefined || j.dow === now.getUTCDay()));
}

export default {
  async scheduled(controller, env) {
    if (!dueAt(new Date(controller.scheduledTime)).length) return;
    if (!env.GH_DISPATCH_TOKEN || !env.MINUTE_BUDGET) throw new Error("Scheduler bindings missing");
    const stub = env.MINUTE_BUDGET.get(env.MINUTE_BUDGET.idFromName("shorts"));
    const response = await stub.fetch("https://budget/" + controller.scheduledTime);
    if (!response.ok) throw new Error("Minute check unavailable");
  }
};
