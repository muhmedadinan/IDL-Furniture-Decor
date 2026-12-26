import assert from "node:assert/strict";
import { after, afterEach, before, beforeEach, test } from "node:test";
import axios from "axios";
import { createServer } from "vite";

let activeUserId = null;
globalThis.sessionStorage = {
    getItem: (key) => key === "user" && activeUserId !== null
        ? JSON.stringify({ id: activeUserId })
        : null,
};
const checkoutStorage = new Map();
globalThis.localStorage = {
    getItem: (key) => checkoutStorage.get(key) ?? null,
    setItem: (key, value) => checkoutStorage.set(key, String(value)),
    removeItem: (key) => checkoutStorage.delete(key),
};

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
        vite.ssrLoadModule("/src/services/checkoutService.js"),
    ]);
    api.defaults.baseURL = "http://api.test/api";
});

after(async () => { await vite?.close(); });
beforeEach(() => {
    activeUserId = null;
    checkoutStorage.clear();
});
afterEach(() => { api.defaults.adapter = undefined; checkoutStorage.clear(); });

test("checkout reuses saved addresses and reads the current shipping amount", async () => {
    const requested = [];
    api.defaults.adapter = async (config) => {
        requested.push(config.url);
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: config.url === "accounts/addresses/"
                ? { success: true, addresses: [{ id: 7, is_default: true }] }
                : { success: true, shipping_charge: "63.25" },
        };
    };

    assert.deepEqual(await service.getCheckoutAddresses(), [{ id: 7, is_default: true }]);
    assert.equal(await service.getCheckoutShipping(), "63.25");
    assert.deepEqual(requested, ["accounts/addresses/", "commerce/shipping/"]);
});

test("persisted checkout recovery restores the original request and user-scoped attempt", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: 73, status: "active" } },
        };
    };

    activeUserId = 31;
    await service.createCheckoutIntent({
        deliveryAddressId: "7",
        paymentMethod: "razorpay",
        walletAmountInclusive: "125.50",
        couponCode: "SAVE300",
    });
    const original = service.getPersistedCheckoutAttempt();
    assert.deepEqual(original.request, {
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "125.50",
        couponCode: "SAVE300",
    });
    assert.equal(original.intentId, 73);
    const originalFingerprint = original.fingerprint;

    activeUserId = 32;
    assert.equal(service.getPersistedCheckoutAttempt(), null);
    activeUserId = 31;
    const recovered = service.getPersistedCheckoutAttempt();
    assert.equal(recovered.idempotencyKey, original.idempotencyKey);
    assert.equal(recovered.fingerprint, originalFingerprint);
    assert.equal(service.isCheckoutAttemptScopeCurrent(recovered), true);

    await service.resumeCheckoutIntent(recovered.request);
    assert.equal(JSON.parse(requests[1].data).idempotency_key, original.idempotencyKey);
    assert.equal(JSON.parse(requests[1].data).wallet_amount_inclusive, "125.50");
    assert.equal(service.getPersistedCheckoutAttempt().fingerprint, originalFingerprint);
});

test("attempt clearing remains conditional on the saved idempotency key", async () => {
    api.defaults.adapter = async (config) => ({
        status: 201,
        statusText: "Created",
        headers: {},
        config,
        data: { success: true, intent: { id: 74, status: "active" } },
    });
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    const original = service.getPersistedCheckoutAttempt();
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const newer = {
        idempotencyKey: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        fingerprint: JSON.stringify({
            delivery_address_id: 8,
            payment_method: "razorpay",
            coupon_code: "",
            wallet_amount_inclusive: "0.00",
        }),
        intentId: null,
    };
    checkoutStorage.set(storageKey, JSON.stringify(newer));

    assert.equal(service.clearPersistedCheckoutAttempt(original.idempotencyKey), false);
    assert.equal(service.getPersistedCheckoutAttempt().idempotencyKey, newer.idempotencyKey);
});

