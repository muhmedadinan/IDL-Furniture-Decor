import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

let vite;
let AdminProductCreate;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: AdminProductCreate } = await vite.ssrLoadModule("/src/features/products/pages/AdminProductCreate.jsx"));
});

after(async () => {
    await vite?.close();
});

test("admin create form exposes the bounded per-customer quantity setting", () => {
    const markup = renderToString(React.createElement(
        MemoryRouter,
        null,
        React.createElement(AdminProductCreate),
    ));

    assert.match(markup, /Maximum Quantity Per Customer/);
    assert.match(markup, /id="admin-product-max-quantity"[^>]*min="1"[^>]*max="99"/);
    assert.match(markup, /id="admin-product-max-quantity"[^>]*value="99"/);
});

test("admin create form marks product images as required", () => {
    const markup = renderToString(React.createElement(
        MemoryRouter,
        null,
        React.createElement(AdminProductCreate),
    ));

    assert.match(markup, /At least one image is required/);
    assert.match(markup, /At least one image must be selected/);
});
