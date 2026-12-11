import assert from "node:assert/strict";
import test from "node:test";
import { claimEffectNotification } from "./notificationEffectGuard.js";

test("an effect replay for the same notification only claims one dispatch", () => {
    const ref = { current: "" };
    assert.equal(claimEffectNotification(ref, "Session expired."), true);
    assert.equal(claimEffectNotification(ref, "Session expired."), false);
});

test("separate effect owners can dispatch identical messages independently", () => {
    const firstOperation = { current: "" };
    const secondOperation = { current: "" };
    assert.equal(claimEffectNotification(firstOperation, "Saved."), true);
    assert.equal(claimEffectNotification(secondOperation, "Saved."), true);
});

test("clearing a message allows the same text from a later operation", () => {
    const ref = { current: "" };
    assert.equal(claimEffectNotification(ref, "Saved."), true);
    assert.equal(claimEffectNotification(ref, ""), false);
    assert.equal(claimEffectNotification(ref, "Saved."), true);
});
