import test from "node:test";
import assert from "node:assert/strict";
import { resolveReceipt } from "./orderSelection.js";

const a = { display_key: "session-a", order_key: "order", date: "2099-01-01", time: "10:00-11:00", qr_payload: "a|old" };
const b = { ...a, display_key: "session-b", qr_payload: "b|other" };

test("receipt follows its session through QR completion and list reorder", () => {
  const latest = { ...a, qr_payload: "a|new", status: "有效预约" };
  assert.equal(resolveReceipt(a, [b, latest], false), latest);
  assert.equal(resolveReceipt(a, [b, latest], true), latest);
});

test("missing session stays open without stale QR while loading and closes when absent", () => {
  assert.deepEqual(resolveReceipt(a, [b], true), { ...a, qr_payload: "" });
  assert.equal(resolveReceipt(a, [b], false), null);
  assert.equal(resolveReceipt(a, [], false), null);
});

test("placeholder waits for a complete unique session and rejects ambiguous siblings", () => {
  const placeholder = { display_key: "placeholder", order_key: "order", date: "", time: "" };
  assert.equal(resolveReceipt(placeholder, [a], true).qr_payload, "");
  assert.equal(resolveReceipt(placeholder, [a], false), a);
  assert.equal(resolveReceipt(placeholder, [a, b], false), null);
  assert.equal(resolveReceipt(a, [a, { ...a, qr_payload: "wrong" }], false), null);
});

test("status changes keep the same session and cannot retain an old QR", () => {
  const cancelled = { ...a, status: "已取消", qr_payload: "" };
  assert.equal(resolveReceipt(a, [cancelled], false), cancelled);
});
