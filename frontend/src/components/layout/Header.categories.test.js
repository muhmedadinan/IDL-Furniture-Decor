import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

let vite;
let HeaderCategoriesMenu;
let HeaderAccountMenu;
let headerSource;
let headerStyles;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ HeaderCategoriesMenu, HeaderAccountMenu } = await vite.ssrLoadModule("/src/components/layout/Header.jsx"));
    [headerSource, headerStyles] = await Promise.all([
        readFile(new URL("./Header.jsx", import.meta.url), "utf8"),
        readFile(new URL("./Header.css", import.meta.url), "utf8"),
    ]);
});

after(async () => {
    await vite?.close();
});

function renderMenu(props) {
    return renderToString(React.createElement(
        MemoryRouter,
        null,
        React.createElement(HeaderCategoriesMenu, { open: true, ...props }),
    ));
}

test("navbar menu displays active categories and links to the Shop category filter", () => {
    const markup = renderMenu({
        categories: [
            { id: 4, name: "Living Room", slug: "living-room" },
            { id: 5, name: "Inactive", slug: "inactive", is_active: false },
            { id: 6, name: "Deleted", slug: "deleted", is_deleted: true },
        ],
    });

    assert.match(markup, /Living Room/);
    assert.match(markup, /href="\/shop\?category=4"/);
    assert.doesNotMatch(markup, /Inactive|Deleted/);
});

test("navbar category menu exposes loading, empty, and error states", () => {
    assert.match(renderMenu({ loading: true }), /Loading categories/);
    assert.match(renderMenu({ categories: [] }), /No categories are available/);
    assert.match(renderMenu({ error: "Network error", onRetry: () => {} }), /role="alert"/);
    assert.match(renderMenu({ error: "Network error", onRetry: () => {} }), /Retry/);
});

test("customer account menu links existing routes in the requested order and reuses logout", () => {
    const markup = renderToString(React.createElement(
        MemoryRouter,
        null,
        React.createElement(HeaderAccountMenu, {
            open: true,
            onSelect() {},
            onLogout() {},
        }),
    ));
    const entries = [...markup.matchAll(/(?:href="([^"]+)"[^>]*role="menuitem"|role="menuitem"[^>]*href="([^"]+)")/g)]
        .map((match) => match[1] || match[2]);

    assert.deepEqual(entries, ["/profile", "/addresses", "/orders", "/wishlist"]);
    assert.match(markup, /aria-label="Customer account"/);
    assert.match(markup, /Logout/);
    assert.match(headerSource, /const requestHeaderLogout = \(\) => \{[\s\S]*?setLogoutDialogOpen\(true\);/);
    assert.match(headerSource, /const confirmHeaderLogout = \(\) => \{[\s\S]*?logout\(\);[\s\S]*?navigate\("\/login", \{ replace: true \}\);/);
    assert.match(headerSource, /onLogout=\{requestHeaderLogout\}/);
    assert.match(headerSource, /onConfirm=\{confirmHeaderLogout\}/);
    for (const unavailable of ["My Wallet", "Shipping Policy", "Terms & Conditions", "Privacy Policy"]) {
        assert.doesNotMatch(markup, new RegExp(unavailable.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    }
});

test("account dropdown has accessible menu semantics, dismissal, keyboard focus, and mobile positioning", () => {
    assert.match(headerSource, /aria-haspopup="menu"/);
    assert.match(headerSource, /aria-expanded=\{accountOpen\}/);
    assert.match(headerSource, /document\.addEventListener\("pointerdown", handlePointerDown\)/);
    assert.match(headerSource, /event\.key === "Escape"/);
    assert.match(headerSource, /event\.key === "ArrowDown"/);
    assert.match(headerSource, /event\.key === "ArrowUp"/);
    assert.match(headerSource, /event\.key === "Home"/);
    assert.match(headerSource, /event\.key === "End"/);
    assert.match(headerStyles, /\.header-account-menu\s*\{[\s\S]*?position:\s*absolute/);
    assert.match(headerStyles, /width:\s*min\(260px, calc\(100vw - 24px\)\)/);
});

test("authenticated navbar replaces the name and standalone logout with an account menu trigger", () => {
    assert.match(headerSource, /aria-label="Open account menu"/);
    assert.doesNotMatch(headerSource, /user\?\.full_name\?\.split/);
    assert.doesNotMatch(headerSource, /className="header-icon header-logout"/);
});
