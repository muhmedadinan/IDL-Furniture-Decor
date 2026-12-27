import api from "./api";

const get = async (path, params) => {
    if (!params) return (await api.get(path)).data;
    const { signal, ...queryParams } = params;
    return (await api.get(path, {
        params: queryParams,
        ...(signal ? { signal } : {}),
    })).data;
};
const post = async (path, data) => (await api.post(path, data)).data;
const patch = async (path, data) => (await api.patch(path, data)).data;
const remove = async (path) => (await api.delete(path)).data;

export const getAdminDashboard = (params) => get("admin/dashboard/", params);
export const getAdminRefunds = (params) => get("admin/refunds/", params);
export const getAdminOrders = (params) => get("admin/orders/", params);
export const getAdminOrder = (id) => get(`admin/orders/${encodeURIComponent(id)}/`);
export const transitionAdminOrderStatus = (id, data) => post(`admin/orders/${encodeURIComponent(id)}/status/`, data);
export const getAdminInventory = (params) => get("admin/inventory/", params);
export const adjustAdminStock = (data) => post("admin/inventory/", data);
export const getAdminCoupons = (params) => get("admin/coupons/", params);
export const createAdminCoupon = (data) => post("admin/coupons/", data);
export const updateAdminCoupon = (id, data) => patch(`admin/coupons/${encodeURIComponent(id)}/`, data);
export const deleteAdminCoupon = (id) => remove(`admin/coupons/${encodeURIComponent(id)}/`);
export const getAdminOffers = (params) => get("admin/offers/", params);
export const createAdminOffer = (data) => post("admin/offers/", data);
export const updateAdminOffer = (id, data) => patch(`admin/offers/${encodeURIComponent(id)}/`, data);
export const deleteAdminOffer = (id) => remove(`admin/offers/${encodeURIComponent(id)}/`);
