import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let ProductDetails;
let AuthContext;
let CartContext;
let WishlistContext;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: ProductDetails },
        { AuthContext },
        { CartContext },
        { WishlistContext },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/pages/home/ProductDetails.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
        vite.ssrLoadModule("/src/context/WishlistContext.js"),
    ]);
});

after(async () => {
    await vite?.close();
});

function renderProductDetails(returnTo) {
    return renderToString(h(MemoryRouter, {
        initialEntries: [{ pathname: "/product/wooden-chair", state: { returnTo } }],
    },
    h(AuthContext.Provider, {
        value: { isAuthenticated: false, user: null, loading: false, logout() {} },
    },
    h(CartContext.Provider, {
        value: { itemCount: 0, loading: false, mutating: false, addItem() {} },
    },
    h(WishlistContext.Provider, {
        value: { items: [], loading: false, mutating: false, addItem() {}, removeItem() {} },
    }, h(ProductDetails))))));
}

test("Product Details back link follows Shop, Wishlist, and Cart navigation state", () => {
    for (const [pathname, expectedLabel] of [
        ["/shop", "Back to Shop"],
        ["/wishlist", "Back to Wishlist"],
        ["/cart", "Back to Cart"],
    ]) {
        const markup = renderProductDetails({ pathname, search: "?page=2", hash: "#items" });
        assert.match(markup, new RegExp(`href="${pathname}\\?page=2#items"`));
        assert.match(markup, new RegExp(expectedLabel));
    }
});

test("direct and invalid Product Details navigation show a safe Back to Shop link", () => {
    for (const returnTo of [undefined, { pathname: "https://evil.example" }, { pathname: "/admin" }]) {
        const markup = renderProductDetails(returnTo);
        assert.match(markup, /href="\/shop"/);
        assert.match(markup, /Back to Shop/);
    }
});