test("a recovered Intent ID is attached only to the matching saved attempt", async () => {
    api.defaults.adapter = async (config) => ({
        status: 201,
        statusText: "Created",
        headers: {},
        config,
        data: { success: true, intent: { id: 75, status: "active" } },
    });
    await service.createCheckoutIntent({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "45.00",
    });
    const saved = service.getPersistedCheckoutAttempt();
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    checkoutStorage.set(storageKey, JSON.stringify({
        idempotencyKey: saved.idempotencyKey,
        fingerprint: saved.fingerprint,
        intentId: null,
    }));

    assert.equal(service.persistRecoveredCheckoutIntentId(saved.idempotencyKey, 75), true);
    assert.equal(service.getPersistedCheckoutAttempt().intentId, 75);
    assert.equal(service.getPersistedCheckoutAttempt().idempotencyKey, saved.idempotencyKey);
    assert.equal(service.getPersistedCheckoutAttempt().fingerprint, saved.fingerprint);
    assert.equal(service.persistRecoveredCheckoutIntentId("ffffffff-ffff-4fff-8fff-ffffffffffff", 76), false);
    assert.equal(service.persistRecoveredCheckoutIntentId(saved.idempotencyKey, "not-an-id"), false);
});

test("explicit cancellation can clear a recovered Intent whose ID was initially missing", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        return {
            status: requests.length === 1 ? 201 : 200,
            statusText: requests.length === 1 ? "Created" : "OK",
            headers: {},
            config,
            data: requests.length === 1
                ? { success: true, intent: { id: 77, status: "active" } }
                : { success: true, intent: { id: 77, status: "expired" } },
        };
    };
    await service.createCheckoutIntent({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "25.00",
    });
    const saved = service.getPersistedCheckoutAttempt();
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    checkoutStorage.set(storageKey, JSON.stringify({
        idempotencyKey: saved.idempotencyKey,
        fingerprint: saved.fingerprint,
        intentId: null,
    }));

    assert.equal(service.persistRecoveredCheckoutIntentId(saved.idempotencyKey, 77), true);
    const response = await service.cancelCheckoutIntent(77);

    assert.equal(response.intent.status, "expired");
    assert.equal(requests[1].url, "orders/checkout-intents/77/cancel/");
    assert.equal(checkoutStorage.has(storageKey), false);
});

test("structured active-Intent conflict preserves the original key and fingerprint", async () => {
    let requestPayload;
    api.defaults.adapter = async (config) => {
        requestPayload = JSON.parse(config.data);
        if (config.url === "orders/") {
            const response = {
                status: 409,
                statusText: "Conflict",
                headers: {},
                config,
                data: {
                    success: false,
                    message: "The active checkout no longer matches your address or cart. Explicitly cancel it before starting a new attempt.",
                    errors: { idempotency_key: ["The active checkout address or cart has changed. Explicitly cancel this checkout intent before starting a new attempt."] },
                    conflicting_intent: { id: 84, status: "active" },
                },
            };
            throw new axios.AxiosError("Conflict", "ERR_BAD_REQUEST", config, null, response);
        }
    };
    const originalRequest = {
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "35.00",
        couponCode: "SAVE300",
    };
    try {
        await service.createCheckoutIntent(originalRequest);
    } catch (error) {
        assert.equal(error.response.status, 409);
        assert.equal(error.response.data.conflicting_intent.id, 84);
    }
    const saved = service.getPersistedCheckoutAttempt();
    assert.equal(saved.intentId, null);
    const key = saved.idempotencyKey;
    const fingerprint = saved.fingerprint;

    await assert.rejects(service.resumeCheckoutIntent(saved.request), (error) => {
        assert.equal(error.response.status, 409);
        assert.equal(error.response.data.conflicting_intent.id, 84);
        return true;
    });
    assert.equal(requestPayload.idempotency_key, key);
    assert.equal(service.getPersistedCheckoutAttempt().idempotencyKey, key);
    assert.equal(service.getPersistedCheckoutAttempt().fingerprint, fingerprint);
});

