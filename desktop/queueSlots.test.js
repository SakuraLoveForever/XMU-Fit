import test from "node:test";
import assert from "node:assert/strict";
import { queueSlotState, sameSlotScope } from "./queueSlots.js";

const badminton = { category_id: "3", stadium_id: "13", venue_id: "11", area_id: "23", badminton_mode: "time" };
const gym = { category_id: "8", stadium_id: "13", venue_id: "14", area_id: "25" };
const task = { slot_scope: badminton, times: ["19:00-20:00"], mode: "once", date: "2099-01-01" };

test("queue options exclude other sports, venues, fixed courts and booking modes", () => {
  const state = { court: gym, slots: [{ date: task.date, time: "18:00-19:30" }], presets: [
    { court: gym, times: ["16:30-18:00"] },
    { court: { ...badminton, venue_id: "12" }, times: ["11:00-12:00"] },
    { court: { ...badminton, badminton_mode: "court" }, times: ["12:00-13:00"] },
    { court: badminton, times: ["20:00-21:00"] },
  ] };
  assert.deepEqual(queueSlotState(task, state).options, ["19:00-20:00", "20:00-21:00"]);
  assert.equal(sameSlotScope(gym, { ...gym, area_id: "26" }), false);
  assert.equal(sameSlotScope(badminton, { ...badminton, area_id: "24" }), true);
  assert.equal(sameSlotScope({}, {}), false);
});

test("a restarted task obtains its own full table even while lobby shows another sport", () => {
  const state = { court: gym, queue: { slot_tables: [{ scope: badminton, coverage: { [task.date]: { complete: true, opened: true } }, days: {
    [task.date]: ["18:00-19:00", "19:00-20:00", "20:00-21:00"],
    "2099-01-02": ["09:00-10:00"],
  } }] } };
  const result = queueSlotState(task, state);
  assert.deepEqual(result.options, ["18:00-19:00", "19:00-20:00", "20:00-21:00"]);
  assert.deepEqual(result.missing, []);
  assert.equal(result.verified, true);
});

test("old mixed and custom selections are retained and warned without substituting times", () => {
  const mixed = { ...task, times: ["16:30-18:00", "19:30-21:00"] };
  const state = { queue: { slot_tables: [{ scope: badminton, coverage: { [task.date]: { complete: true, opened: true } }, days: { [task.date]: ["16:00-17:00", "17:00-18:00", "19:00-20:00", "20:00-21:00"] } }] } };
  const result = queueSlotState(mixed, state);
  assert.deepEqual(result.missing, mixed.times);
  assert.deepEqual(result.options, ["16:00-17:00", "16:30-18:00", "17:00-18:00", "19:00-20:00", "19:30-21:00", "20:00-21:00"]);
  assert.match(result.note, /原选择已保留/);
  assert.deepEqual(mixed.times, ["16:30-18:00", "19:30-21:00"]);
});

test("template preferences, other dates and another venue cannot certify custom times", () => {
  for (const state of [
    { presets: [{ court: badminton, times: task.times }] },
    { queue: { slot_tables: [{ scope: badminton, days: { "2099-01-02": task.times } }] } },
    { queue: { slot_tables: [{ scope: gym, days: { [task.date]: task.times } }] } },
    { queue: { slot_tables: [{ scope: badminton, days: { [task.date]: ["09:00-10:00"] }, coverage: { [task.date]: { complete: false, opened: false } } }] } },
    { queue: { slot_tables: [{ scope: badminton, days: { [task.date]: ["09:00-10:00"] }, coverage: { [task.date]: { complete: true, opened: true } } }] } },
  ]) {
    const result = queueSlotState(task, state);
    assert.equal(result.verified, false);
    assert.deepEqual(result.missing, []);
    assert.match(result.note, /待核验/);
  }
});

test("a future weekly occurrence offers same-venue reference dates when its date is not open", () => {
  const weekly = { ...task, mode: "weekly", date: "", display_date: "2099-01-03", times: ["19:30-21:00"] };
  const state = { court: gym, queue: { slot_tables: [{ scope: badminton, days: {
    "2099-01-01": ["18:00-19:00", "19:00-20:00"], "2099-01-02": ["20:00-21:00"],
  }, coverage: { "2099-01-02": { complete: true, opened: true } } }] } };
  const result = queueSlotState(weekly, state);
  assert.deepEqual(result.options, ["18:00-19:00", "19:00-20:00", "19:30-21:00", "20:00-21:00"]);
  assert.deepEqual(result.missing, []);
  assert.equal(result.verified, false);
  assert.match(result.note, /其他日期的同馆时段仅供参考/);
  assert.match(result.note, /待核验/);
});
