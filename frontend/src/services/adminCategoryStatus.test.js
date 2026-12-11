import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let vite;
let api;
let setAdminCategoryActive;
let getCategoryStatusChange;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [{ default: api }, { setAdminCategoryActive }, { getCategoryStatusChange }] = await Promise.all([
        vite.ssrLoadModule("/src/services/api.js"),
        vite.ssrLoadModule("/src/services/adminCategoryService.js"),
        vite.ssrLoadModule("/src/utils/categoryStatus.js"),
    ]);
});

after(async () => {
    await vite?.close();
});

test("category status action and confirmation follow the current status", () => {
    const deactivate = getCategoryStatusChange(true, "Living Room");
    assert.equal(deactivate.action, "deactivate");
    assert.equal(deactivate.nextIsActive, false);
    assert.match(deactivate.title, /Deactivate/);
    assert.match(deactivate.confirmation, /Living Room/);
    assert.match(deactivate.confirmation, /products will remain unchanged/);

    const activate = getCategoryStatusChange(false, "Living Room");
    assert.equal(activate.action, "activate");
    assert.equal(activate.nextIsActive, true);
    assert.match(activate.title, /Activate/);
    assert.match(activate.confirmation, /Eligible products/);
});

test("admin category status service PATCHes only is_active on the existing detail endpoint", async () => {
    const originalAdapter = api.defaults.adapter;
    const originalSessionStorage = globalThis.sessionStorage;
    globalThis.sessionStorage = { getItem: () => null, setItem() {}, removeItem() {} };
    let requestConfig;
    api.defaults.adapter = async (config) => {
        requestConfig = config;
        return {
            data: { success: true, category: { id: 42, is_active: false } },
            status: 200,
            statusText: "OK",
            headers: {},
            config,
        };
    };
    try {
        const response = await setAdminCategoryActive(42, false);
        assert.equal(response.success, true);
        assert.equal(requestConfig.method, "patch");
        assert.equal(requestConfig.url, "admin/categories/42/");
        assert.deepEqual(JSON.parse(requestConfig.data), { is_active: false });
    } finally {
        api.defaults.adapter = originalAdapter;
        if (originalSessionStorage === undefined) delete globalThis.sessionStorage;
        else globalThis.sessionStorage = originalSessionStorage;
    }
});