test("Razorpay checkout creates an Intent with a persisted UUID idempotency key and reuses it", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: {
                success: true,
                intent: { id: 42, status: "active", payment_method: "razorpay" },
            },
        };
    };

    const request = { deliveryAddressId: "7", paymentMethod: "razorpay" };
    const first = await service.createCheckoutOrder(request);
    const second = await service.resumeCheckoutIntent(request);

    assert.equal(requests.length, 2);
    assert.equal(requests[0].url, "orders/");
    const firstPayload = JSON.parse(requests[0].data);
    const secondPayload = JSON.parse(requests[1].data);
    assert.deepEqual({
        delivery_address_id: firstPayload.delivery_address_id,
        payment_method: firstPayload.payment_method,
        wallet_amount_inclusive: firstPayload.wallet_amount_inclusive,
    }, {
        delivery_address_id: 7,
        payment_method: "razorpay",
        wallet_amount_inclusive: undefined,
    });
    assert.match(firstPayload.idempotency_key, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
    assert.equal(secondPayload.idempotency_key, firstPayload.idempotency_key);
    assert.deepEqual(first, second);
    assert.match([...checkoutStorage.keys()][0], /^idl\.checkout\.intent-attempt\.v1:/);
});

test("Razorpay checkout sends the optional Wallet contribution using the backend field", async () => {
    let requestPayload;
    api.defaults.adapter = async (config) => {
        requestPayload = JSON.parse(config.data);
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: 42, status: "active" } },
        };
    };

    await service.createCheckoutIntent({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "125.50",
    });

    assert.equal(requestPayload.delivery_address_id, 7);
    assert.equal(requestPayload.payment_method, "razorpay");
    assert.equal(requestPayload.wallet_amount_inclusive, "125.50");
    assert.match(requestPayload.idempotency_key, /^[0-9a-f-]{36}$/i);
});

test("a persisted Intent key is not reused for a materially different checkout request", async () => {
    let requestCount = 0;
    api.defaults.adapter = async (config) => {
        requestCount += 1;
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: 42, status: "active" } },
        };
    };

    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    await assert.rejects(
        service.createCheckoutIntent({ deliveryAddressId: 8, paymentMethod: "razorpay" }),
        /different checkout request|different checkout attempt/i,
    );
    assert.equal(requestCount, 1);
});

test("changing Wallet contribution cannot reuse the active Intent idempotency key", async () => {
    let requestCount = 0;
    api.defaults.adapter = async (config) => {
        requestCount += 1;
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: 42, status: "active" } },
        };
    };

    await service.createCheckoutIntent({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "25.00",
    });
    await assert.rejects(
        service.createCheckoutIntent({
            deliveryAddressId: 7,
            paymentMethod: "razorpay",
            walletAmountInclusive: "50.00",
        }),
        /different checkout request|different checkout attempt/i,
    );
    assert.equal(requestCount, 1);
});

test("different signed-in users receive separate persisted checkout attempts", async () => {
    const keys = [];
    api.defaults.adapter = async (config) => {
        keys.push(JSON.parse(config.data).idempotency_key);
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: keys.length, status: "active" } },
        };
    };

    activeUserId = 101;
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    activeUserId = 202;
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });

    assert.notEqual(keys[0], keys[1]);
    assert.equal(checkoutStorage.size, 2);
    assert.ok(checkoutStorage.has("idl.checkout.intent-attempt.v1:101"));
    assert.ok(checkoutStorage.has("idl.checkout.intent-attempt.v1:202"));
});

test("Wallet-only completion does not clear a newer attempt stored while its request is in flight", async () => {
    let resolveRequest;
    let signalRequestStarted;
    const started = new Promise((resolve) => { signalRequestStarted = resolve; });
    api.defaults.adapter = (config) => {
        signalRequestStarted();
        return new Promise((resolve) => { resolveRequest = resolve; });
    };

    const pending = service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "wallet",
        walletAmountInclusive: "150.00",
    });
    await started;
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const newerAttempt = {
        idempotencyKey: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        fingerprint: "newer-wallet-checkout",
        intentId: null,
    };
    checkoutStorage.set(storageKey, JSON.stringify(newerAttempt));
    resolveRequest({
        status: 201,
        statusText: "Created",
        headers: {},
        data: { success: true, order: { id: 88 } },
    });

    await pending;
    assert.equal(checkoutStorage.get(storageKey), JSON.stringify(newerAttempt));
});

