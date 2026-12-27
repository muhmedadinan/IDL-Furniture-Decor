import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";
import axios from "axios";

globalThis.sessionStorage = {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {},
};

const { default: api } = await import("./api.js");
const { addCartItem } = await import("./cartService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("adds the selected product using the backend product_id and quantity fields", async () => {
    let receivedConfig;
    const cartResponse = {
        success: true,
        message: "Product added to cart successfully.",
        cart: { id: 7, items: [], total: "0.00" },
    };
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: cartResponse,
        };
    };

    const response = await addCartItem(42, 1);

    assert.equal(receivedConfig.url, "cart/items/");
    assert.deepEqual(JSON.parse(receivedConfig.data), { product_id: 42, quantity: 1 });
    assert.equal(response, cartResponse);
});

test("preserves backend validation details when an add request is rejected", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: {
                success: false,
                message: "Unable to add product to cart.",
                errors: { quantity: ["Requested quantity exceeds available stock."] },
            },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(addCartItem(42, 1), (error) => {
        assert.equal(error.response.data.errors.quantity[0], "Requested quantity exceeds available stock.");
        return true;
    });
});
