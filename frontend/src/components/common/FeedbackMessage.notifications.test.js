import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("./FeedbackMessage.jsx", import.meta.url), "utf8");

test("FeedbackMessage claims its per-instance effect before dispatching a success toast", () => {
    const claimIndex = source.indexOf("claimEffectNotification(notifiedSuccessRef");
    const notifyIndex = source.indexOf("notifySuccess(message", claimIndex);

    assert.notEqual(claimIndex, -1);
    assert.notEqual(notifyIndex, -1);
    assert.ok(claimIndex < notifyIndex);
    assert.match(source, /const notifiedSuccessRef = useRef\(""\)/);
});