test("COD with Wallet does not clear a newer attempt stored while its request is in flight", async () => {
    let resolveRequest;
    let signalRequestStarted;
    const started = new Promise((resolve) => { signalRequestStarted = resolve; });
    api.defaults.adapter = (config) => {
        signalRequestStarted();
        return new Promise((resolve) => { resolveRequest = resolve; });
    };

    const pending = service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "cod",
        walletAmountInclusive: "10.00",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    });
    await started;
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const newerAttempt = {
        idempotencyKey: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        fingerprint: "newer-cod-checkout",
        intentId: null,
    };
    checkoutStorage.set(storageKey, JSON.stringify(newerAttempt));
    resolveRequest({
        status: 201,
        statusText: "Created",
        headers: {},
        data: { success: true, order: { id: 89 } },
    });

    await pending;
    assert.equal(checkoutStorage.get(storageKey), JSON.stringify(newerAttempt));
});

test("an in-flight Intent response cannot overwrite a newer stored attempt", async () => {
    let resolveRequest;
    let signalRequestStarted;
    const started = new Promise((resolve) => { signalRequestStarted = resolve; });
    api.defaults.adapter = (config) => {
        signalRequestStarted();
        return new Promise((resolve) => { resolveRequest = resolve; });
    };

    const pending = service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    await started;
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const newerAttempt = {
        idempotencyKey: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        fingerprint: "newer-razorpay-checkout",
        intentId: 909,
    };
    checkoutStorage.set(storageKey, JSON.stringify(newerAttempt));
    resolveRequest({
        status: 201,
        statusText: "Created",
        headers: {},
        data: { success: true, intent: { id: 42, status: "active" } },
    });

    await pending;
    assert.equal(checkoutStorage.get(storageKey), JSON.stringify(newerAttempt));
});

test("Intent Razorpay order and verification use the backend routes and payload", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        const isVerify = config.url.endsWith("/verify/");
        const isCreate = config.url === "orders/";
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: isVerify
                ? { success: true, disposition: "inventory_committed", order: { id: 55 } }
                : isCreate
                    ? { success: true, intent: { id: 42, status: "active" } }
                    : { success: true, checkout: { razorpay_order_id: "rp_order_1" } },
        };
    };
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });

    const orderResult = await service.createRazorpayOrderForIntent(42);
    const verification = await service.verifyRazorpayIntentPayment(42, {
        razorpay_order_id: "rp_order_1",
        razorpay_payment_id: "rp_payment_1",
        razorpay_signature: "signature",
    });

    assert.equal(requests[1].url, "orders/checkout-intents/42/razorpay/order/");
    assert.deepEqual(JSON.parse(requests[1].data), {});
    assert.equal(requests[2].url, "orders/checkout-intents/42/razorpay/verify/");
    assert.deepEqual(JSON.parse(requests[2].data), {
        razorpay_order_id: "rp_order_1",
        razorpay_payment_id: "rp_payment_1",
        razorpay_signature: "signature",
    });
    assert.equal(orderResult.checkout.razorpay_order_id, "rp_order_1");
    assert.equal(verification.order.id, 55);
    assert.equal(checkoutStorage.size, 0);
});

test("confirmed Wallet-compensation replay clears the saved attempt", async () => {
    let requestCount = 0;
    api.defaults.adapter = async (config) => {
        requestCount += 1;
        return {
            status: requestCount === 1 ? 201 : 200,
            statusText: requestCount === 1 ? "Created" : "OK",
            headers: {},
            config,
            data: requestCount === 1
                ? { success: true, intent: { id: 42, status: "active" } }
                : {
                    success: true,
                    disposition: "wallet_credited",
                    credited_amount_inclusive: "250.00",
                    message: "Your verified captured payment was credited to your Wallet. No Order was created.",
                    intent: { id: 42, status: "wallet_credited" },
                },
        };
    };
    const request = { deliveryAddressId: 7, paymentMethod: "razorpay" };

    const active = await service.createCheckoutIntent(request);
    assert.equal(active.intent.id, 42);
    assert.equal(checkoutStorage.size, 1);
    const replay = await service.resumeCheckoutIntent(request);

    assert.equal(replay.disposition, "wallet_credited");
    assert.equal(replay.intent.id, 42);
    assert.equal(replay.order, undefined);
    assert.equal(requestCount, 2);
    assert.equal(checkoutStorage.size, 0);
});

