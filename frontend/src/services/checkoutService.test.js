import assert from "node:assert/strict";
import { after, afterEach, before, test } from "node:test";
import axios from "axios";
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
        vite.ssrLoadModule("/src/services/checkoutService.js"),
    ]);
    api.defaults.baseURL = "http://api.test/api";
});

after(async () => { await vite?.close(); });
afterEach(() => { api.defaults.adapter = undefined; });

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

test("order creation sends only saved address ID and payment method", async () => {
    let request;
    api.defaults.adapter = async (config) => {
        request = config;
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, order: { id: 42, payment_method: "razorpay" } },
        };
    };

    const response = await service.createCheckoutOrder({ deliveryAddressId: "7", paymentMethod: "razorpay" });

    assert.equal(request.url, "orders/");
    assert.deepEqual(JSON.parse(request.data), {
        delivery_address_id: 7,
        payment_method: "razorpay",
    });
    assert.deepEqual(Object.keys(JSON.parse(request.data)).sort(), ["delivery_address_id", "payment_method"]);
    assert.equal(response.order.id, 42);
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

