import api from "./api.js";

const requireCollection = (response, key, fallback) => {
    if (!response?.success || !Array.isArray(response[key])) {
        throw new Error(response?.message || fallback);
    }
    return response[key];
};

export const getMyOrders = async () => {
    const response = (await api.get("orders/")).data;
    return requireCollection(response, "orders", "Your orders could not be loaded.");
};

export const getCustomerOrder = async (orderId) => {
    const response = (await api.get(`orders/${encodeURIComponent(orderId)}/`)).data;
    if (!response?.success || !response.order) {
        throw new Error(response?.message || "This order could not be loaded.");
    }
    return response.order;
};

export const getCustomerOrderHistory = async (orderId) => {
    const response = (await api.get(`orders/${encodeURIComponent(orderId)}/history/`)).data;
    return requireCollection(response, "history", "Order status history could not be loaded.");
};

export const requestCustomerOrderCancellation = async (orderId, payload) => (
    (await api.post(`orders/${encodeURIComponent(orderId)}/cancel/`, payload)).data
);

export const createCustomerRazorpayOrder = async (orderId) => {
    const response = (await api.post(`orders/${encodeURIComponent(orderId)}/razorpay/order/`)).data;
    const checkout = response?.checkout;
    if (!response?.success || !checkout || checkout.order_id !== Number(orderId)) {
        throw new Error(response?.message || "Secure payment could not be prepared.");
    }
    return checkout;
};

export const verifyCustomerRazorpayPayment = async (orderId, paymentDetails) => (
    (await api.post(`orders/${encodeURIComponent(orderId)}/razorpay/verify/`, {
        razorpay_order_id: paymentDetails.razorpay_order_id,
        razorpay_payment_id: paymentDetails.razorpay_payment_id,
        razorpay_signature: paymentDetails.razorpay_signature,
    })).data
);