test("active-cart replay conflict does not clear the saved attempt", async () => {
    api.defaults.adapter = async (config) => ({
        status: 201,
        statusText: "Created",
        headers: {},
        config,
        data: { success: true, intent: { id: 42, status: "active" } },
    });
    const request = { deliveryAddressId: 7, paymentMethod: "razorpay" };
    await service.createCheckoutIntent(request);
    const storedAttempt = checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous");

    api.defaults.adapter = async (config) => {
        const response = {
            status: 409,
            statusText: "Conflict",
            headers: {},
            config,
            data: {
                success: false,
                message: "The active checkout no longer matches your address or cart.",
                errors: {
                    idempotency_key: [
                        "The active checkout address or cart has changed. Explicitly cancel this checkout intent before starting a new attempt.",
                    ],
                },
            },
        };
        throw new axios.AxiosError("Conflict", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(service.createCheckoutIntent(request), (error) => {
        assert.equal(error.response.status, 409);
        return true;
    });
    assert.equal(checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous"), storedAttempt);
});

test("Intent cancellation is explicit and clears only after backend success", async () => {
    const requests = [];
    let cancellationRequests = 0;
    api.defaults.adapter = async (config) => {
        requests.push(config);
        if (config.url.endsWith("/cancel/")) cancellationRequests += 1;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: cancellationRequests > 1, intent: { id: 42, status: "expired" } },
        };
    };
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });

    const failed = await service.cancelCheckoutIntent(42);
    assert.equal(failed.success, false);
    assert.equal(checkoutStorage.size, 1);
    const cancelled = await service.cancelCheckoutIntent(42);
    assert.equal(cancelled.success, true);
    assert.equal(requests[1].url, "orders/checkout-intents/42/cancel/");
    assert.equal(requests[1].data, undefined);
    assert.equal(checkoutStorage.size, 0);
});

test("a cancellation timeout keeps the saved attempt and can be retried", async () => {
    let cancellationRequests = 0;
    api.defaults.adapter = async (config) => {
        if (!config.url.endsWith("/cancel/")) {
            return {
                status: 201,
                statusText: "Created",
                headers: {},
                config,
                data: { success: true, intent: { id: 42, status: "active" } },
            };
        }
        cancellationRequests += 1;
        if (cancellationRequests === 1) throw new axios.AxiosError("timeout", "ECONNABORTED", config);
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: true, intent: { id: 42, status: "expired" } },
        };
    };
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const savedAttempt = checkoutStorage.get(storageKey);

    await assert.rejects(service.cancelCheckoutIntent(42), /timeout/i);
    assert.equal(checkoutStorage.get(storageKey), savedAttempt);
    const retry = await service.cancelCheckoutIntent(42);

    assert.equal(retry.intent.status, "expired");
    assert.equal(cancellationRequests, 2);
    assert.equal(checkoutStorage.has(storageKey), false);
});

