import api from "./api.js";
import { getAddresses } from "./accountService.js";

const CHECKOUT_ATTEMPT_STORAGE_PREFIX = "idl.checkout.intent-attempt.v1";

const getCheckoutScope = () => {
    try {
        const user = JSON.parse(sessionStorage.getItem("user") || "null");
        return user?.id === undefined || user?.id === null ? "anonymous" : String(user.id);
    } catch {
        return "anonymous";
    }
};

const getAttemptStorageKey = () => `${CHECKOUT_ATTEMPT_STORAGE_PREFIX}:${getCheckoutScope()}`;

const normalizeAddressId = (value) => {
    const addressId = Number(value);
    if (!Number.isSafeInteger(addressId) || addressId <= 0) {
        throw new Error("Choose a valid saved delivery address.");
    }
    return addressId;
};

const hasValidOrderId = (order) => Number.isSafeInteger(order?.id) && order.id > 0;

const normalizeMoneyForFingerprint = (value) => {
    if (value === undefined || value === null || value === "") return undefined;
    const text = String(value).trim();
    if (!/^\d+(?:\.\d{1,2})?$/.test(text)) {
        throw new Error("Enter a valid wallet contribution amount.");
    }
    const [whole, fraction = ""] = text.split(".");
    return `${whole.replace(/^0+(?=\d)/, "")}.${fraction.padEnd(2, "0")}`;
};

const normalizeCartSnapshot = (value) => {
    if (value === undefined || value === null) return undefined;
    if (!Array.isArray(value) || value.length === 0) {
        throw new Error("A non-empty cart snapshot is required for COD with Wallet.");
    }
    const seenProductIds = new Set();
    const snapshot = value.map((item) => {
        const productId = Number(item?.productId);
        const quantity = Number(item?.quantity);
        if (
            !Number.isSafeInteger(productId)
            || productId <= 0
            || !Number.isSafeInteger(quantity)
            || quantity <= 0
        ) {
            throw new Error("The checkout cart snapshot is invalid. Review your cart and retry.");
        }
        if (seenProductIds.has(productId)) {
            throw new Error("The checkout cart snapshot contains a duplicate product.");
        }
        seenProductIds.add(productId);
        return { product_id: productId, quantity };
    });
    return snapshot.sort((left, right) => left.product_id - right.product_id);
};

const normalizeBuyNowItem = (value) => {
    if (value === undefined || value === null) return undefined;
    const productId = Number(value?.productId);
    const quantity = Number(value?.quantity);
    if (
        !Number.isSafeInteger(productId)
        || productId <= 0
        || !Number.isSafeInteger(quantity)
        || quantity <= 0
    ) {
        throw new Error("The Buy Now item selection is invalid. Select the product again and retry.");
    }
    return { product_id: productId, quantity };
};

const requireCodWalletSnapshot = (payload) => {
    if (
        payload.payment_method === "cod"
        && Number(payload.wallet_amount_inclusive || 0) > 0
        && !payload.buy_now_item
        && !Array.isArray(payload.cart_snapshot)
    ) {
        throw new Error("A saved cart snapshot is required for COD with Wallet. Review your cart and start checkout again.");
    }
};

const buildCheckoutPayload = ({
    deliveryAddressId,
    paymentMethod,
    couponCode,
    walletAmountInclusive,
    cartSnapshot,
    buyNowItem,
}) => {
    const addressId = normalizeAddressId(deliveryAddressId);
    const method = String(paymentMethod || "").trim().toLowerCase();
    if (!method) throw new Error("Choose a payment method.");

    const payload = {
        delivery_address_id: addressId,
        payment_method: method,
    };

    const normalizedCoupon = typeof couponCode === "string" ? couponCode.trim() : "";
    if (normalizedCoupon) payload.coupon_code = normalizedCoupon;

    const normalizedWalletAmount = normalizeMoneyForFingerprint(walletAmountInclusive);
    if (normalizedWalletAmount !== undefined) {
        payload.wallet_amount_inclusive = normalizedWalletAmount;
    }
    const normalizedBuyNow = normalizeBuyNowItem(buyNowItem);
    const normalizedCartSnapshot = normalizeCartSnapshot(cartSnapshot);
    if (normalizedBuyNow !== undefined && normalizedCartSnapshot !== undefined) {
        throw new Error("Buy Now checkout cannot be combined with a cart snapshot.");
    }
    if (normalizedBuyNow !== undefined) payload.buy_now_item = normalizedBuyNow;
    if (normalizedCartSnapshot !== undefined) payload.cart_snapshot = normalizedCartSnapshot;
    return payload;
};

