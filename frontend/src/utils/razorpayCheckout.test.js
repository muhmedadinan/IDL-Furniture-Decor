import assert from "node:assert/strict";
import { test } from "node:test";

import {
    buildRazorpayCheckoutOptions,
    createPaymentSessionGuard,
    loadRazorpayCheckoutSdk,
    refreshOrderAfterPaymentUncertainty,
    validateRazorpayCheckoutOrder,
    verifyRazorpayCallbackOnServer,
} from "./razorpayCheckout.js";

function createScriptEnvironment() {
    const scripts = [];
    const browserWindow = {};
    const dom = {
        querySelector: () => [...scripts].reverse().find((script) => !script.removed) || null,
        createElement: (tag) => {
            assert.equal(tag, "script");
            const listeners = new Map();
            return {
                dataset: {},
                addEventListener: (event, callback) => listeners.set(event, callback),
                removeEventListener: (event) => listeners.delete(event),
                remove: function remove() { this.removed = true; },
                fire: (event) => listeners.get(event)?.(),
            };
        },
        head: {
            appendChild: (script) => scripts.push(script),
        },
    };
    return { browserWindow, dom, scripts };
}

test("loads the official Razorpay Checkout SDK once and resolves the constructor", async () => {
    const listeners = new Map();
    const script = {
        dataset: {},
        addEventListener: (event, callback) => listeners.set(event, callback),
        removeEventListener: (event) => listeners.delete(event),
    };
    let appended;
    let appendCount = 0;
    const dom = {
        querySelector: () => null,
        createElement: (tag) => {
            assert.equal(tag, "script");
            return script;
        },
        head: {
            appendChild: (element) => {
                appendCount += 1;
                appended = element;
                assert.equal(element.src, "https://checkout.razorpay.com/v1/checkout.js");
            },
        },
    };
    const browserWindow = {};
    const pending = loadRazorpayCheckoutSdk({ browserWindow, dom });
    assert.equal(appended, script);
    const Checkout = function Checkout() {};
    browserWindow.Razorpay = Checkout;
    listeners.get("load")();
    assert.equal(await pending, Checkout);
    assert.equal(await loadRazorpayCheckoutSdk({ browserWindow, dom }), Checkout);
    assert.equal(appendCount, 1);
});

test("removes a failed script and creates a fresh script on retry", async () => {
    const { browserWindow, dom, scripts } = createScriptEnvironment();
    const firstAttempt = loadRazorpayCheckoutSdk({ browserWindow, dom });
    const failedScript = scripts[0];

    failedScript.fire("error");
    await assert.rejects(firstAttempt, /could not be loaded/i);
    assert.equal(failedScript.removed, true);
    assert.equal(dom.querySelector('script[data-razorpay-checkout="true"]'), null);

    const retry = loadRazorpayCheckoutSdk({ browserWindow, dom });
    assert.equal(scripts.length, 2);
    const Checkout = function Checkout() {};
    browserWindow.Razorpay = Checkout;
    scripts[1].fire("load");
    assert.equal(await retry, Checkout);
});

test("concurrent SDK loader calls share one promise and one script", async () => {
    const { browserWindow, dom, scripts } = createScriptEnvironment();
    const first = loadRazorpayCheckoutSdk({ browserWindow, dom });
    const second = loadRazorpayCheckoutSdk({ browserWindow, dom });

    assert.equal(first, second);
    assert.equal(scripts.length, 1);
    const Checkout = function Checkout() {};
    browserWindow.Razorpay = Checkout;
    scripts[0].fire("load");
    assert.deepEqual(await Promise.all([first, second]), [Checkout, Checkout]);
});

test("successful SDK loading remains cached without duplicate script injection", async () => {
    const { browserWindow, dom, scripts } = createScriptEnvironment();
    const pending = loadRazorpayCheckoutSdk({ browserWindow, dom });
    const Checkout = function Checkout() {};
    browserWindow.Razorpay = Checkout;
    scripts[0].fire("load");
    assert.equal(await pending, Checkout);

    assert.equal(await loadRazorpayCheckoutSdk({ browserWindow, dom }), Checkout);
    assert.equal(scripts.length, 1);
});