test("an HTTP cancellation error retains the saved attempt", async () => {
    api.defaults.adapter = async (config) => {
        if (!config.url.endsWith("/cancel/")) {
            return {
                status: 201,
                statusText: "Created",
                headers: {},
                config,
                data: { success: true, intent: { id: 42, status: "active" } },
            };
        }
        const response = {
            status: 409,
            statusText: "Conflict",
            headers: {},
            config,
            data: { success: false, message: "Checkout intent could not be expired." },
        };
        throw new axios.AxiosError("Conflict", "ERR_BAD_REQUEST", config, null, response);
    };
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    const savedAttempt = checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous");

    await assert.rejects(service.cancelCheckoutIntent(42), (error) => {
        assert.equal(error.response.status, 409);
        return true;
    });
    assert.equal(checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous"), savedAttempt);
});

test("a success response for another or non-expired Intent does not clear the saved attempt", async () => {
    api.defaults.adapter = async (config) => ({
        status: config.url.endsWith("/cancel/") ? 200 : 201,
        statusText: "OK",
        headers: {},
        config,
        data: config.url.endsWith("/cancel/")
            ? { success: true, intent: { id: 99, status: "active" } }
            : { success: true, intent: { id: 42, status: "active" } },
    });
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    const savedAttempt = checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous");

    const response = await service.cancelCheckoutIntent(42);

    assert.equal(response.success, true);
    assert.equal(checkoutStorage.get("idl.checkout.intent-attempt.v1:anonymous"), savedAttempt);
});

test("a late cancellation response cannot clear a newer stored attempt", async () => {
    let resolveCancellation;
    let cancellationStarted;
    const started = new Promise((resolve) => { cancellationStarted = resolve; });
    api.defaults.adapter = (config) => {
        if (!config.url.endsWith("/cancel/")) {
            return Promise.resolve({
                status: 201,
                statusText: "Created",
                headers: {},
                config,
                data: { success: true, intent: { id: 42, status: "active" } },
            });
        }
        cancellationStarted();
        return new Promise((resolve) => { resolveCancellation = resolve; });
    };
    await service.createCheckoutIntent({ deliveryAddressId: 7, paymentMethod: "razorpay" });
    const pendingCancellation = service.cancelCheckoutIntent(42);
    await started;
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const newerAttempt = {
        idempotencyKey: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        fingerprint: "newer-checkout",
        intentId: 43,
    };
    checkoutStorage.set(storageKey, JSON.stringify(newerAttempt));
    resolveCancellation({
        status: 200,
        statusText: "OK",
        headers: {},
        data: { success: true, intent: { id: 42, status: "expired" } },
    });

    await pendingCancellation;
    assert.equal(checkoutStorage.get(storageKey), JSON.stringify(newerAttempt));
});

test("Wallet-only completed checkout clears its persisted attempt", async () => {
    let requestPayload;
    api.defaults.adapter = async (config) => {
        requestPayload = JSON.parse(config.data);
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, message: "Wallet checkout completed successfully.", order: { id: 73 } },
        };
    };

    const result = await service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "wallet",
        walletAmountInclusive: "25.00",
    });
    assert.match(requestPayload.idempotency_key, /^[0-9a-f-]{36}$/i);
    assert.equal(requestPayload.wallet_amount_inclusive, "25.00");
    assert.equal(result.order.id, 73);
    assert.equal(checkoutStorage.size, 0);
});

test("confirmed Wallet stock-unavailable response clears only its terminal saved attempt", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 409,
            statusText: "Conflict",
            headers: {},
            config,
            data: {
                success: false,
                message: "Stock was unavailable before payment completed. No Order was created.",
            },
        };
        throw new axios.AxiosError("Conflict", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "wallet",
        walletAmountInclusive: "125.00",
    }), (error) => {
        assert.equal(error.response.status, 409);
        assert.match(error.response.data.message, /No Order was created/);
        return true;
    });
    assert.equal(checkoutStorage.size, 0);
});

test("the structured insufficient-Wallet rejection permits a corrected new checkout request", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(JSON.parse(config.data));
        if (requests.length === 1) {
            const response = {
                status: 400,
                statusText: "Bad Request",
                headers: {},
                config,
                data: {
                    success: false,
                    code: "insufficient_wallet_balance",
                    message: "Your available Wallet balance is insufficient for this checkout.",
                    errors: { wallet_amount_inclusive: ["Available Wallet balance is insufficient for this checkout."] },
                },
            };
            throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
        }
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, intent: { id: 83, status: "active" } },
        };
    };

    await assert.rejects(service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "wallet",
        walletAmountInclusive: "150.00",
    }), (error) => {
        assert.equal(error.response.data.code, "insufficient_wallet_balance");
        return true;
    });
    assert.equal(checkoutStorage.size, 0);

    const corrected = await service.createCheckoutOrder({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "50.00",
    });
    assert.equal(corrected.intent.id, 83);
    assert.notEqual(requests[0].idempotency_key, requests[1].idempotency_key);
    assert.equal(requests[0].wallet_amount_inclusive, "150.00");
    assert.equal(requests[1].wallet_amount_inclusive, "50.00");
});