const fingerprintPayload = (payload) => {
    const fingerprint = {
        delivery_address_id: payload.delivery_address_id,
        payment_method: payload.payment_method,
        coupon_code: payload.coupon_code || "",
        wallet_amount_inclusive: payload.wallet_amount_inclusive || "0.00",
    };
    if (payload.cart_snapshot) fingerprint.cart_snapshot = payload.cart_snapshot;
    if (payload.buy_now_item) fingerprint.buy_now_item = payload.buy_now_item;
    return JSON.stringify(fingerprint);
};

const checkoutRequestFromFingerprint = (fingerprint) => {
    let saved;
    try {
        saved = JSON.parse(fingerprint);
    } catch {
        throw new Error("Stored checkout request could not be recovered safely.");
    }
    if (
        !Number.isSafeInteger(saved?.delivery_address_id)
        || saved.delivery_address_id <= 0
        || typeof saved?.payment_method !== "string"
        || !saved.payment_method.trim()
        || typeof saved?.coupon_code !== "string"
        || typeof saved?.wallet_amount_inclusive !== "string"
        || !/^\d+(?:\.\d{2})$/.test(saved.wallet_amount_inclusive)
    ) {
        throw new Error("Stored checkout request could not be recovered safely.");
    }
    const request = {
        deliveryAddressId: saved.delivery_address_id,
        paymentMethod: saved.payment_method,
    };
    if (saved.buy_now_item !== undefined) {
        const buyNow = normalizeBuyNowItem({
            productId: saved.buy_now_item?.product_id,
            quantity: saved.buy_now_item?.quantity,
        });
        request.buyNowItem = { productId: buyNow.product_id, quantity: buyNow.quantity };
    }
    if (saved.cart_snapshot !== undefined) {
        const cartSnapshot = normalizeCartSnapshot(saved.cart_snapshot.map((item) => ({
            productId: item?.product_id,
            quantity: item?.quantity,
        })));
        request.cartSnapshot = cartSnapshot.map((item) => ({
            productId: item.product_id,
            quantity: item.quantity,
        }));
    }
    if (saved.coupon_code) request.couponCode = saved.coupon_code;
    if (saved.wallet_amount_inclusive !== "0.00") {
        request.walletAmountInclusive = saved.wallet_amount_inclusive;
    }
    return request;
};

const createUuid = () => {
    const cryptoApi = globalThis.crypto;
    if (typeof cryptoApi?.randomUUID === "function") return cryptoApi.randomUUID();
    if (typeof cryptoApi?.getRandomValues !== "function") {
        throw new Error("Secure checkout idempotency keys are unavailable in this browser.");
    }
    const bytes = cryptoApi.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};

const readAttempt = (storageKey = getAttemptStorageKey()) => {
    let serialized;
    try {
        serialized = globalThis.localStorage?.getItem(storageKey);
    } catch {
        throw new Error("Checkout attempt storage is unavailable. Please enable browser storage and retry.");
    }
    if (!serialized) return null;

    try {
        const attempt = JSON.parse(serialized);
        if (
            typeof attempt?.idempotencyKey !== "string"
            || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(attempt.idempotencyKey)
            || typeof attempt?.fingerprint !== "string"
        ) {
            throw new Error("Stored checkout attempt is invalid.");
        }
        return { ...attempt, storageKey };
    } catch (error) {
        if (error.message === "Stored checkout attempt is invalid.") throw error;
        throw new Error("Stored checkout attempt could not be read safely.", { cause: error });
    }
};

const writeAttempt = (attempt) => {
    try {
        const current = readAttempt(attempt.storageKey);
        if (!current || current.idempotencyKey !== attempt.idempotencyKey) return false;
        globalThis.localStorage.setItem(attempt.storageKey, JSON.stringify({
            idempotencyKey: attempt.idempotencyKey,
            fingerprint: attempt.fingerprint,
            intentId: attempt.intentId ?? null,
        }));
        return true;
    } catch {
        throw new Error("Checkout attempt could not be saved. Please enable browser storage and retry.");
    }
};

const storeNewAttempt = (attempt) => {
    try {
        const current = readAttempt(attempt.storageKey);
        if (current) return current;
        globalThis.localStorage.setItem(attempt.storageKey, JSON.stringify({
            idempotencyKey: attempt.idempotencyKey,
            fingerprint: attempt.fingerprint,
            intentId: null,
        }));
        return attempt;
    } catch {
        throw new Error("Checkout attempt could not be saved. Please enable browser storage and retry.");
    }
};

