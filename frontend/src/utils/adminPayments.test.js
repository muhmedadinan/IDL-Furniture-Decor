import test from "node:test";
import assert from "node:assert/strict";
import { formatPaymentStatus, getPaymentViewState, getReconciliationReasons } from "./adminPayments.js";

test("payment view distinguishes loading, error, empty and populated states", () => {
    assert.equal(getPaymentViewState({ loading: true, payments: [] }), "loading");
    assert.equal(getPaymentViewState({ loading: false, error: "Unavailable", payments: [] }), "error");
    assert.equal(getPaymentViewState({ loading: false, error: "", payments: [] }), "empty");
    assert.equal(getPaymentViewState({ loading: false, error: "", payments: [{ id: 1 }] }), "ready");
});

test("payment lifecycle statuses display clearly and reconciliation reasons are surfaced", () => {
    assert.equal(formatPaymentStatus("reconciliation_required"), "Reconciliation Required");
    assert.equal(formatPaymentStatus("refund_pending"), "Refund Pending");
    assert.deepEqual(getReconciliationReasons({
        requires_reconciliation: true,
        reconciliation_reasons: ["Webhook event requires manual review."],
    }), ["Webhook event requires manual review."]);
    assert.deepEqual(getReconciliationReasons({ requires_reconciliation: false }), []);
});
