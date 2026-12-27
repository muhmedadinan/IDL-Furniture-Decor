import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";

const storage = () => ({ getItem: () => null, setItem: () => {}, removeItem: () => {} });
globalThis.sessionStorage = storage();

const { default: api } = await import("./api.js");
const { getCustomerProduct, getCustomerProducts } = await import("./customerProductService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("sends supported customer product filters with backend parameter names", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true, products: [] } };
    };

    const response = await getCustomerProducts({
        page: 3,
        pageSize: 20,
        search: "  lounge chair  ",
        category: "12",
        minPrice: "1000",
        maxPrice: "5000",
        sort: "price_asc",
    });

    assert.equal(response.success, true);
    assert.equal(receivedConfig.url, "products/");
    assert.deepEqual(receivedConfig.params, {
        page: 3,
        page_size: 20,
        search: "lounge chair",
        category: "12",
        min_price: "1000",
        max_price: "5000",
        sort: "price_asc",
    });
});

test("omits blank filters and trims search", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true, products: [] } };
    };

    await getCustomerProducts({ search: "  ", category: "", minPrice: "", maxPrice: "", sort: "" });

    assert.deepEqual(receivedConfig.params, { page: 1, page_size: 20 });
});

test("clearing category omits only category while retaining other active filters", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true, products: [] } };
    };

    await getCustomerProducts({
        search: "desk",
        category: "",
        minPrice: "500",
        maxPrice: "4000",
        sort: "price_desc",
        page: 1,
    });

    assert.deepEqual(receivedConfig.params, {
        page: 1,
        page_size: 20,
        search: "desk",
        min_price: "500",
        max_price: "4000",
        sort: "price_desc",
    });
});

test("fetches product details from the public endpoint using the encoded slug", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: { success: true, product: { slug: "oak-chair" }, related_products: [] },
        };
    };

    const response = await getCustomerProduct("oak chair");

    assert.equal(receivedConfig.url, "products/oak%20chair/");
    assert.equal(response.product.slug, "oak-chair");
    assert.deepEqual(response.related_products, []);
});
