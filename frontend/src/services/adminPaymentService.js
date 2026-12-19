import api from "./api.js";

export const getAdminPayments = async ({
    page = 1, pageSize = 10, orderNumber = "", statusType = "", status = "", requiresReconciliation = "",
} = {}) => {
    const params = { page, page_size: pageSize };
    if (orderNumber.trim()) params.order_number = orderNumber.trim();
    if (statusType && status) {
        params.status_type = statusType;
        params.status = status;
    }
    if (requiresReconciliation) params.requires_reconciliation = requiresReconciliation;
    return (await api.get("admin/payments/", { params })).data;
};

export const getAdminPayment = async (orderId) => (
    (await api.get(`admin/payments/${encodeURIComponent(orderId)}/`)).data
);

export const reconcileAdminRefund = async (refundId) => (
    (await api.post(`admin/payments/razorpay/refunds/${encodeURIComponent(refundId)}/reconcile/`)).data
);