test("uses the backend-created Test Mode order details in Standard Checkout options", () => {
    const onSuccess = () => {};
    const onDismiss = () => {};
    const checkout = {
        key_id: "rzp_test_public",
        razorpay_order_id: "order_test_123",
        amount: 10050,
        currency: "INR",
        order_id: 47,
    };
    const options = buildRazorpayCheckoutOptions(checkout, { id: 47, order_number: "IDL-47" }, {
        onSuccess,
        onDismiss,
    });

    assert.equal(options.key, checkout.key_id);
    assert.equal(options.order_id, checkout.razorpay_order_id);
    assert.equal(options.amount, checkout.amount);
    assert.equal(options.currency, checkout.currency);
    assert.equal(options.description, "Order IDL-47");
    assert.equal(options.handler, onSuccess);
    assert.equal(options.modal.ondismiss, onDismiss);
    assert.equal("key_secret" in options, false);
});

test("rejects live keys and malformed or incomplete backend payment setup", () => {
    assert.throws(() => validateRazorpayCheckoutOrder({
        key_id: "rzp_live_secret",
        razorpay_order_id: "order_test_1",
        amount: 100,
        currency: "INR",
    }), /Test Mode/);
    assert.throws(() => validateRazorpayCheckoutOrder({
        key_id: "rzp_test_public",
        razorpay_order_id: "order_test_1",
        amount: 0,
        currency: "INR",
    }));
});

test("payment session guard accepts only one success, dismiss, or failure completion", () => {
    const finishSession = createPaymentSessionGuard();
    assert.equal(finishSession(), true);
    assert.equal(finishSession(), false);
    assert.equal(finishSession(), false);
});

test("successful Standard Checkout callback is accepted only from the backend verification result", async () => {
    const order = { id: 47, status: "confirmed", payment_status: "paid" };
    const details = {
        razorpay_order_id: "order_test_123",
        razorpay_payment_id: "pay_test_123",
        razorpay_signature: "signature",
    };
    let calls = 0;
    const outcome = await verifyRazorpayCallbackOnServer({
        orderId: 47,
        paymentDetails: details,
        verify: async (orderId, payload) => {
            calls += 1;
            assert.equal(orderId, 47);
            assert.equal(payload, details);
            return { success: true, disposition: "committed", order };
        },
        fetchOrder: async () => { throw new Error("Must not fetch after verified response"); },
    });

    assert.equal(calls, 1);
    assert.equal(outcome.verified, true);
    assert.equal(outcome.result.disposition, "committed");
    assert.equal(outcome.order, order);
});

test("failed or timed-out verification refreshes actual order status and never returns success", async () => {
    const currentOrder = { id: 47, status: "pending_payment", payment_status: "pending" };
    const outcome = await verifyRazorpayCallbackOnServer({
        orderId: 47,
        paymentDetails: {},
        verify: async () => { throw new Error("Gateway timed out"); },
        fetchOrder: async () => currentOrder,
    });

    assert.equal(outcome.verified, false);
    assert.equal(outcome.result, null);
    assert.equal(outcome.error.message, "Gateway timed out");
    assert.equal(outcome.order, currentOrder);
});

test("uncertain verification with unavailable order status stays indeterminate", async () => {
    const outcome = await verifyRazorpayCallbackOnServer({
        orderId: 47,
        paymentDetails: {},
        verify: async () => ({ success: false, message: "Verification pending" }),
        fetchOrder: async () => { throw new Error("Network unavailable"); },
    });

    assert.equal(outcome.verified, false);
    assert.equal(outcome.order, null);
    assert.match(outcome.error.message, /Verification pending/);
    assert.equal(await refreshOrderAfterPaymentUncertainty(async () => ({ status: "pending_payment" })).then((result) => result.status), "pending_payment");
});
