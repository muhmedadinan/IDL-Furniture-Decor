const inrFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
});

export function formatPaymentStatus(status) {
    if (!status) return "Unavailable";
    return status.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function formatPaymentMethodLabel(method) {
    if (method === "cod") return "Cash on Delivery";
    if (method === "razorpay") return "Razorpay";
    if (method === "wallet") return "Wallet";
    return formatPaymentStatus(method);
}

export function formatPaymentCurrency(amount, currency = "INR") {
    const numeric = Number(amount);
    if (!Number.isFinite(numeric)) return "—";
    if (!currency || currency === "INR") return inrFormatter.format(numeric);
    return `${currency} ${numeric.toFixed(2)}`;
}

export function getPaymentOrderCode(payment) {
    if (payment?.id) return `ORD-${payment.id}`;
    return formatAdminOrderNumber(payment?.order_number);
}

export function getPaymentReferenceLine(payment) {
    if (!payment) return "—";
    if (payment.payment_method === "cod") {
        const prefix = `PAY-${payment.id}`;
        const statusRef = payment.cod_collected_at
            ? `COD-DEL-${payment.id}`
            : (payment.status === "cancelled" ? "CANCELLED" : "Awaiting collection");
        return `${prefix} · ${statusRef}`;
    }
    if (payment.payment_method === "wallet") {
        return `PAY-${payment.id} · WAL-${payment.id}`;
    }
    const providerRef = payment.provider_capture_id
        || payment.provider_order_id
        || "No provider ref";
    return `PAY-${payment.id} · ${providerRef}`;
}

export function getPaymentStatusTone(status) {
    if (status === "paid") return "paid";
    if (status === "pending" || status === "authorized" || status === "refund_pending") return "pending";
    if (status === "refunded" || status === "partially_refunded") return "refunded";
    if (status === "failed") return "failed";
    return "neutral";
}

export function getReconciliationReasons(payment) {
    return Array.isArray(payment?.reconciliation_reasons) ? payment.reconciliation_reasons : [];
}

function amountToPaise(value) {
    const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(String(value ?? ""));
    if (!match) return null;
    const paise = Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0"));
    return Number.isSafeInteger(paise) ? paise : null;
}

export function getRefundReconciliationCandidate(payment) {
    if (!payment?.requires_reconciliation) return null;

    for (const refund of payment.refunds || []) {
        if (!refund?.id || refund.provider !== "razorpay"
            || !["requested", "processing", "succeeded"].includes(refund.status)) continue;

        const operation = (payment.provider_operations || []).find((item) => (
            item.refund_id === refund.id
            && item.operation_type === "create_refund"
            && item.status === "succeeded"
            && typeof item.provider_reference_id === "string"
            && item.provider_reference_id.length > 0
            && (!refund.provider_refund_id || refund.provider_refund_id === item.provider_reference_id)
        ));
        if (!operation) continue;

        const capture = (payment.payment_events || []).find((item) => (
            item.id === refund.payment_event_id
            && item.provider === "razorpay"
            && typeof item.provider_capture_id === "string"
            && item.provider_capture_id.length > 0
        ));
        if (!capture) continue;

        const expectedPaise = amountToPaise(refund.amount);
        const event = (payment.webhook_events || []).find((item) => (
            item.event_type === "refund.processed"
            && item.status === "reconciliation_required"
            && item.provider_refund_id === operation.provider_reference_id
            && item.provider_payment_id === capture.provider_capture_id
            && item.amount_paise === expectedPaise
            && item.currency === refund.currency
        ));

        if (event && (event.refund_id == null || event.refund_id === refund.id)
            && (event.payment_event_id == null || event.payment_event_id === capture.id)
            && (event.attempt_id == null || event.attempt_id === capture.attempt_id)) {
            return refund;
        }
    }
    return null;
}

export function formatAdminOrderNumber(value) {
    return value ? String(value) : "Order number unavailable";
}

export function getPaymentViewState({ loading, error, payments }) {
    if (loading) return "loading";
    if (error) return "error";
    if (!payments?.length) return "empty";
    return "ready";
}
