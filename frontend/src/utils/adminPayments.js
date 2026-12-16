export function formatPaymentStatus(status) {
    if (!status) return "Unavailable";
    return status.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function getReconciliationReasons(payment) {
    return Array.isArray(payment?.reconciliation_reasons) ? payment.reconciliation_reasons : [];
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
