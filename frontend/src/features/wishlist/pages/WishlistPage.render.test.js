import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let WishlistPage;
let AuthContext;
let CartContext;
let WishlistContext;
let FeedbackMessage;
let WishlistIconButton;
let globalStyles;
let wishlistActionStyles;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: WishlistPage },
        { AuthContext },
        { CartContext },
        { WishlistContext },
        { default: FeedbackMessage },
        { default: WishlistIconButton },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/wishlist/pages/WishlistPage.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
        vite.ssrLoadModule("/src/context/WishlistContext.js"),
        vite.ssrLoadModule("/src/components/common/FeedbackMessage.jsx"),
        vite.ssrLoadModule("/src/components/common/WishlistIconButton.jsx"),
    ]);
    globalStyles = await readFile(new URL("../../../styles/global.css", import.meta.url), "utf8");
    wishlistActionStyles = await Promise.all([
        readFile(new URL("../../products/pages/ProductListing.css", import.meta.url), "utf8"),
        readFile(new URL("../../products/pages/ProductDetails.css", import.meta.url), "utf8"),
        readFile(new URL("./WishlistPage.css", import.meta.url), "utf8"),
    ]);
});

after(async () => {
    await vite?.close();
});

function renderWishlistProduct(product) {
    return renderToString(h(MemoryRouter, null,
        h(AuthContext.Provider, {
            value: { isAuthenticated: true, user: { id: 9, role: "customer" }, logout() {} },
        },
        h(CartContext.Provider, {
            value: { itemCount: 0, loading: false, mutating: false, addItem() {} },
        },
        h(WishlistContext.Provider, {
            value: {
                items: [{
                    id: 73,
                    product_id: 42,
                    availability: "in_stock",
                    product,
                }],
                loading: false,
                error: "",
                itemCount: 1,
                mutating: false,
                mutatingItemId: null,
                loadWishlist() {},
                removeItem() {},
                clearError() {},
            },
        }, h(WishlistPage))))));
}

const availableProduct = {
    id: 42,
    name: "Wooden Chair",
    slug: "wooden-chair",
    price: "125.00",
    category: { name: "Living Room" },
    images: [{
        id: 5,
        image: "https://images.example/wooden-chair.jpg",
        alt_text: "Wooden chair front view",
        is_primary: true,
    }],
};

test("wishlist product image and name link to details using the actual slug", () => {
    const markup = renderWishlistProduct(availableProduct);

    assert.equal((markup.match(/href="\/product\/wooden-chair"/g) || []).length, 2);
    assert.match(markup, /class="customer-wishlist-product-image-link"/);
    assert.match(markup, /aria-label="View Wooden Chair details"/);
    assert.match(markup, /src="https:\/\/images\.example\/wooden-chair\.jpg"/);
    assert.match(markup, /alt="Wooden chair front view"/);
});

test("wishlist product without a valid slug keeps its image fallback but has no broken details link", () => {
    for (const slug of [undefined, "chairs/wooden chair"]) {
        const product = { ...availableProduct, slug, images: [] };
        const markup = renderWishlistProduct(product);

        assert.doesNotMatch(markup, /href="\/product\//);
        assert.match(markup, /customer-wishlist-image-fallback/);
        assert.match(markup, />Wooden Chair</);
    }
});

test("wishlist page renders its Add to Cart action for an available saved product", () => {
    const markup = renderWishlistProduct(availableProduct);
    assert.match(markup, /Add to cart/);
    assert.match(markup, /Wooden Chair/);
    assert.match(markup, /href="\/shop"[^>]*>Continue shopping/);
});

test("unsaved Wishlist icon is an outlined black heart with accessible add state", () => {
    const markup = renderToString(h(WishlistIconButton, {
        isSaved: false,
        className: "wishlist-test-button",
        onClick() {},
    }));

    assert.match(markup, /aria-label="Add to wishlist"/);
    assert.match(markup, /title="Add to wishlist"/);
    assert.match(markup, /aria-pressed="false"/);
    assert.match(markup, /fill="none"/);
    assert.match(markup, /stroke="currentColor"/);
    assert.ok(wishlistActionStyles.every((styles) => styles.includes("color: #000")));
    assert.doesNotMatch(markup, /Add to wishlist<\/button>/);
});

test("saved Wishlist icon is a filled dark red heart with accessible remove state", () => {
    const markup = renderToString(h(WishlistIconButton, {
        isSaved: true,
        busy: true,
        disabled: true,
        className: "wishlist-test-button",
        onClick() {},
    }));

    assert.match(markup, /aria-label="Remove from wishlist"/);
    assert.match(markup, /title="Remove from wishlist"/);
    assert.match(markup, /aria-pressed="true"/);
    assert.match(markup, /aria-busy="true"/);
    assert.match(markup, /disabled=""/);
    assert.match(markup, /fill="#8b1e2d"/);
    assert.match(markup, /stroke="#8b1e2d"/);
    assert.ok(wishlistActionStyles.every((styles) => styles.includes("color: #000")));
    assert.doesNotMatch(markup, /Remove from wishlist<\/button>/);
});

test("each product heart renders only its own saved state", () => {
    const markup = renderToString(React.createElement("div", null,
        h(WishlistIconButton, { isSaved: true, className: "product-a-heart" }),
        h(WishlistIconButton, { isSaved: false, className: "product-b-heart" }),
    ));

    assert.match(markup, /class="product-a-heart"[^>]*aria-pressed="true"/);
    assert.match(markup, /<svg[^>]*fill="#8b1e2d"[^>]*stroke="#8b1e2d"/);
    assert.match(markup, /class="product-b-heart"[^>]*aria-pressed="false"/);
    assert.match(markup, /<svg[^>]*fill="none"[^>]*stroke="currentColor"/);
});

test("pending wishlist buttons stay fully opaque while mutation locking remains", () => {
    const [listingStyles, detailsStyles] = wishlistActionStyles;
    assert.match(listingStyles, /\.customer-product-wishlist-button:disabled\s*\{[^}]*opacity:\s*1;/);
    assert.match(listingStyles, /\.customer-shop-page\s+\.customer-product-wishlist-button:disabled\s*\{[^}]*background:\s*transparent;[^}]*color:\s*#000;/);
    assert.match(detailsStyles, /\.product-detail-wishlist-button:disabled\s*\{[^}]*opacity:\s*1;/);
});

test("error messages render as persistent accessible alerts with the error style", () => {
    const markup = renderToString(React.createElement(FeedbackMessage, {
        type: "error",
        message: "The saved address could not be updated.",
        className: "account-alert",
    }));

    assert.match(markup, /role="alert"/);
    assert.match(markup, /feedback-message--error/);
    assert.match(markup, /The saved address could not be updated\./);
    assert.match(globalStyles, /--app-error-color:\s*#b42318/i);
    assert.match(globalStyles, /body\s+\[role="alert"\][\s\S]*?color:\s*var\(--app-error-color\)/i);
});

test("success feedback is delegated to the shared toast system instead of rendered inline", () => {
    const markup = renderToString(React.createElement(FeedbackMessage, {
        type: "success",
        message: "Address saved.",
        className: "account-success",
        dismissible: true,
        onDismiss() {},
    }));

    assert.equal(markup, "");
    assert.match(globalStyles, /--app-success-color:\s*#111111/i);
    assert.match(globalStyles, /body\s+\.feedback-message--success\s*\{\s*color:\s*var\(--app-success-color\)/i);
});
