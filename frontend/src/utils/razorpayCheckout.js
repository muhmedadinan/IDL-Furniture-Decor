const CHECKOUT_SDK_URL = "https://checkout.razorpay.com/v1/checkout.js";
const SDK_LOAD_TIMEOUT_MS = 15000;
const sdkPromises = new WeakMap();

export function loadRazorpayCheckoutSdk({ browserWindow = globalThis.window, dom = globalThis.document } = {}) {
    if (typeof browserWindow?.Razorpay === "function") return Promise.resolve(browserWindow.Razorpay);
    if (!browserWindow || !dom) return Promise.reject(new Error("Secure payment is unavailable in this browser."));
    const existingPromise = sdkPromises.get(browserWindow);
    if (existingPromise) return existingPromise;

    let resolveLoad;
    let rejectLoad;
    const sdkPromise = new Promise((resolve, reject) => {
        resolveLoad = resolve;
        rejectLoad = reject;
    });
    sdkPromises.set(browserWindow, sdkPromise);

    let script;
    let timeoutId;
    let settled = false;
    const cleanupListeners = () => {
        globalThis.clearTimeout(timeoutId);
        script?.removeEventListener("load", onLoad);
        script?.removeEventListener("error", onError);
    };
    const removeFailedScript = () => {
        if (typeof script?.remove === "function") {
            script.remove();
        } else if (script?.parentNode) {
            script.parentNode.removeChild(script);
        }
    };
    const fail = (error) => {
        if (settled) return;
        settled = true;
        cleanupListeners();
        removeFailedScript();
        if (sdkPromises.get(browserWindow) === sdkPromise) {
            sdkPromises.delete(browserWindow);
        }
        rejectLoad(error);
    };
    const onLoad = () => {
        if (settled) return;
        if (typeof browserWindow.Razorpay === "function") {
            settled = true;
            cleanupListeners();
            resolveLoad(browserWindow.Razorpay);
        } else {
            fail(new Error("Secure payment could not be initialized. Please try again."));
        }
    };
    const onError = () => {
        fail(new Error("Razorpay Checkout could not be loaded. Check your connection and try again."));
    };

    try {
        script = dom.querySelector('script[data-razorpay-checkout="true"]');
        const existing = Boolean(script);
        if (!script) {
            script = dom.createElement("script");
            script.src = CHECKOUT_SDK_URL;
            script.async = true;
            script.dataset.razorpayCheckout = "true";
        }
        script.addEventListener("load", onLoad, { once: true });
        script.addEventListener("error", onError, { once: true });
        timeoutId = globalThis.setTimeout(onError, SDK_LOAD_TIMEOUT_MS);
        if (!existing) dom.head.appendChild(script);
    } catch {
        fail(new Error("Razorpay Checkout could not be loaded. Check your connection and try again."));
    }
    return sdkPromise;
}

export function validateRazorpayCheckoutOrder(checkout) {
    if (
        !checkout
        || typeof checkout.key_id !== "string"
        || !checkout.key_id.startsWith("rzp_test_")
        || typeof checkout.razorpay_order_id !== "string"
        || !/^[A-Za-z0-9_]{1,128}$/.test(checkout.razorpay_order_id)
        || !Number.isSafeInteger(checkout.amount)
        || checkout.amount <= 0
        || checkout.currency !== "INR"
    ) {
        throw new Error("Razorpay Test Mode payment configuration is incomplete or unavailable. Please contact support.");
    }
    return checkout;
}

export function buildRazorpayCheckoutOptions(checkout, order, { onSuccess, onDismiss }) {
    validateRazorpayCheckoutOrder(checkout);
    return {
        key: checkout.key_id,
        amount: checkout.amount,
        currency: checkout.currency,
        name: "IDL Furniture & Decor",
        description: `Order ${order.order_number || order.id}`,
        order_id: checkout.razorpay_order_id,
        theme: { color: "#000000" },
        handler: onSuccess,
        modal: { ondismiss: onDismiss },
    };
}

export function createPaymentSessionGuard() {
    let finished = false;
    return () => {
        if (finished) return false;
        finished = true;
        return true;
    };
}

export async function refreshOrderAfterPaymentUncertainty(fetchOrder) {
    try {
        return await fetchOrder();
    } catch {
        return null;
    }
}

export async function verifyRazorpayCallbackOnServer({ orderId, paymentDetails, verify, fetchOrder }) {
    try {
        const result = await verify(orderId, paymentDetails);
        if (!result?.success || !result.order) {
            throw new Error(result?.message || "Payment verification is not confirmed yet.");
        }
        return { verified: true, result, order: result.order, error: null };
    } catch (error) {
        return {
            verified: false,
            result: null,
            order: await refreshOrderAfterPaymentUncertainty(fetchOrder),
            error,
        };
    }
}
