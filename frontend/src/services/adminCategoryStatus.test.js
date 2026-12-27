import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let vite;
let api;
let setAdminCategoryActive;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [{ default: api }, { setAdminCategoryActive }] = await Promise.all([
        vite.ssrLoadModule("/src/services/api.js"),
        vite.ssrLoadModule("/src/services/adminCategoryService.js"),
    ]);
});

after(async () => {
    await vite?.close();
});

test("category activation PATCHes only is_active through the existing admin detail endpoint", async () => {
    const originalAdapter = api.defaults.adapter;
    const originalSessionStorage = globalThis.sessionStorage;
    globalThis.sessionStorage = { getItem: () => null, setItem() {}, removeItem() {} };
    let requestConfig;
    api.defaults.adapter = async (config) => {
        requestConfig = config;
        return {
            data: { success: true, category: { id: 12, is_active: true } },
            status: 200,
            statusText: "OK",
            headers: {},
            config,
        };
    };

    try {
        const response = await setAdminCategoryActive(12, true);
        assert.equal(response.category.is_active, true);
        assert.equal(requestConfig.method, "patch");
        assert.equal(requestConfig.url, "admin/categories/12/");
        assert.deepEqual(JSON.parse(requestConfig.data), { is_active: true });
    } finally {
        api.defaults.adapter = originalAdapter;
        if (originalSessionStorage === undefined) delete globalThis.sessionStorage;
        else globalThis.sessionStorage = originalSessionStorage;
    }
});
