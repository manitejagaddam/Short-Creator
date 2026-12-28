import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import worker, { SCHEDULE, needed, selectJobs, MinuteBudget } from "../core/ci/scheduler_worker/worker.js";
import { reserve, reconcile, used, LIMIT, jobMinutes, reserveMinutes } from "../core/ci/scheduler_worker/budget.js";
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
const clock = new Date("2027-01-31T16:50:00Z");
const empty = () => ({start:"2027-01-01T00:00:00Z",holds:{},ticks:{},counted:{},spent:0});
const timed = {started_at:"2027-01-01T00:00:00Z",completed_at:"2027-01-01T00:01:01Z"};
test("reserve worst case across channels and suppress duplicate ticks", () => {
  const ledger = empty();
  const pair = SCHEDULE.filter(j => j.inputs.action === "long_step");
  ledger.spent = LIMIT - 106;
  assert.ok(reserve(ledger, pair[0], clock));
  assert.equal(used(ledger), LIMIT);
  assert.equal(reserve(ledger, pair[1], clock), null);
  ledger.spent = 0;
  assert.equal(reserve(ledger, pair[0], clock), null);
  for (const j of SCHEDULE) assert.ok(reserve(empty(), j, clock));
});
test("round per job, include failures, count reruns only once", async () => {
  const ledger = empty();
  ledger.holds.primary = {id:1,minutes:21};
  const first = {id:1,status:"completed",created_at:timed.started_at,run_attempt:1};
  const second = {...first,run_attempt:2};
  const jobs = async () => ({total_count:2,jobs:[timed,timed]});
  await reconcile(ledger,[first],jobs);
  assert.equal(used(ledger),4);
  await reconcile(ledger,[second],async () => ({total_count:3,jobs:[timed,timed,timed]}));
  await reconcile(ledger,[second],jobs);
  assert.equal(used(ledger),6);
  assert.equal(jobMinutes([{conclusion:"skipped"}]),0);
  assert.throws(() => jobMinutes([{}]));
});
test("fail closed when timing is unavailable", async t => {
  t.mock.method(globalThis, "fetch", async () => { throw Error("offline"); });
  const gate = new MinuteBudget({storage:{get:async()=>undefined}}, {});
  await assert.rejects(gate.tick(clock), /offline/);
  await assert.rejects(worker.scheduled({scheduledTime:+clock}, {}), /bindings/);
});
test("dispatch only once, account for both runners and reset at UTC month boundary", async t => {
  const store = new Map();
  const storage = {get:k => structuredClone(store.get(k)),put:(k,v) => store.set(k,structuredClone(v))};
  const gate = new MinuteBudget({storage}, {GH_REF:"main"});
  const runs = [];
  t.mock.method(globalThis,"fetch",async (url, init) => {
    if (init.body) {
      const id = runs.length+1;
      runs.push({id,status:"completed",run_attempt:1,created_at:clock.toISOString()});
      return Response.json({workflow_run_id:id});
    }
    if (url.includes("/jobs")) return Response.json({total_count:1,jobs:[timed]});
    return Response.json({workflow_runs:runs});
  });
  await gate.tick(clock);
  assert.equal(runs.length,2);
  assert.equal(used(store.get("2027-01")),167);
  await gate.tick(clock);
  assert.equal(runs.length,2);
  assert.equal(used(store.get("2027-01")),4);
  await gate.tick(new Date("2027-02-01T00:17Z"));
  assert.equal(used(store.get("2027-02")),92);
});
test("scheduler timeouts match workflow limits", () => {
  const yaml = readFileSync(".github/workflows/_channel_pipeline.yml","utf8");
  for (const fragment of ["'sunday_analytics' && 15", "'run_catchup') && 20", "'create_scripts' && 45", "'long_step' && 105 || 60"]) {
    assert.ok(yaml.includes(fragment));
  }
});

