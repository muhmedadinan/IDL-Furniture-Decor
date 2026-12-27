import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";
import axios from "axios";

globalThis.sessionStorage = {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {},
};

const { default: api } = await import("./api.js");
const { addWishlistItem, getWishlist, removeWishlistItem } = await import("./wishlistService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("fetches the current wishlist from the customer endpoint", async () => {
    let receivedConfig;
    const wishlistResponse = { success: true, wishlist: { id: 5, items: [] } };
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: wishlistResponse,
        };
    };

    const response = await getWishlist();

    assert.equal(receivedConfig.url, "wishlist/");
    assert.equal(response, wishlistResponse);
    assert.deepEqual(response.wishlist.items, []);
});

test("adds a product using only the product_id request field", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, item: { id: 11, product_id: 42 } },
        };
    };

    await addWishlistItem(42);

    assert.equal(receivedConfig.url, "wishlist/items/");
    assert.deepEqual(JSON.parse(receivedConfig.data), { product_id: 42 });
});

test("removes a wishlist entry using its item ID", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: true, message: "Wishlist item removed successfully." },
        };
    };

    const response = await removeWishlistItem(19);

    assert.equal(receivedConfig.method, "delete");
    assert.equal(receivedConfig.url, "wishlist/items/19/");
    assert.equal(response.success, true);
});

test("preserves backend validation errors", async () => {
    api.defaults.adapter = async (config) => {
        const response = {
            status: 400,
            statusText: "Bad Request",
            headers: {},
            config,
            data: {
                success: false,
                message: "Unable to add product to wishlist.",
                errors: { product_id: ["The selected product is unavailable."] },
            },
        };
        throw new axios.AxiosError("Bad Request", "ERR_BAD_REQUEST", config, null, response);
    };

    await assert.rejects(addWishlistItem(42), (error) => {
        assert.equal(error.response.data.errors.product_id[0], "The selected product is unavailable.");
        return true;
    });
});