const clearAttempt = (expectedAttempt) => {
    if (!expectedAttempt) return false;
    const attempt = readAttempt(expectedAttempt.storageKey);
    if (!attempt) return;
    if (attempt.idempotencyKey !== expectedAttempt.idempotencyKey) return false;
    try {
        globalThis.localStorage.removeItem(attempt.storageKey);
        return true;
    } catch {
        throw new Error("Checkout attempt could not be cleared from browser storage.");
    }
};

const getOrCreateAttempt = (payload) => {
    const fingerprint = fingerprintPayload(payload);
    const existing = readAttempt();
    if (existing) {
        if (existing.fingerprint !== fingerprint) {
            throw new Error("A different checkout attempt is still active. Resume or explicitly cancel it before starting another checkout.");
        }
        return existing;
    }

    const attempt = {
        storageKey: getAttemptStorageKey(),
        idempotencyKey: createUuid(),
        fingerprint,
        intentId: null,
    };
    const stored = storeNewAttempt(attempt);
    if (stored.idempotencyKey !== attempt.idempotencyKey) {
        if (stored.fingerprint !== fingerprint) {
            throw new Error("A different checkout attempt is still active. Resume or explicitly cancel it before starting another checkout.");
        }
        return stored;
    }
    return stored;
};

export const getPersistedCheckoutAttempt = () => {
    const attempt = readAttempt();
    if (!attempt) return null;
    return {
        idempotencyKey: attempt.idempotencyKey,
        fingerprint: attempt.fingerprint,
        intentId: attempt.intentId ?? null,
        storageKey: attempt.storageKey,
        request: checkoutRequestFromFingerprint(attempt.fingerprint),
    };
};

export const isCheckoutAttemptScopeCurrent = (attempt) => (
    Boolean(attempt?.storageKey) && attempt.storageKey === getAttemptStorageKey()
);

export const persistRecoveredCheckoutIntentId = (expectedIdempotencyKey, intentId) => {
    const normalizedIntentId = Number(intentId);
    if (!Number.isSafeInteger(normalizedIntentId) || normalizedIntentId <= 0) return false;
    const attempt = readAttempt();
    if (
        !attempt
        || attempt.idempotencyKey !== expectedIdempotencyKey
        || (attempt.intentId !== null
            && attempt.intentId !== undefined
            && String(attempt.intentId) !== String(normalizedIntentId))
    ) return false;
    return writeAttempt({ ...attempt, intentId: normalizedIntentId });
};

export const clearPersistedCheckoutAttempt = (expectedIdempotencyKey) => {
    if (typeof expectedIdempotencyKey !== "string" || !expectedIdempotencyKey) return false;
    const attempt = readAttempt();
    if (!attempt || attempt.idempotencyKey !== expectedIdempotencyKey) return false;
    return clearAttempt(attempt);
};

const persistIntentId = (attempt, response) => {
    const intentId = response?.intent?.id;
    if (intentId !== undefined && intentId !== null) {
        writeAttempt({ ...attempt, intentId });
    }
};

export const getCheckoutAddresses = async () => {
    const response = await getAddresses();
    if (!response?.success || !Array.isArray(response.addresses)) {
        throw new Error(response?.message || "Saved addresses could not be loaded.");
    }
    return response.addresses;
};

export const getCheckoutShipping = async () => {
    const response = (await api.get("commerce/shipping/")).data;
    const amount = response?.shipping_charge;
    if (
        !response?.success
        || (typeof amount !== "string" && typeof amount !== "number")
        || !/^\d+(?:\.\d{1,2})?$/.test(String(amount))
    ) {
        throw new Error(response?.message || "Shipping charge is unavailable.");
    }
    return amount;
};

export const createCheckoutIntent = async (checkoutRequest) => {
    const payload = buildCheckoutPayload(checkoutRequest);
    requireCodWalletSnapshot(payload);
    const attempt = getOrCreateAttempt(payload);
    let response;
    try {
        response = await api.post("orders/", {
            ...payload,
            idempotency_key: attempt.idempotencyKey,
        });
    } catch (error) {
        const confirmedWalletBalanceRejection = (
            error?.response?.status === 400
            && error.response.data?.code === "insufficient_wallet_balance"
            && Number(payload.wallet_amount_inclusive) > 0
            && !attempt.intentId
        );
        const confirmedWalletStockFailure = (
            payload.payment_method === "wallet"
            && error?.response?.status === 409
            && error.response.data?.message === "Stock was unavailable before payment completed. No Order was created."
        );
        if (confirmedWalletBalanceRejection || confirmedWalletStockFailure) clearAttempt(attempt);
        throw error;
    }
    persistIntentId(attempt, response.data);

    if (
        response.data?.success
        && (hasValidOrderId(response.data?.order) || response.data?.disposition === "wallet_credited")
    ) {
        clearAttempt(attempt);
    }
    return response.data;
};

