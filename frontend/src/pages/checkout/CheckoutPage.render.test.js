import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let CheckoutPage;
let AuthContext;
let CartContext;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: CheckoutPage },
        { AuthContext },
        { CartContext },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/pages/checkout/CheckoutPage.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
    ]);
});

after(async () => { await vite?.close(); });

test("checkout renders cart items, address section, payment choices, and server-total summary", () => {
    const cartProvider = h(CartContext.Provider, {
        value: {
            cart: {
                items: [{
                    id: 5,
                    product: { name: "Oak chair", availability: "in_stock", images: [] },
                    unit_price: "9950.00",
                    quantity: 1,
                    item_subtotal: "9950.00",
                }],
                total: "9950.00",
            },
            loading: false,
            error: "",
            refreshCart() {},
        },
    }, h(CheckoutPage));
    const authProvider = h(AuthContext.Provider, {
        value: { isAuthenticated: true, user: { role: "customer" } },
    }, cartProvider);
    const markup = renderToString(h(MemoryRouter, null, authProvider));

    assert.match(markup, /Checkout/);
    assert.match(markup, /Delivery address/);
    assert.match(markup, /Oak chair/);
    assert.match(markup, /Cash on Delivery/);
    assert.match(markup, /Razorpay Online Payment/);
    assert.match(markup, /Pay securely after your order and inventory reservation are created/);
    assert.match(markup, /Payment summary/);
    assert.match(markup, /Total payable/);
});

