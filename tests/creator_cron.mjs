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
    const [primary] = resolveSchedulesForUtcKey(utcKeyFromTimestamp(ms), channel);
    assert.equal(primary.retry,false);
    assert.equal(primary.due,i+1);
    const [job] = resolveSchedulesForUtcKey(utcKeyFromTimestamp(ms + 3600000), channel);
    assert.equal(job.due, i + 1);
    assert.equal(job.slot,primary.slot);
    assert.equal(job.retry,true);
    const rows = Array.from({length: i+1}, (_, k) => ({
      youtube_url: String(k), youtube_uploaded_at: "2026-12-16T19:30:00Z",
    }));
    assert.equal(needsRetry(rows, ms, job.due), false);
    rows.pop();
    assert.equal(needsRetry([...rows, ...rows], ms, job.due), true);
  }
}

assert.deepEqual(resolveSchedulesForUtcKey("00:15").map(j=>j.action),["create_scripts","create_scripts"]);
assert.equal(resolveSchedulesForUtcKey("14:30").length,2);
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

// A different slot's receipt cannot suppress this slot. An unrelated
// completed manual run cannot suppress the single catch-up either.
let inputs;
globalThis.fetch = async (url, opts) => {
  if (url === "https://example.invalid/count") return Response.json({"2026-12-18":1,slots:{"2026-12-18":["evening_2000"]}});
  if (url.includes("/runs?")) return Response.json({workflow_runs:[{status:"completed",conclusion:"success",event:"workflow_dispatch"}]});
  inputs=JSON.parse(opts.body).inputs;
  return new Response(null,{status:204});
};
await tick();
assert.equal(inputs.slot,"morning_0900");
assert.equal(inputs.due_gate,"true");
const { episodeIndex } = await import('../core/studio/analytics.mjs');
const { match } = episodeIndex([
  {episode_id: 1, title: 'కల', youtube_url: 'https://youtu.be/abcdefg'},
  {episode_id: 2, title: 'కల'},
  {episode_id: 3, title: 'కాల'},
]);
assert.equal(match({title: 'కల'}), null);
assert.equal(match({title: 'కాల ⭐'}).episode_id, 3);
assert.equal(match({video_id: 'abcdefg', title: 'కాల', episode_id: 3}).episode_id, 1);
