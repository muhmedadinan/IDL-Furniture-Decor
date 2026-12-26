import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

let vite;
let CartPage;
let AuthContext;
let CartContext;
const cartStyles = readFileSync(new URL("./CartPage.css", import.meta.url), "utf8");

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: CartPage },
        { AuthContext },
        { CartContext },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/cart/pages/CartPage.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
    ]);
});

after(async () => {
    await vite?.close();
});

function renderCart(product, { quantity = 1, error = "" } = {}) {
    return renderToString(React.createElement(MemoryRouter, null,
        React.createElement(AuthContext.Provider, {
            value: { isAuthenticated: true, user: { id: 9, role: "customer" }, logout() {} },
        },
        React.createElement(CartContext.Provider, {
            value: {
                cart: {
                    id: 4,
                    items: [{
                        id: 12,
                        product,
                        unit_price: "125.00",
                        quantity,
                        item_subtotal: `${125 * quantity}.00`,
                    }],
                    total: "125.00",
                },
                itemCount: 1,
                loading: false,
                mutating: false,
                error,
                notice: "",
                refreshCart() {},
                updateItemQuantity() {},
                removeItem() {},
                clearItems() {},
                clearError() {},
                dismissNotice() {},
            },
        }, React.createElement(CartPage)))));
}

test("cart image and product name link to details using the cart product slug", () => {
    const markup = renderCart({
        id: 42,
        slug: "wooden-chair",
        name: "Wooden Chair",
        availability: "in_stock",
        images: [{ id: 3, image: "https://images.example/chair.jpg", is_primary: true }],
    });

    assert.equal((markup.match(/href="\/product\/wooden-chair"/g) || []).length, 2);
    assert.match(markup, /aria-label="View Wooden Chair details"/);
    assert.match(markup, />Wooden Chair</);
});

test("cart item without a usable product slug does not create a broken product link", () => {
    const markup = renderCart({
        id: 42,
        name: "Product unavailable",
        availability: "out_of_stock",
        images: [],
    });

    assert.doesNotMatch(markup, /href="\/product\//);
    assert.match(markup, /Product unavailable/);
    assert.match(markup, /Currently out of stock/);
});

test("cart shows the configured limit and disables increases at the limit", () => {
    const markup = renderCart({
        id: 42,
        slug: "wooden-chair",
        name: "Wooden Chair",
        availability: "in_stock",
        maximum_quantity_per_customer: 3,
        images: [],
    }, { quantity: 3 });

    assert.match(markup, /This product has a limit of <!-- -->3<!-- --> per customer\./);
    assert.match(markup, /aria-label="Increase Wooden Chair quantity" disabled/);
    assert.match(markup, /aria-label="Decrease Wooden Chair quantity"/);
});

test("cart explains when an existing quantity is above a newly lowered limit", () => {
    const markup = renderCart({
        id: 42,
        name: "Wooden Chair",
        availability: "in_stock",
        maximum_quantity_per_customer: 3,
        images: [],
    }, { quantity: 5 });

    assert.match(markup, /Your current quantity is above this limit\. Reduce it to 3 or remove this item\./);
    assert.match(markup, /aria-label="Decrease Wooden Chair quantity"/);
    assert.match(markup, /aria-label="Increase Wooden Chair quantity" disabled/);
});

test("cart displays a backend product quantity limit error accessibly", () => {
    const markup = renderCart({
        id: 42,
        name: "Wooden Chair",
        availability: "in_stock",
        maximum_quantity_per_customer: 3,
        images: [],
    }, { error: "This product has a limit of 3 per customer." });

    assert.match(markup, /role="alert"/);
    assert.match(markup, /This product has a limit of 3 per customer\./);
});

test("checkout link remains a centered full-width action in the cart summary", () => {
    const markup = renderCart({
        id: 42,
        slug: "wooden-chair",
        name: "Wooden Chair",
        availability: "in_stock",
        images: [],
    });

    assert.match(markup, /class="customer-cart-checkout" href="\/checkout" data-discover="true">Checkout<\/a>/);
    assert.match(cartStyles, /\.customer-cart-summary > a:not\(\.customer-cart-checkout\)/);
    assert.match(cartStyles, /\.customer-cart-checkout\s*\{[^}]*display:\s*flex;[^}]*min-height:\s*48px;[^}]*align-items:\s*center;[^}]*justify-content:\s*center;/s);
});

test("mobile cart summary keeps checkout within its card without horizontal overflow", () => {
    assert.match(cartStyles, /@media\s*\(max-width:\s*560px\)[\s\S]*?\.customer-cart-summary > \.customer-cart-checkout\s*\{[^}]*display:\s*flex;[^}]*width:\s*100%;[^}]*min-height:\s*48px;/);
});

test("cart summary prefers active coupon preview snapshot values before falling back to cart totals", () => {
    const cartSource = readFileSync(new URL("./CartPage.jsx", import.meta.url), "utf8");
    assert.match(
        cartSource,
        /const originalSubtotal = activeCoupon\?\.summary\?\.original_product_subtotal\s*\?\? cart\?\.original_subtotal\s*\?\? cart\?\.total;/,
    );
    assert.match(
        cartSource,
        /const productDiscountValue = Number\(\s*activeCoupon\?\.summary\?\.product_discount_total\s*\?\? cart\?\.product_discount_total\s*\?\? 0,\s*\);/,
    );
    assert.match(
        cartSource,
        /const offerDiscountValue = Number\(\s*activeCoupon\?\.summary\?\.offer_discount_total\s*\?\? cart\?\.offer_discount_total\s*\?\? 0,\s*\);/,
    );
    assert.match(
        cartSource,
        /const discountedSubtotal = activeCoupon\?\.summary\?\.discounted_product_subtotal\s*\?\? cart\?\.total;/,
    );
    assert.match(
        cartSource,
        /<span>Discounted subtotal<\/span>\s*<strong>\{formatPrice\(discountedSubtotal\)\}<\/strong>/,
    );
});
