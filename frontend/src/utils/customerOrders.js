export const CUSTOMER_CANCELLATION_REASONS = Object.freeze([
    "Ordered by mistake",
    "Found a better price",
    "Delivery taking too long",
    "No longer needed",
    "Other",
]);

export const CUSTOMER_CANCELLABLE_STATUSES = new Set([
    "pending_payment",
    "confirmed",
    "processing",
]);

const ORDER_STATUS_LABELS = Object.freeze({
    pending_payment: "Pending Payment",
    confirmed: "Confirmed",
    processing: "Processing",
    shipped: "Shipped",
    out_for_delivery: "Out for Delivery",
    delivered: "Delivered",
    cancelled: "Cancelled",
    expired: "Expired",
});

const PAYMENT_STATUS_LABELS = Object.freeze({
    pending: "Pending",
    authorized: "Authorized",
    paid: "Paid",
    failed: "Failed",
    refund_pending: "Refund Pending",
    partially_refunded: "Partially Refunded",
    refunded: "Refunded",
});

export const orderStatusLabel = (status) => ORDER_STATUS_LABELS[status] || "Status unavailable";
export const paymentStatusLabel = (status) => PAYMENT_STATUS_LABELS[status] || "Status unavailable";
export const canCustomerCancelOrder = (order) => CUSTOMER_CANCELLABLE_STATUSES.has(order?.status);

export function sortOrderHistoryChronologically(history) {
    return [...(Array.isArray(history) ? history : [])].sort((first, second) => {
        const firstTime = Date.parse(first.created_at) || 0;
        const secondTime = Date.parse(second.created_at) || 0;
        return firstTime - secondTime;
    });
}

export function orderCancellationFeedback(order) {
    if (order?.payment_method !== "razorpay") return "The order is cancelled. No online refund applies to this payment method.";
    if (order.payment_status === "refunded") return "The backend reports the refund as completed.";
    if (order.payment_status === "partially_refunded") return "The backend reports a partial refund; the remaining payment status is shown below.";
    if (order.payment_status === "refund_pending") return "Refund processing is pending provider confirmation.";
    return `The backend reports payment as ${paymentStatusLabel(order.payment_status).toLowerCase()}; no completed refund is reported.`;
}

export function orderErrorMessage(error, fallback = "Something went wrong. Please try again.") {
    const data = error?.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error?.message || fallback;
}

export function createCancellationIdempotencyKey() {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (character) => {
        const random = Math.floor(Math.random() * 16);
        return (character === "x" ? random : ((random & 0x3) | 0x8)).toString(16);
    });
}