const CHECKOUT_UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const getCheckoutAttemptStatus = async (idempotencyKey) => {
    const normalizedKey = typeof idempotencyKey === "string" ? idempotencyKey.trim() : "";
    if (!CHECKOUT_UUID_PATTERN.test(normalizedKey)) {
        throw new Error("Stored checkout idempotency key is invalid.");
    }
    const response = await api.get(`orders/checkout-attempts/${encodeURIComponent(normalizedKey)}/`);
    return response.data;
};

export const resumeCheckoutIntent = createCheckoutIntent;

// Keep the existing service API for CheckoutPage. COD without a wallet tender
// remains the same direct Order request; intent-backed methods use the backend
// idempotent Checkout Intent endpoint.
export const createCheckoutOrder = async (checkoutRequest) => {
    const payload = buildCheckoutPayload(checkoutRequest);
    requireCodWalletSnapshot(payload);
    if (["razorpay", "wallet"].includes(payload.payment_method)) {
        return createCheckoutIntent(checkoutRequest);
    }

    const usesWallet = Number(payload.wallet_amount_inclusive || 0) > 0;
    const attempt = usesWallet ? getOrCreateAttempt(payload) : null;
    let response;
    try {
        response = await api.post("orders/", attempt
            ? { ...payload, idempotency_key: attempt.idempotencyKey }
            : payload);
    } catch (error) {
        if (
            attempt
            && error?.response?.status === 400
            && error.response.data?.success === false
            && error.response.data?.code === "insufficient_wallet_balance"
        ) clearAttempt(attempt);
        throw error;
    }
    if (attempt && response.data?.success && hasValidOrderId(response.data?.order)) clearAttempt(attempt);
    return response.data;
};

export const createRazorpayOrderForIntent = async (intentId) => {
    if (intentId === undefined || intentId === null || String(intentId).trim() === "") {
        throw new Error("A checkout intent is required to create a Razorpay order.");
    }
    const response = await api.post(`orders/checkout-intents/${encodeURIComponent(intentId)}/razorpay/order/`, {});
    return response.data;
};

export const verifyRazorpayIntentPayment = async (intentId, paymentDetails) => {
    if (intentId === undefined || intentId === null || String(intentId).trim() === "") {
        throw new Error("A checkout intent is required to verify payment.");
    }
    const payload = {
        razorpay_order_id: paymentDetails?.razorpay_order_id,
        razorpay_payment_id: paymentDetails?.razorpay_payment_id,
        razorpay_signature: paymentDetails?.razorpay_signature,
    };
    if (Object.values(payload).some((value) => typeof value !== "string" || !value.trim())) {
        throw new Error("Complete Razorpay payment details are required for verification.");
    }
    const attempt = readAttempt();
    const matchingAttempt = attempt && String(attempt.intentId) === String(intentId) ? attempt : null;

    const response = await api.post(
        `orders/checkout-intents/${encodeURIComponent(intentId)}/razorpay/verify/`,
        payload,
    );
    if (
        response.data?.success
        && (
            hasValidOrderId(response.data?.order)
            || ["inventory_committed", "wallet_credited"].includes(response.data?.disposition)
        )
    ) {
        clearAttempt(matchingAttempt);
    }
    return response.data;
};

export const cancelCheckoutIntent = async (intentId) => {
    if (intentId === undefined || intentId === null || String(intentId).trim() === "") {
        throw new Error("A checkout intent is required for cancellation.");
    }
    const attempt = readAttempt();
    const matchingAttempt = attempt && String(attempt.intentId) === String(intentId) ? attempt : null;
    const response = await api.post(`orders/checkout-intents/${encodeURIComponent(intentId)}/cancel/`);
    if (
        response.data?.success === true
        && String(response.data?.intent?.id) === String(intentId)
        && response.data?.intent?.status === "expired"
    ) {
        clearAttempt(matchingAttempt);
    }
    return response.data;
};