test("insufficient-Wallet response cannot clear a saved active Intent attempt", async () => {
    let requestCount = 0;
    api.defaults.adapter = async (config) => {
        requestCount += 1;
        if (requestCount === 1) {
            return {
                status: 201,
                statusText: "Created",
                headers: {},
                config,
                data: { success: true, intent: { id: 84, status: "active" } },
            };
        }
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: { success: false, code: "insufficient_wallet_balance" },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    const request = {
        deliveryAddressId: 7,
        paymentMethod: "wallet",
        walletAmountInclusive: "150.00",
    };
    await service.createCheckoutIntent(request);
    const activeAttempt = service.getPersistedCheckoutAttempt();
    await assert.rejects(service.resumeCheckoutIntent(request));
    const stillSaved = service.getPersistedCheckoutAttempt();
    assert.equal(stillSaved.idempotencyKey, activeAttempt.idempotencyKey);
    assert.equal(stillSaved.intentId, 84);
});

test("network and ambiguous server failures retain the checkout attempt", async () => {
    let requestCount = 0;
    api.defaults.adapter = async (config) => {
        requestCount += 1;
        if (requestCount === 1) throw new axios.AxiosError("Network Error", "ERR_NETWORK", config);
        const response = {
            status: 500,
            statusText: "Internal Server Error",
            headers: {},
            config,
            data: { success: false, message: "Checkout could not be confirmed." },
        };
        throw new axios.AxiosError("Internal Server Error", "ERR_BAD_RESPONSE", config, null, response);
    };

    await assert.rejects(service.createCheckoutIntent({
        deliveryAddressId: 7,
        paymentMethod: "razorpay",
        walletAmountInclusive: "25.00",
    }), /Network Error/);
    const savedAttempt = service.getPersistedCheckoutAttempt();
    assert.ok(savedAttempt?.idempotencyKey);
    await assert.rejects(service.resumeCheckoutIntent(savedAttempt.request), /Internal Server Error/);
    assert.equal(service.getPersistedCheckoutAttempt().idempotencyKey, savedAttempt.idempotencyKey);
});

test("COD order creation uses the same endpoint and preserves the backend result", async () => {
    let receivedPayload;
    const order = { id: 19, payment_method: "cod", status: "confirmed" };
    api.defaults.adapter = async (config) => {
        receivedPayload = JSON.parse(config.data);
        return { status: 201, statusText: "Created", headers: {}, config, data: { success: true, order } };
    };

    const result = await service.createCheckoutOrder({ deliveryAddressId: 4, paymentMethod: "cod" });
    assert.deepEqual(receivedPayload, { delivery_address_id: 4, payment_method: "cod" });
    assert.equal(result.order, order);
});

test("COD with Wallet sends the established contribution field and idempotency key", async () => {
    let receivedPayload;
    const order = { id: 20, payment_method: "cod", status: "confirmed" };
    api.defaults.adapter = async (config) => {
        receivedPayload = JSON.parse(config.data);
        return { status: 201, statusText: "Created", headers: {}, config, data: { success: true, order } };
    };

    const result = await service.createCheckoutOrder({
        deliveryAddressId: 4,
        paymentMethod: "cod",
        walletAmountInclusive: "25.50",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    });

    assert.equal(receivedPayload.delivery_address_id, 4);
    assert.equal(receivedPayload.payment_method, "cod");
    assert.equal(receivedPayload.wallet_amount_inclusive, "25.50");
    assert.deepEqual(receivedPayload.cart_snapshot, [{ product_id: 5, quantity: 1 }]);
    assert.match(receivedPayload.idempotency_key, /^[0-9a-f-]{36}$/i);
    assert.equal(result.order, order);
    assert.equal(service.getPersistedCheckoutAttempt(), null);
});

test("COD with Wallet keeps its saved attempt unless the response confirms a valid Order ID", async () => {
    api.defaults.adapter = async (config) => ({
        status: 201,
        statusText: "Created",
        headers: {},
        config,
        data: { success: true, order: { payment_method: "cod" } },
    });

    await service.createCheckoutOrder({
        deliveryAddressId: 4,
        paymentMethod: "cod",
        walletAmountInclusive: "25.50",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    });

    assert.ok(service.getPersistedCheckoutAttempt()?.idempotencyKey);
});

test("exact structured COD Wallet insufficiency response clears its matching attempt for correction", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: {
                success: false,
                code: "insufficient_wallet_balance",
                message: "Available Wallet balance changed during checkout.",
                errors: { wallet_amount_inclusive: ["Available Wallet balance is insufficient."] },
            },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(service.createCheckoutOrder({
        deliveryAddressId: 4,
        paymentMethod: "cod",
        walletAmountInclusive: "25.50",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    }), /Bad Request/);
    assert.equal(service.getPersistedCheckoutAttempt(), null);
});

