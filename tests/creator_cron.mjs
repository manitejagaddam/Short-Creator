import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Load the Worker as an ES module without changing the repo's package type.
const source = readFileSync(new URL("../core/cloudflare/cron_worker.js", import.meta.url));
const { default: worker, needsRetry, utcKeyFromTimestamp, resolveSchedulesForUtcKey } = await import(
  "data:text/javascript;base64," + source.toString("base64")
);

for (const [channel, slots] of Object.entries({
  tiny_genius: ["02:00", "07:00", "11:00", "13:30"],
  zinker: ["03:30", "09:00", "14:30"],
})) {
  for (const [i, time] of slots.entries()) {
    const ms = Date.parse(`2026-12-17T${time}:00Z`);
    assert.equal(resolveSchedulesForUtcKey(utcKeyFromTimestamp(ms), channel).length, 0);
    const [job] = resolveSchedulesForUtcKey(utcKeyFromTimestamp(ms + 3600000), channel);
    assert.equal(job.due, i + 1);
    const rows = Array.from({length: i+1}, (_, k) => ({
      youtube_url: String(k), youtube_uploaded_at: "2026-12-16T19:30:00Z",
    }));
    assert.equal(needsRetry(rows, ms, job.due), false);
    rows.pop();
    assert.equal(needsRetry([...rows, ...rows], ms, job.due), true);
  }
}

const env = JSON.parse(readFileSync(new URL("../tinygenius/wrangler.jsonc", import.meta.url))).vars;
const ms = Date.parse("2026-12-18T04:30:00Z");
const dispatched = [];
let episodes = [{ youtube_url: "abc", youtube_uploaded_at: new Date(ms).toISOString() }];
globalThis.fetch = async (url, opts) => {
  if (url === "https://example.invalid/count") return Response.json({[new Date(ms+19800000).toISOString().slice(0,10)]: episodes.length});
  if (url.includes("/runs?")) return Response.json({workflow_runs: []});
  dispatched.push(url);
  return new Response(null, {status: 204});
};
async function tick() {
  let work;
  await worker.scheduled({scheduledTime: ms}, {...env, GITHUB_TOKEN: "mock", ZINKER_COUNTER: "https://example.invalid/count"}, {waitUntil: p => {work = p;}});
  await work;
}
await tick();
assert.equal(dispatched.length, 0);
episodes = [];
await tick();
assert.equal(dispatched.length, 1);
assert.ok(dispatched[0].includes("zinker_pipeline.yml/dispatches"));

const { episodeIndex } = await import('../core/studio/analytics.mjs');
const { match } = episodeIndex([
  {episode_id: 1, title: 'కల', youtube_url: 'https://youtu.be/abcdefg'},
  {episode_id: 2, title: 'కల'},
  {episode_id: 3, title: 'కాల'},
]);
assert.equal(match({title: 'కల'}), null);
assert.equal(match({title: 'కాల ⭐'}).episode_id, 3);
assert.equal(match({video_id: 'abcdefg', title: 'కాల', episode_id: 3}).episode_id, 1);
