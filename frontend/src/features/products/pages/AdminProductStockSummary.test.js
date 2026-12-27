import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import React from "react";
import { renderToString } from "react-dom/server";
import { createServer } from "vite";

let vite;
let AdminProductStockSummary;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: AdminProductStockSummary } = await vite.ssrLoadModule(
        "/src/features/products/pages/AdminProductStockSummary.jsx",
    ));
});

after(async () => {
    await vite?.close();
});

function renderSummary(props) {
    return renderToString(React.createElement(AdminProductStockSummary, props));
}

test("displays the returned total stock count", () => {
    const markup = renderSummary({ totalStock: 1234, loading: false, error: "" });

    assert.match(markup, /Total Stock/);
    assert.match(markup, />1,234</);
    assert.match(markup, /Units across all non-deleted products/);
});

test("displays zero for an empty catalog", () => {
    const markup = renderSummary({ totalStock: 0, loading: false, error: "" });

    assert.match(markup, />0</);
});

test("shows loading and API error states", () => {
    const loadingMarkup = renderSummary({ totalStock: null, loading: true, error: "" });
    const errorMarkup = renderSummary({ totalStock: null, loading: false, error: "Request failed" });

    assert.match(loadingMarkup, /Loading…/);
    assert.match(loadingMarkup, /aria-busy="true"/);
    assert.match(errorMarkup, /Unavailable/);
    assert.match(errorMarkup, /Stock total could not be loaded/);
    assert.match(errorMarkup, /has-error/);
});

test("reflects a refreshed total after a product mutation reload", () => {
    const beforeDelete = renderSummary({ totalStock: 21, loading: false, error: "" });
    const afterDelete = renderSummary({ totalStock: 14, loading: false, error: "" });

    assert.match(beforeDelete, />21</);
    assert.match(afterDelete, />14</);
});
