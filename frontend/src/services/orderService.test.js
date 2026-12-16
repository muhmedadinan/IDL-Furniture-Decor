import assert from "node:assert/strict";
import { after, afterEach, before, test } from "node:test";
import { createServer } from "vite";

globalThis.sessionStorage = { getItem: () => null };

let vite;
let api;
let service;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [{ default: api }, service] = await Promise.all([
        vite.ssrLoadModule("/src/services/api.js"),
        vite.ssrLoadModule("/src/services/orderService.js"),
    ]);
    api.defaults.baseURL = "http://api.test/api";
});

after(async () => { await vite?.close(); });
afterEach(() => { api.defaults.adapter = undefined; });

test("uses the existing customer order list, details, and chronological history endpoints", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config.url);
        const data = config.url === "orders/"
            ? { success: true, orders: [{ id: 23 }] }
            : config.url === "orders/23/"
                ? { success: true, order: { id: 23 } }
                : { success: true, history: [{ new_status: "confirmed" }] };
        return { status: 200, statusText: "OK", headers: {}, config, data };
    };

    assert.deepEqual(await service.getMyOrders(), [{ id: 23 }]);
    assert.deepEqual(await service.getCustomerOrder(23), { id: 23 });
    assert.deepEqual(await service.getCustomerOrderHistory(23), [{ new_status: "confirmed" }]);
    assert.deepEqual(requests, ["orders/", "orders/23/", "orders/23/history/"]);
});

test("posts the approved cancellation fields and returns the backend result", async () => {
    let request;
    const result = { success: true, message: "Order cancelled successfully.", order: { id: 23, status: "cancelled" } };
    api.defaults.adapter = async (config) => {
        request = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: result };
    };
    const payload = {
        reason: "Other",
        explanation: "Changed my mind",
        idempotency_key: "4fd25d0c-89bd-4cf5-8913-258a504a3cf1",
    };

    assert.equal(await service.requestCustomerOrderCancellation(23, payload), result);
    assert.equal(request.url, "orders/23/cancel/");
    assert.deepEqual(JSON.parse(request.data), payload);
});

test("creates the provider order through the customer-owned existing endpoint without request fields", async () => {
    let request;
    const checkout = {
        key_id: "rzp_test_public",
        razorpay_order_id: "order_test_1",
        amount: 12500,
        currency: "INR",
        order_id: 23,
    };
    api.defaults.adapter = async (config) => {
        request = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true, checkout } };
    };

    assert.deepEqual(await service.createCustomerRazorpayOrder(23), checkout);
    assert.equal(request.url, "orders/23/razorpay/order/");
    assert.equal(request.data, undefined);
});

test("retry requests payment for the same pending order instead of creating another store order", async () => {
    const requestedUrls = [];
    api.defaults.adapter = async (config) => {
        requestedUrls.push(config.url);
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: {
                success: true,
                checkout: {
                    key_id: "rzp_test_public",
                    razorpay_order_id: "order_retry_1",
                    amount: 12500,
                    currency: "INR",
                    order_id: 23,
                },
            },
        };
    };

    await service.createCustomerRazorpayOrder(23);
    await service.createCustomerRazorpayOrder(23);
    assert.deepEqual(requestedUrls, ["orders/23/razorpay/order/", "orders/23/razorpay/order/"]);
});

test("posts only provider callback identifiers to server-side payment verification", async () => {
    let request;
    const result = { success: true, disposition: "committed", order: { id: 23, status: "confirmed" } };
    api.defaults.adapter = async (config) => {
        request = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: result };
    };
    const details = {
        razorpay_order_id: "order_test_1",
        razorpay_payment_id: "pay_test_1",
        razorpay_signature: "a".repeat(64),
        amount: 12500,
    };

    assert.deepEqual(await service.verifyCustomerRazorpayPayment(23, details), result);
    assert.equal(request.url, "orders/23/razorpay/verify/");
    assert.deepEqual(JSON.parse(request.data), {
        razorpay_order_id: details.razorpay_order_id,
        razorpay_payment_id: details.razorpay_payment_id,
        razorpay_signature: details.razorpay_signature,
    });
});