test("manga and analytics reruns match only their own scheduled day and mode", async () => {
  for (const job of SCHEDULE.filter(j => j.inputs.mode || j.inputs.channel)) {
    const prior = {...run(job), display_title: (job.inputs.mode || job.inputs.channel) + " / " + day};
    assert.equal(await needed(job, [prior], day), false);
    assert.equal(await needed(job, [prior], "2026-12-27"), true);
  }
});
test("stale success from a previous attempt cannot suppress a retry", async t => {
  const job = SCHEDULE.find(j => j.inputs.slot === "morning_0900");
  const prior = {...run(job), id:123, run_attempt:2, created_at:day + "T03:30:00Z",
    head_branch:"main", event:"workflow_dispatch"};
  const posts = [];
  const gate = new MinuteBudget({storage:{get:()=>undefined,put:()=>{}}}, {GH_REF:"main"});
  const steps = [{name:"Verify both platform receipts for the requested Short",conclusion:"success"}];
  const jobs = [{...timed,run_attempt:1,steps},{...timed,run_attempt:2,steps:[]}];
  t.mock.method(globalThis,"fetch",async (url, init) => {
    if (init.body) {
      posts.push(JSON.parse(init.body));
      return Response.json({workflow_run_id:124});
    }
    if (url.includes("/jobs")) return Response.json({total_count:2,jobs});
    return Response.json({workflow_runs:[prior]});
  });
  await gate.tick(new Date(day + "T04:30:00Z"));
  assert.equal(posts.length,1);
  assert.equal(posts[0].inputs.target_date,day);
  jobs[1].steps = steps;
  await gate.tick(new Date(day + "T04:30:00Z"));
  assert.equal(posts.length,1);
});

test("a newer failed duplicate cannot hide an active or verified Short", async () => {
  const job = SCHEDULE.find(j => j.inputs.action === "run_catchup");
  const failed = {...run(job), conclusion:"failure"};
  const verified = async r => r?.conclusion === "success";
  assert.equal(await needed(job, [failed,run(job)], day, verified), false);
  assert.equal(await needed(job, [failed,run(job,"queued")], day, async () => false), false);
  assert.equal(await needed(job, [failed], day, verified), true);
});

test("weekly analytics only schedules the channels still missing", async () => {
  const job = SCHEDULE.find(j => j.inputs.channel === "all");
  const tiny = {...run(job), display_title:"tiny_genius / " + day};
  const zinker = {...tiny, display_title:"zinker / " + day, status:"queued"};
  const pick = runs => selectJobs([job], day, runs);
  const [remaining] = await pick([tiny]);
  assert.equal(remaining.inputs.channel, "zinker");
  assert.equal(reserveMinutes(remaining),16);
  assert.equal(job.inputs.channel,"all");
  assert.deepEqual(await pick([tiny,zinker]),[]);
  assert.deepEqual(await pick([{...tiny, display_title:"all / " + day + " / preview"}]),[job]);
  const partial = {...tiny, display_title:"all / " + day, conclusion:"failure", run_attempt:2};
  const jobs = [
    {run_attempt:1, name:"tiny-genius-sunday-analytics / run-pipeline", conclusion:"success"},
    {run_attempt:2, name:"zinker-sunday-analytics / run-pipeline", conclusion:"success"},
  ];
  const [retry] = await selectJobs([job],day,[partial],async () => ({jobs}));
  assert.equal(retry.inputs.channel,"tiny_genius");
});

test("the manga recovery tick skips confirmed or active daily runs", async () => {
  const daily = SCHEDULE.filter(job => job.inputs.mode === "daily");
  assert.equal(daily.length, 2);
  assert.equal(daily[1].h - daily[0].h, 1);
  const prior = {...run(daily[0]), display_title:"daily / " + day};
  for (const status of ["completed","in_progress","queued"]) {
    assert.equal(await needed(daily[1],[{...prior,status}],day),false);
  }
  assert.equal(await needed(daily[1],[{...prior,conclusion:"failure"}],day),true);
});
