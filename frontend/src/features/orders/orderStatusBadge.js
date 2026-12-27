export const ORDER_STATUS_TEXT_COLORS = Object.freeze({
    pending: "#B45309",
    pending_payment: "#B45309",
    confirmed: "#0F766E",
    processing: "#1E40AF",
    shipping: "#3730A3",
    out_for_delivery: "#3730A3",
    shipped: "#6B21A8",
    delivered: "#166534",
    cancelled: "#991B1B",
});

export const PAYMENT_STATUS_TEXT_COLORS = Object.freeze({
    paid: "#166534",
    pending: "#B45309",
    authorized: "#B45309",
    failed: "#991B1B",
    refund_pending: "#3730A3",
    partially_refunded: "#9A3412",
    refunded: "#6B21A8",
});

const FALLBACK_TEXT_COLOR = "#374151";

export const ORDER_ACTION_LABELS = Object.freeze({
    processing: "Mark Processing",
    shipped: "Mark Shipped",
    out_for_delivery: "Mark Out for Delivery",
    delivered: "Mark Delivered",
});

const resolveOrderColor = (status) => {
    const key = String(status || "").trim().toLowerCase();
    return ORDER_STATUS_TEXT_COLORS[key] || FALLBACK_TEXT_COLOR;
};

const resolvePaymentColor = (paymentStatus) => {
    const key = String(paymentStatus || "").trim().toLowerCase();
    return PAYMENT_STATUS_TEXT_COLORS[key] || FALLBACK_TEXT_COLOR;
};

export const getOrderStatusTextStyle = (status) => ({ color: resolveOrderColor(status) });
export const getOrderStatusDotStyle = (status) => ({ backgroundColor: resolveOrderColor(status) });
export const getPaymentStatusTextStyle = (paymentStatus) => ({ color: resolvePaymentColor(paymentStatus) });
export const getPaymentStatusDotStyle = (paymentStatus) => ({ backgroundColor: resolvePaymentColor(paymentStatus) });

export const formatOrderStatusLabel = (status) => {
    const text = String(status || "").trim();
    if (!text) return "—";
    return text.replaceAll("_", " ").replace(/\b\w/g, (ch) => ch.toUpperCase());
};

export const getOrderTransitionActionLabel = (targetStatus) => (
    ORDER_ACTION_LABELS[targetStatus] || `Mark ${formatOrderStatusLabel(targetStatus)}`
);
