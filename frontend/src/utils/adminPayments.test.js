import test from "node:test";
import assert from "node:assert/strict";
import { formatPaymentStatus, getPaymentViewState, getReconciliationReasons, getRefundReconciliationCandidate } from "./adminPayments.js";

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

test("refund reconciliation is offered only for the exact matching pending webhook and successful provider operation", () => {
    const payment = {
        requires_reconciliation: true,
        refunds: [{ id: 4, provider: "razorpay", provider_refund_id: "rfnd_1", payment_event_id: 8, amount: "50.00", currency: "INR", status: "requested" }],
        payment_events: [{ id: 8, provider: "razorpay", provider_capture_id: "pay_1", attempt_id: 2 }],
        provider_operations: [{ refund_id: 4, operation_type: "create_refund", status: "succeeded", provider_reference_id: "rfnd_1" }],
        webhook_events: [{ refund_id: 4, payment_event_id: 8, attempt_id: 2, event_type: "refund.processed", status: "reconciliation_required", provider_refund_id: "rfnd_1", provider_payment_id: "pay_1", amount_paise: 5000, currency: "INR" }],
    };

    assert.equal(getRefundReconciliationCandidate(payment), payment.refunds[0]);
    assert.equal(getRefundReconciliationCandidate({ ...payment, requires_reconciliation: false }), null);
    assert.equal(getRefundReconciliationCandidate({ ...payment, webhook_events: [{ ...payment.webhook_events[0], provider_refund_id: "rfnd_other" }] }), null);
    assert.equal(getRefundReconciliationCandidate({ ...payment, webhook_events: [{ ...payment.webhook_events[0], amount_paise: 5001 }] }), null);
    assert.equal(getRefundReconciliationCandidate({ ...payment, provider_operations: [{ ...payment.provider_operations[0], status: "unknown" }] }), null);
});
