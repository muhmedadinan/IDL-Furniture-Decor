import assert from "node:assert/strict";
import { test } from "node:test";

import {
    DEFAULT_TOAST_DURATION_MS,
    emitToast,
    getToastOptions,
    safeNotificationText,
} from "./notifications.js";

test("toast defaults are dismissible, accessible, deduplicated, and auto-dismiss after five seconds", () => {
    const options = getToastOptions("success", "Saved successfully.");
    assert.equal(options.autoClose, DEFAULT_TOAST_DURATION_MS);
    assert.equal(options.autoClose, 5000);
    assert.equal(options.position, "top-right");
    assert.equal(options.closeOnClick, true);
    assert.equal(options.pauseOnHover, true);
    assert.equal(options.role, "status");
    assert.equal(options.toastId, "success:Saved successfully.");
});

test("authentication toasts can be placed at the top center", () => {
    assert.equal(getToastOptions("error", "Sign in failed.", { position: "top-center" }).position, "top-center");
});

test("notification helpers dispatch the requested type and avoid duplicate IDs", () => {
    const calls = [];
    const api = {
        success: (message, options) => calls.push({ type: "success", message, options }),
        error: (message, options) => calls.push({ type: "error", message, options }),
    };

    emitToast("success", "Created.", {}, api);
    emitToast("error", "Could not create.", { position: "top-center" }, api);

    assert.equal(calls.length, 2);
    assert.equal(calls[0].type, "success");
    assert.equal(calls[0].options.toastId, "success:Created.");
    assert.equal(calls[1].type, "error");
    assert.equal(calls[1].options.role, "alert");
    assert.equal(calls[1].options.position, "top-center");
});

test("unsafe technical traces are replaced with a safe fallback and long messages are bounded", () => {
    assert.equal(safeNotificationText("Traceback (most recent call last): secret"), "Something went wrong. Please try again.");
    assert.equal(safeNotificationText("x".repeat(500)).length, 400);
    assert.equal(emitToast("success", "", {}, { success() { throw new Error("should not dispatch"); } }), null);
});
