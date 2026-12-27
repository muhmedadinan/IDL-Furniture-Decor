import assert from "node:assert/strict";
import { test } from "node:test";

import {
    canCustomerCancelOrder,
    createCancellationIdempotencyKey,
    CUSTOMER_CANCELLATION_REASONS,
    orderCancellationFeedback,
    orderStatusLabel,
    paymentStatusLabel,
    sortOrderHistoryChronologically,
} from "./customerOrders.js";

test("cancellation choices match the five backend-approved reasons", () => {
    assert.deepEqual(CUSTOMER_CANCELLATION_REASONS, [
        "Ordered by mistake",
        "Found a better price",
        "Delivery taking too long",
        "No longer needed",
        "Other",
    ]);
});

test("cancellation is shown only before shipment handoff", () => {
    for (const status of ["pending_payment", "confirmed", "processing"]) {
        assert.equal(canCustomerCancelOrder({ status }), true);
    }
    for (const status of ["shipped", "out_for_delivery", "delivered", "cancelled", "expired"]) {
        assert.equal(canCustomerCancelOrder({ status }), false);
    }
});

test("order history is sorted oldest to newest and order statuses are customer readable", () => {
    const history = sortOrderHistoryChronologically([
        { created_at: "2026-01-02T10:00:00Z" },
        { created_at: "2026-01-01T10:00:00Z" },
    ]);
    assert.equal(history[0].created_at, "2026-01-01T10:00:00Z");
    assert.equal(orderStatusLabel("out_for_delivery"), "Out for Delivery");
    assert.equal(paymentStatusLabel("refund_pending"), "Refund Pending");
});

test("cancellation feedback reflects backend payment status and never infers a completed refund", () => {
    assert.match(orderCancellationFeedback({ payment_method: "razorpay", payment_status: "refund_pending" }), /pending provider confirmation/);
    assert.match(orderCancellationFeedback({ payment_method: "razorpay", payment_status: "paid" }), /no completed refund is reported/);
    assert.match(orderCancellationFeedback({ payment_method: "razorpay", payment_status: "refunded" }), /backend reports the refund as completed/);
    assert.match(orderCancellationFeedback({ payment_method: "cod", payment_status: "pending" }), /No online refund applies/);
});

test("cancellation keys are valid UUIDs", () => {
    assert.match(createCancellationIdempotencyKey(), /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
});

