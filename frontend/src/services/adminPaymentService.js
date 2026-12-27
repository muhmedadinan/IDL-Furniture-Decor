import api from "./api.js";

export const getAdminPayments = async ({
    page = 1,
    pageSize = 10,
    orderNumber = "",
    search = "",
    paymentMethod = "",
    statusType = "",
    status = "",
    requiresReconciliation = "",
    signal,
} = {}) => {
    const params = { page, page_size: pageSize };
    if (orderNumber.trim()) params.order_number = orderNumber.trim();
    if (search.trim()) params.search = search.trim();
    if (paymentMethod) params.payment_method = paymentMethod;
    if (statusType && status) {
        params.status_type = statusType;
        params.status = status;
    }
    if (requiresReconciliation) params.requires_reconciliation = requiresReconciliation;
    return (await api.get("admin/payments/", { params, signal })).data;
};

export const getAdminPayment = async (orderId) => (
    (await api.get(`admin/payments/${encodeURIComponent(orderId)}/`)).data
);

export const recordAdminCODCollection = async (orderId, idempotencyKey) => (
    (await api.post(
        `admin/payments/${encodeURIComponent(orderId)}/cod-collect/`,
        { idempotency_key: idempotencyKey },
    )).data
);

export const submitAdminRefund = async (refundId) => (
    (await api.post(`admin/payments/razorpay/refunds/${encodeURIComponent(refundId)}/submit/`, {})).data
);

export const reconcileAdminRefund = async (refundId) => (
    (await api.post(`admin/payments/razorpay/refunds/${encodeURIComponent(refundId)}/reconcile/`)).data
);
