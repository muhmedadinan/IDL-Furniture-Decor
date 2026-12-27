import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";

globalThis.sessionStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };

const { default: api } = await import("./api.js");
const { getCustomerCategories } = await import("./customerCategoryService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("loads customer categories from the public category endpoint", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: true, categories: [{ id: 1, name: "Living Room", slug: "living-room" }] },
        };
    };

    const response = await getCustomerCategories();

    assert.equal(receivedConfig.url, "products/categories/");
    assert.deepEqual(response.categories, [{ id: 1, name: "Living Room", slug: "living-room" }]);
});
