import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
    scheduleSuccessDismissal,
    shouldAutoDismissMessage,
    SUCCESS_MESSAGE_DURATION_MS,
} from "./feedbackMessages.js";

function createFakeTimers() {
    let nextId = 0;
    const timers = new Map();
    return {
        timers,
        setTimeout(callback, delay) {
            const id = ++nextId;
            timers.set(id, { callback, delay, cleared: false });
            return id;
        },
        clearTimeout(id) {
            if (timers.has(id)) timers.get(id).cleared = true;
        },
        fire(id) {
            const timer = timers.get(id);
            if (timer && !timer.cleared) timer.callback();
        },
    };
}

describe("transient success message timing", () => {
    test("errors remain persistent and only success messages are scheduled", () => {
        const dismiss = () => {};
        assert.equal(shouldAutoDismissMessage("error", "Please retry.", dismiss), false);
        assert.equal(shouldAutoDismissMessage("success", "Saved.", undefined), false);
        assert.equal(shouldAutoDismissMessage("success", "Saved.", dismiss), true);
    });

    test("uses the shared success notification dismissal timeout", () => {
        const timers = createFakeTimers();
        let dismissals = 0;
        scheduleSuccessDismissal(() => { dismissals += 1; }, timers);

        assert.equal([...timers.timers.values()][0].delay, 3000);
        assert.equal(SUCCESS_MESSAGE_DURATION_MS, 3000);
        timers.fire(1);
        assert.equal(dismissals, 1);
    });

    test("cleanup prevents an old message timeout from dismissing a newer one", () => {
        const timers = createFakeTimers();
        let oldDismissals = 0;
        let newDismissals = 0;
        const clearOldTimer = scheduleSuccessDismissal(() => { oldDismissals += 1; }, timers);
        clearOldTimer();
        scheduleSuccessDismissal(() => { newDismissals += 1; }, timers);

        timers.fire(1);
        assert.equal(oldDismissals, 0);
        assert.equal(newDismissals, 0);
        timers.fire(2);
        assert.equal(newDismissals, 1);
    });

    test("cleanup on unmount cancels the pending dismissal", () => {
        const timers = createFakeTimers();
        let dismissals = 0;
        const cleanup = scheduleSuccessDismissal(() => { dismissals += 1; }, timers);
        cleanup();
        timers.fire(1);
        assert.equal(dismissals, 0);
    });

    test("separate messages have independent timers", () => {
        const firstTimers = createFakeTimers();
        const secondTimers = createFakeTimers();
        let firstDismissals = 0;
        let secondDismissals = 0;
        scheduleSuccessDismissal(() => { firstDismissals += 1; }, firstTimers);
        scheduleSuccessDismissal(() => { secondDismissals += 1; }, secondTimers);

        firstTimers.fire(1);
        assert.equal(firstDismissals, 1);
        assert.equal(secondDismissals, 0);
        secondTimers.fire(1);
        assert.equal(secondDismissals, 1);
    });
});
