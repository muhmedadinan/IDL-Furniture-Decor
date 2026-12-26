import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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
let ProductPurchaseControls;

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
        { default: ProductPurchaseControls },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/products/pages/ProductDetails.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
        vite.ssrLoadModule("/src/context/WishlistContext.js"),
        vite.ssrLoadModule("/src/features/products/pages/ProductPurchaseControls.jsx"),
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

test("product purchase controls show Buy Now and the selected quantity", () => {
    const markup = renderToString(h(ProductPurchaseControls, {
        productName: "Wooden Chair",
        availability: "in_stock",
        quantity: "3",
        quantityLimit: 5,
        quantityIsValid: true,
        busy: false,
        pendingAction: "",
        error: "",
        onQuantityChange() {},
        onAddToCart() {},
        onBuyNow() {},
    }));
    assert.match(markup, /Buy now/);
    assert.match(markup, /aria-label="Buy Wooden Chair now"/);
    assert.match(markup, /value="3"/);
    assert.match(markup, /Maximum 5 per order/);
});

test("unavailable or invalid product quantity disables Buy Now", () => {
    const markup = renderToString(h(ProductPurchaseControls, {
        productName: "Wooden Chair",
        availability: "out_of_stock",
        quantity: "2",
        quantityLimit: 0,
        quantityIsValid: false,
        busy: false,
        pendingAction: "",
        error: "",
        onQuantityChange() {},
        onAddToCart() {},
        onBuyNow() {},
    }));
    assert.match(markup, /<button[^>]*disabled=""[^>]*aria-label="Buy Wooden Chair now"/);
});

test("cart API errors are presented as an accessible product action alert", () => {
    const markup = renderToString(h(ProductPurchaseControls, {
        productName: "Wooden Chair",
        availability: "in_stock",
        quantity: "1",
        quantityLimit: 5,
        quantityIsValid: true,
        busy: false,
        pendingAction: "",
        error: "The product is no longer available.",
        onQuantityChange() {},
        onAddToCart() {},
        onBuyNow() {},
    }));
    assert.match(markup, /role="alert"/);
    assert.match(markup, /The product is no longer available\./);
});

test("Product Details savings note distinguishes product discount, offer discount, and combined savings", () => {
    const detailsSource = readFileSync(new URL("./ProductDetails.jsx", import.meta.url), "utf8");
    const blockStart = detailsSource.indexOf("const productSavings = Number(");
    const blockEnd = detailsSource.indexOf('className="product-detail-price-block"', blockStart);
    assert.ok(blockStart >= 0 && blockEnd > blockStart);
    const block = detailsSource.slice(blockStart, blockEnd);

    assert.match(block, /product\.savings_per_unit/);
    assert.match(block, /product\.offer_discount_amount \?\? product\.active_offer\?\.discount_amount/);
    assert.match(block, /hasProductSavings && hasActiveOfferSavings/);
    assert.match(
        block,
        /You save \$\{formatPrice\(totalSavings\)\} total \(\$\{formatPrice\(productSavings\)\} product discount \+ \$\{formatPrice\(offerSavings\)\} with \$\{product\.active_offer\.name\}\)/,
    );
    assert.match(
        block,
        /hasActiveOfferSavings[\s\S]*?You save \$\{formatPrice\(offerSavings\)\} with \$\{product\.active_offer\.name\}/,
    );
    assert.match(
        block,
        /You save \$\{formatPrice\(hasProductSavings \? productSavings : totalSavings\)\}/,
    );
});
