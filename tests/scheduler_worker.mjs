import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync("core/ci/scheduler_worker/worker.js", "utf8");
const { SCHEDULE, needed, default: worker } = await import("data:text/javascript;base64," + Buffer.from(src).toString("base64"));
const day = "2026-12-26";
const run = (job, status = "completed") => ({
  path: ".github/workflows/" + job.wf, status, conclusion: "success",
  display_title: [job.inputs.action, job.inputs.slot, day, "false"].join(" / ")
});
test("one retry per slot, no weekly collisions", () => {
  const slots = SCHEDULE.filter(j => j.inputs.action === "run_catchup");
  assert.equal(slots.length, 14);
  for (const slot of slots) {
    const pair = slots.filter(j => j.inputs.slot === slot.inputs.slot);
    assert.equal(pair.length, 2);
    assert.equal(pair[1].h - pair[0].h, 1);
  }
  for (const weekly of SCHEDULE.filter(j => j.dow === 0)) {
    assert.equal(SCHEDULE.filter(j => j.h === weekly.h && j.m === weekly.m).length, 1);
  }
});
test("only skip matching active or verified attempts", async () => {
  for (const job of SCHEDULE.filter(j => ["create_scripts", "run_catchup"].includes(j.inputs.action))) {
    const ok = async r => Boolean(r);
    assert.equal(await needed(job, [], day, ok), true);
    assert.equal(await needed(job, [run(job)], day, ok), false);
    assert.equal(await needed(job, [run(job)], "2026-12-27", ok), true);
    assert.equal(await needed(job, [run(job)], day, async () => false), true);
    assert.equal(await needed(job, [run(job, "queued")], day, async () => false), false);
  }
});
test("bonus requires matching channel long checkpoint", async () => {
  const jobs = SCHEDULE.filter(j => j.inputs.action === "nightly");
  const long = SCHEDULE.find(j => j.inputs.action === "long_step");
  const ok = async (r, step) => Boolean(r) && step === "Scheduler bonus verified";
  assert.equal(await needed(jobs[0], [run(long)], day, ok), true);
  assert.equal(await needed(jobs[1], [run(long)], day, ok), false);
});
test("status API outage retains essential dispatch but blocks bonus", async t => {
  const sent = [];
  t.mock.method(globalThis, "fetch", async (_, options) => {
    if (!options.body) throw Error("offline");
    sent.push(JSON.parse(options.body).inputs);
    return new Response();
  });
  for (const hour of ["16:50", "17:30"]) {
    await worker.scheduled({ scheduledTime: Date.parse(day + "T" + hour + ":00Z") }, { GH_DISPATCH_TOKEN: "test" });
  }
  assert.deepEqual(sent.map(j => j.action), ["long_step", "long_step"]);
});
