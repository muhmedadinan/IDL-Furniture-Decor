import api from "./api.js";

export const RETURN_REASONS = [
    "Damaged or defective",
    "Wrong item received",
    "Missing parts",
    "Item not as described",
    "No longer needed",
    "Other",
];

export const RETURN_STATUS_LABELS = {
    pending_review: "Pending review",
    approved: "Approved",
    rejected: "Rejected",
};

export const returnStatusLabel = (status) => (
    RETURN_STATUS_LABELS[status] || String(status || "Unknown").replaceAll("_", " ")
);

export const createReturnIdempotencyKey = () => {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID();
    }
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (ch) => {
        const rand = Math.floor(Math.random() * 16);
        return (ch === "x" ? rand : (rand & 0x3) | 0x8).toString(16);
    });
};

export const getCustomerOrderReturns = async (orderId) => (
    (await api.get(`orders/${encodeURIComponent(orderId)}/returns/`)).data
);

export const submitCustomerOrderReturn = async (orderId, payload) => (
    (await api.post(`orders/${encodeURIComponent(orderId)}/returns/`, payload)).data
);

export const getAdminReturnRequests = async ({ status = "", page = 1, pageSize = 20, signal } = {}) => {
    const params = { page, page_size: pageSize };
    if (status) params.status = status;
    return (await api.get("admin/returns/", { params, signal })).data;
};

export const approveAdminReturnRequest = async (returnId, payload) => (
    (await api.post(`admin/returns/${encodeURIComponent(returnId)}/approve/`, payload)).data
);

export const rejectAdminReturnRequest = async (returnId, payload) => (
    (await api.post(`admin/returns/${encodeURIComponent(returnId)}/reject/`, payload)).data
);
