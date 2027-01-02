// Keep capacity for manual operations and work outside this repository.
export const LIMIT = 1850;

export function reserveMinutes(job) {
  // Mirror the job timeouts in .github/workflows, plus one minute per runner.
  if (job.wf === "daily_watchdog.yml") return 11;
  if (job.wf === "weekly_sunday_analytics.yml") return job.inputs.channel === "all" ? 32 : 16;
  if (job.wf === "zinker_originals.yml") return job.inputs.mode === "weekly" ? 61 : 31;
  switch (job.inputs.action) {
    case "nightly": return 21;
    case "run_catchup": return 21;
    case "create_scripts": return 46;
    case "long_step": return job.wf.startsWith("tiny") ? 106 : 61;
    default: throw new Error("Unknown scheduled action");
  }
}

export function jobMinutes(jobs) {
  return jobs.reduce((total, job) => {
    if (job.conclusion === "skipped") return total;
    const elapsed = Date.parse(job.completed_at) - Date.parse(job.started_at);
    if (!Number.isFinite(elapsed) || elapsed < 0) throw new Error("Missing job timing");
    return total + Math.max(1, Math.ceil(elapsed / 60000));
  }, 0);
}

export function allowance(job, now) {
  const remaining = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth()+1, 0)).getUTCDate() - now.getUTCDate();
  // Keep a rolling reserve for subsequent regular slots. Gate extras first.
  if (job.inputs.action === "nightly" || job.wf === "weekly_sunday_analytics.yml")
    return LIMIT - remaining * 57;
  if (job.inputs.action === "long_step" || job.inputs.mode === "weekly")
    return LIMIT - remaining * 44;
  return LIMIT;
}

export function used(ledger) {
  return ledger.spent + Object.values(ledger.holds).reduce((n, h) => n + h.minutes, 0);
}

export function reserve(ledger, job, now) {
  const key = [now.toISOString().slice(0,16),job.wf].join("/");
  const minutes = reserveMinutes(job);
  if (ledger.ticks[key] || used(ledger) + minutes > allowance(job, now)) return null;
  ledger.ticks[key] = true;
  ledger.holds[key] = {minutes};
  return key;
}

// Count every visible job attempt including failed runs, CI and manual dispatches.
// A missing/deleted scheduled run retains its full timeout reservation.
export async function reconcile(ledger, runs, readJobs) {
  const byId = new Map(Object.entries(ledger.holds).map(([key,h]) => [h.id, key]));
  for (const run of runs) {
    if (run.created_at < ledger.start && !byId.has(run.id)) continue;
    const key = byId.get(run.id);
    const previous = ledger.counted[run.id];
    if (previous?.attempt === run.run_attempt) continue;
    if (run.status !== "completed") {
      if (!key) ledger.holds["external/"+run.id] = {id:run.id, minutes: externalReserve(run)};
      continue;
    }
    const jobs = await readJobs(run.id);
    if (jobs.total_count !== jobs.jobs.length) throw new Error("Incomplete job history");
    const minutes = jobMinutes(jobs.jobs);
    ledger.spent += Math.max(0, minutes - (previous?.minutes || 0));
    ledger.counted[run.id] = {attempt:run.run_attempt, minutes};
    if (key) delete ledger.holds[key];
  }
}

function externalReserve(run) {
  if (run.path.endsWith("quality_checks.yml")) return 38;
  if (run.path.endsWith("zinker_originals.yml")) return 61;
  if (run.path.endsWith("weekly_sunday_analytics.yml")) return 32;
  if (run.path.endsWith("daily_watchdog.yml")) return 11;
  return 106;
}
