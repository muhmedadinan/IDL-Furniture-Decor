import assert from "node:assert/strict";
import { test } from "node:test";

import {
    DEFAULT_TOAST_DURATION_MS,
    emitToast,
    getToastOptions,
    safeNotificationText,
    TOAST_DURATIONS_MS,
    TOAST_CONTAINER_OPTIONS,
} from "./notifications.js";

test("notification types use the shared production default durations", () => {
    const options = getToastOptions("success");
    assert.equal(options.autoClose, DEFAULT_TOAST_DURATION_MS);
    assert.equal(options.autoClose, 3000);
    assert.equal(getToastOptions("info").autoClose, 3500);
    assert.equal(getToastOptions("warning").autoClose, 5000);
    assert.equal(getToastOptions("error").autoClose, 6000);
    assert.deepEqual(TOAST_DURATIONS_MS, {
        success: 3000,
        info: 3500,
        warning: 5000,
        error: 6000,
    });
    assert.equal(options.position, "top-right");
    assert.equal(options.closeOnClick, true);
    assert.equal(options.pauseOnHover, true);
    assert.equal(options.role, "status");
    assert.match(options.toastId, /^notification-\d+-success$/);
});

test("authentication toasts can be placed at the top center", () => {
    assert.equal(getToastOptions("error", { position: "top-center" }).position, "top-center");
});

test("notification helpers dispatch success and error with independent IDs", () => {
    const calls = [];
    const api = {
        success: (message, options) => calls.push({ type: "success", message, options }),
        error: (message, options) => calls.push({ type: "error", message, options }),
    };

    emitToast("success", "Created.", {}, api);
    emitToast("error", "Could not create.", { position: "top-center" }, api);
    emitToast("success", "Created.", {}, api);

    assert.equal(calls.length, 3);
    assert.equal(calls[0].type, "success");
    assert.equal(calls[1].type, "error");
    assert.equal(calls[1].options.role, "alert");
    assert.equal(calls[1].options.position, "top-center");
    assert.equal(new Set(calls.map(({ options }) => options.toastId)).size, 3);
});

test("multiple successes and errors, including identical messages, are all enqueued", () => {
    const calls = [];
    const record = (type) => (message, options) => {
        calls.push({ type, message, options });
        return options.toastId;
    };
    const api = {
        success: record("success"),
        error: record("error"),
        warning: record("warning"),
        info: record("info"),
    };

    const first = emitToast("success", "Saved.", {}, api);
    const second = emitToast("success", "Saved.", {}, api);
    const third = emitToast("error", "Failed.", {}, api);
    const fourth = emitToast("error", "Failed.", {}, api);
    const fifth = emitToast("success", "Saved.", {}, api);

    assert.equal(calls.length, 5);
    assert.deepEqual(calls.map(({ type }) => type), ["success", "success", "error", "error", "success"]);
    assert.equal(new Set([first, second, third, fourth, fifth]).size, 5);
    const sequenceNumbers = [first, second, third, fourth, fifth].map((id) => Number(id.split("-")[1]));
    assert.deepEqual(sequenceNumbers, [...sequenceNumbers].sort((a, b) => a - b));
});

test("warning and information notifications retain their own types and accessible roles", () => {
    const calls = [];
    const api = {
        warning: (message, options) => calls.push({ type: "warning", message, options }),
        info: (message, options) => calls.push({ type: "info", message, options }),
    };

    emitToast("warning", "Check stock.", {}, api);
    emitToast("info", "Sync complete.", {}, api);

    assert.deepEqual(calls.map(({ type }) => type), ["warning", "info"]);
    assert.equal(calls[0].options.role, "alert");
    assert.equal(calls[1].options.role, "status");
});

test("shared container stacks newest first without a queue limit and keeps individual close controls", () => {
    assert.equal(TOAST_CONTAINER_OPTIONS.position, "top-right");
    assert.equal(TOAST_CONTAINER_OPTIONS.newestOnTop, true);
    assert.equal(TOAST_CONTAINER_OPTIONS.closeButton, true);
    assert.equal(Object.hasOwn(TOAST_CONTAINER_OPTIONS, "limit"), false);
});

test("each notification retains its own dismissal duration", () => {
    assert.equal(getToastOptions("success").autoClose, 3000);
    assert.equal(getToastOptions("error", { autoClose: 9000 }).autoClose, 9000);
    assert.equal(getToastOptions("success", { autoClose: 1200 }).autoClose, 1200);
    assert.equal(getToastOptions("error", { autoClose: false }).autoClose, false);
});

test("rapid consecutive notifications receive unique IDs in call order", () => {
    const calls = [];
    const api = { success: (_message, options) => calls.push(options.toastId) };

    for (let index = 0; index < 25; index += 1) {
        emitToast("success", `Rapid ${index % 2}`, {}, api);
    }

    assert.equal(calls.length, 25);
    assert.equal(new Set(calls).size, 25);
    const sequenceNumbers = calls.map((id) => Number(id.split("-")[1]));
    assert.deepEqual(sequenceNumbers, [...sequenceNumbers].sort((a, b) => a - b));
});

test("unsafe technical traces are replaced with a safe fallback and long messages are bounded", () => {
    assert.equal(safeNotificationText("Traceback (most recent call last): secret"), "Something went wrong. Please try again.");
    assert.equal(safeNotificationText("x".repeat(500)).length, 400);
    assert.equal(emitToast("success", "", {}, { success() { throw new Error("should not dispatch"); } }), null);
});