test("other COD validation responses keep the saved attempt", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: { success: false, message: "The remaining COD amount exceeds the limit." },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(service.createCheckoutOrder({
        deliveryAddressId: 4,
        paymentMethod: "cod",
        walletAmountInclusive: "25.50",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    }), /Bad Request/);
    assert.ok(service.getPersistedCheckoutAttempt()?.idempotencyKey);
});

test("ambiguous COD Wallet failure retains its saved attempt", async () => {
    const sentKeys = [];
    api.defaults.adapter = async (config) => {
        sentKeys.push(JSON.parse(config.data).idempotency_key);
        const response = {
            status: 500,
            statusText: "Internal Server Error",
            headers: {},
            config,
            data: { success: false, message: "Could not confirm checkout." },
        };
        throw new axios.AxiosError("Internal Server Error", "ERR_BAD_RESPONSE", config, null, response);
    };

    const request = {
        deliveryAddressId: 4,
        paymentMethod: "cod",
        walletAmountInclusive: "25.50",
        cartSnapshot: [{ productId: 5, quantity: 1 }],
    };
    await assert.rejects(service.createCheckoutOrder(request), /Internal Server Error/);
    const savedAttempt = service.getPersistedCheckoutAttempt();
    assert.ok(savedAttempt?.idempotencyKey);
    await assert.rejects(service.resumeCheckoutIntent(savedAttempt.request), /Internal Server Error/);
    assert.equal(sentKeys.length, 2);
    assert.equal(sentKeys[0], savedAttempt.idempotencyKey);
    assert.equal(sentKeys[1], savedAttempt.idempotencyKey);
    assert.deepEqual(savedAttempt.request.cartSnapshot, [
        { productId: 5, quantity: 1 },
    ]);
});

test("missing authoritative shipping configuration is not replaced with a local default", async () => {
    api.defaults.adapter = async (config) => ({
        status: 503,
        statusText: "Service Unavailable",
        headers: {},
        config,
        data: { success: false, message: "Shipping configuration is not initialized." },
    });

    await assert.rejects(service.getCheckoutShipping(), (error) => {
        assert.match(error.message, /Shipping configuration is not initialized/);
        return true;
    });
});

test("order API validation failures remain failures and are not converted to success", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: { success: false, message: "Unable to place the order.", errors: { cart: ["Insufficient stock."] } },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(
        service.createCheckoutOrder({ deliveryAddressId: 2, paymentMethod: "cod" }),
        (error) => {
            assert.equal(error.response.data.errors.cart[0], "Insufficient stock.");
            return true;
        },
    );
});

test("getCheckoutAttemptStatus validates UUID format and calls the read-only GET endpoint", async () => {
    const calls = [];
    api.defaults.adapter = async (config) => {
        calls.push({ method: config.method, url: config.url });
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: true, state: "not_found", message: "No record found." },
        };
    };

    for (const invalidKey of ["", "not-a-uuid", "../orders/1", null, undefined]) {
        await assert.rejects(
            service.getCheckoutAttemptStatus(invalidKey),
            /Stored checkout idempotency key is invalid/,
        );
    }
    assert.equal(calls.length, 0);

    const key = "11111111-2222-4333-8444-555555555555";
    const storageKey = "idl.checkout.intent-attempt.v1:anonymous";
    const saved = JSON.stringify({ idempotencyKey: key, fingerprint: "fp", intentId: null });
    checkoutStorage.set(storageKey, saved);

    const result = await service.getCheckoutAttemptStatus(` ${key} `);
    assert.deepEqual(calls, [{ method: "get", url: `orders/checkout-attempts/${key}/` }]);
    assert.equal(result.state, "not_found");
    assert.equal(checkoutStorage.get(storageKey), saved);
});

