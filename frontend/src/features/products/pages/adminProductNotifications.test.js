import assert from "node:assert/strict";
import test from "node:test";
import {
    notifyProductCreationOutcome,
    notifyProductDeletionOutcome,
} from "./adminProductNotifications.js";

test("successful product creation only emits one toast when its effect is replayed", () => {
    const successHandledRef = { current: false };
    const successMessages = [];
    const notify = (message) => successMessages.push(message);

    notifyProductCreationOutcome({
        success: true,
        message: "Product #42 created successfully.",
        successHandledRef,
        notify,
    });
    notifyProductCreationOutcome({
        success: true,
        message: "Product #42 created successfully.",
        successHandledRef,
        notify,
    });

    assert.deepEqual(successMessages, ["Product #42 created successfully."]);
});

test("failed product creation emits one error and no success notification", () => {
    const successMessages = [];
    const errorMessages = [];

    notifyProductCreationOutcome({
        success: false,
        message: "Image upload failed.",
        notify: (message) => errorMessages.push(message),
    });

    assert.deepEqual(successMessages, []);
    assert.deepEqual(errorMessages, ["Image upload failed."]);
});

test("concurrent successful product deletions each produce a success notification", async () => {
    const successMessages = [];
    const notifySuccess = (message) => successMessages.push(message);
    const deleteAndNotify = (message) => Promise.resolve().then(() => (
        notifyProductDeletionOutcome({
            success: true,
            message,
            notifySuccess,
            notifyError: () => assert.fail("A successful deletion should not emit an error."),
        })
    ));

    await Promise.all([
        deleteAndNotify('“Product A” was deleted.'),
        deleteAndNotify('“Product B” was deleted.'),
    ]);

    assert.deepEqual(successMessages, ['“Product A” was deleted.', '“Product B” was deleted.']);
});

test("identical concurrent deletion messages are both notified", async () => {
    const successMessages = [];
    const notifySuccess = (message) => successMessages.push(message);
    await Promise.all([1, 2].map(() => Promise.resolve().then(() => (
        notifyProductDeletionOutcome({
            success: true,
            message: "Product deleted successfully.",
            notifySuccess,
        })
    ))));

    assert.deepEqual(successMessages, [
        "Product deleted successfully.",
        "Product deleted successfully.",
    ]);
});

test("concurrent deletion success and failure produce one toast of each type", async () => {
    const successMessages = [];
    const errorMessages = [];
    await Promise.all([
        Promise.resolve().then(() => notifyProductDeletionOutcome({
            success: true,
            message: '“Product A” was deleted.',
            notifySuccess: (message) => successMessages.push(message),
            notifyError: (message) => errorMessages.push(message),
        })),
        Promise.resolve().then(() => notifyProductDeletionOutcome({
            success: false,
            message: "Product B could not be deleted.",
            notifySuccess: (message) => successMessages.push(message),
            notifyError: (message) => errorMessages.push(message),
        })),
    ]);

    assert.deepEqual(successMessages, ['“Product A” was deleted.']);
    assert.deepEqual(errorMessages, ["Product B could not be deleted."]);
});
