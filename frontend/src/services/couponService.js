import api from "./api.js";

const APPLIED_COUPON_STORAGE_PREFIX = "idl.cart.applied-coupon.v1";

const getCouponStorageKey = () => {
    try {
        const user = JSON.parse(globalThis.sessionStorage?.getItem("user") || "null");
        const scope = user?.id === undefined || user?.id === null ? "anonymous" : String(user.id);
        return `${APPLIED_COUPON_STORAGE_PREFIX}:${scope}`;
    } catch {
        return `${APPLIED_COUPON_STORAGE_PREFIX}:anonymous`;
    }
};

export const getSavedCouponCode = () => {
    try {
        const value = globalThis.sessionStorage?.getItem(getCouponStorageKey());
        return typeof value === "string" ? value.trim().toUpperCase() : "";
    } catch {
        return "";
    }
};

export const saveCouponCode = (code) => {
    const normalized = typeof code === "string" ? code.trim().toUpperCase() : "";
    if (!normalized) {
        clearSavedCouponCode();
        return;
    }
    try {
        globalThis.sessionStorage?.setItem(getCouponStorageKey(), normalized);
    } catch {
        // Ignore storage errors; backend validation remains authoritative.
    }
};

export const clearSavedCouponCode = () => {
    try {
        globalThis.sessionStorage?.removeItem(getCouponStorageKey());
    } catch {
        // Ignore storage errors.
    }
};

export const previewCoupon = async (couponCode, config = {}, buyNowItem = null) => {
    const normalized = typeof couponCode === "string" ? couponCode.trim() : "";
    if (!normalized) {
        throw new Error("Enter a coupon code.");
    }
    const payload = { coupon_code: normalized };
    if (buyNowItem) {
        const productId = Number(buyNowItem.productId);
        const quantity = Number(buyNowItem.quantity);
        if (Number.isSafeInteger(productId) && productId > 0 && Number.isSafeInteger(quantity) && quantity > 0) {
            payload.buy_now_item = { product_id: productId, quantity };
        }
    }
    const response = await api.post("coupons/preview/", payload, config);
    return response.data;
};

export const couponErrorMessage = (error) => {
    const data = error?.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error?.message
        || "Coupon could not be applied.";
};
