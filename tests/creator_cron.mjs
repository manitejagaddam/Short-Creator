import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Load the Worker as an ES module without changing the repo's package type.
const source = readFileSync(new URL("../core/cloudflare/cron_worker.js", import.meta.url));
const { utcKeyFromTimestamp, resolveSchedulesForUtcKey } = await import(
  "data:text/javascript;base64," + source.toString("base64")
);

for (const [time, channel, action] of [
  ["00:15", "tiny_genius", "create_scripts"],
  ["00:45", "zinker", "create_scripts"],
  ["02:04", "tiny_genius", "run_catchup"],
  ["14:30", "zinker", "run_catchup"],
]) {
  const key = utcKeyFromTimestamp(Date.parse(`2026-12-17T${time}:00Z`));
  const jobs = resolveSchedulesForUtcKey(key);
  assert.equal(jobs.length, 1);
  assert.equal(jobs[0].channel, channel);
  assert.equal(jobs[0].action || "run_catchup", action);
}
