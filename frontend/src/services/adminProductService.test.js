import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";

globalThis.sessionStorage = {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {},
};

const { default: api } = await import("./api.js");
const { createAdminProduct, getAdminProducts } = await import("./adminProductService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("creates a product with repeated image fields and matching metadata in one multipart request", async () => {
    let receivedConfig;
    api.defaults.adapter = async (config) => {
        receivedConfig = config;
        return {
            status: 201,
            statusText: "Created",
            headers: {},
            config,
            data: { success: true, product: { id: 41, images: [{ id: 1 }] } },
        };
    };
    const images = [
        {
            file: new File(["image-one"], "front.jpg", { type: "image/jpeg" }),
            altText: " Front view ",
            sortOrder: "0",
            isPrimary: true,
        },
        {
            file: new File(["image-two"], "side.webp", { type: "image/webp" }),
            altText: "Side view",
            sortOrder: "1",
            isPrimary: false,
        },
    ];

    const response = await createAdminProduct({ name: "Oak chair", category: 3 }, images);

    assert.equal(response.product.id, 41);
    assert.equal(receivedConfig.url, "admin/products/");
    assert.equal(receivedConfig.data.get("name"), "Oak chair");
    assert.equal(receivedConfig.data.getAll("images").length, 2);
    assert.deepEqual(JSON.parse(receivedConfig.data.get("metadata")), [
        { alt_text: "Front view", sort_order: 0, is_primary: true },
        { alt_text: "Side view", sort_order: 1, is_primary: false },
    ]);
});

test("admin product listing preserves the server-calculated total stock aggregate", async () => {
    api.defaults.adapter = async (config) => ({
        status: 200,
        statusText: "OK",
        headers: {},
        config,
        data: {
            success: true,
            products: [],
            count: 0,
            page: 1,
            page_size: 10,
            total_pages: 1,
            total_stock: 47,
        },
    });

    const response = await getAdminProducts({ page: 3, pageSize: 5 });

    assert.equal(response.total_stock, 47);
});
