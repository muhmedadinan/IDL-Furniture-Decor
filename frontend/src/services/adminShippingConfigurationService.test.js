import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let vite;
let api;
let getAdminShippingConfiguration;
let updateAdminShippingConfiguration;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [{ default: api }, {
        getAdminShippingConfiguration,
        updateAdminShippingConfiguration,
    }] = await Promise.all([
        vite.ssrLoadModule("/src/services/api.js"),
        vite.ssrLoadModule("/src/services/adminShippingConfigurationService.js"),
    ]);
});

after(async () => {
    await vite?.close();
});

test("shipping settings service uses the protected Admin endpoint", async () => {
    const originalAdapter = api.defaults.adapter;
    const originalSessionStorage = globalThis.sessionStorage;
    globalThis.sessionStorage = {
        getItem: () => null,
        setItem() {},
        removeItem() {},
    };
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        return {
            data: { success: true, configuration: { shipping_amount_inclusive: "63.25" } },
            status: 200,
            statusText: "OK",
            headers: {},
            config,
        };
    };

    try {
        const retrieved = await getAdminShippingConfiguration();
        const updated = await updateAdminShippingConfiguration("63.25");

        assert.equal(retrieved.configuration.shipping_amount_inclusive, "63.25");
        assert.equal(updated.configuration.shipping_amount_inclusive, "63.25");
        assert.equal(requests[0].method, "get");
        assert.equal(requests[0].url, "admin/settings/shipping/");
        assert.equal(requests[1].method, "patch");
        assert.equal(requests[1].url, "admin/settings/shipping/");
        assert.deepEqual(JSON.parse(requests[1].data), {
            shipping_amount_inclusive: "63.25",
        });
    } finally {
        api.defaults.adapter = originalAdapter;
        if (originalSessionStorage === undefined) delete globalThis.sessionStorage;
        else globalThis.sessionStorage = originalSessionStorage;
    }
});
