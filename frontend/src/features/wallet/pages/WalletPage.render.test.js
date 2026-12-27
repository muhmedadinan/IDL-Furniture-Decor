import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { createServer } from "vite";

let vite;
let WalletPageContent;
let HeaderAccountMenu;
let ProtectedRoute;
let AuthContext;
let appSource;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { WalletPageContent },
        { HeaderAccountMenu },
        { default: ProtectedRoute },
        { AuthContext },
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/wallet/pages/WalletPage.jsx"),
        vite.ssrLoadModule("/src/components/layout/Header.jsx"),
        vite.ssrLoadModule("/src/components/common/ProtectedRoute.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
    ]);
    appSource = await readFile(new URL("../../../app/router/AppRoutes.jsx", import.meta.url), "utf8");
});

after(async () => {
    await vite?.close();
});

const summary = { balance: "250.00", available_balance: "180.00", currency: "INR" };
const transactionPage = {
    count: 2,
    page: 1,
    page_size: 1,
    total_pages: 2,
    next: "next",
    previous: null,
};
const transactions = [
    { id: 9, entry_type: "credit", amount: "50.00", currency: "INR", reason_label: "Refund: item unavailable after payment", balance_after: "250.00", created_at: "2026-12-20T10:00:00Z" },
    { id: 8, entry_type: "debit", amount: "20.00", currency: "INR", reason_label: "Wallet used for checkout", balance_after: "200.00", created_at: "2026-12-19T10:00:00Z" },
];

function renderWallet(props = {}) {
    return renderToString(React.createElement(WalletPageContent, props)).replace(/<!--.*?-->/g, "");
}

test("Wallet page displays total and available INR balances and transaction details", () => {
    const markup = renderWallet({ summary, transactions, pagination: transactionPage, onPageChange() {}, onRetry() {} });

    assert.match(markup, /Total balance/);
    assert.match(markup, /₹250\.00/);
    assert.match(markup, /Available to use/);
    assert.match(markup, /₹180\.00/);
    assert.match(markup, /Refund: item unavailable after payment/);
    assert.match(markup, /Wallet used for checkout/);
    assert.match(markup, /Credit/);
    assert.match(markup, /Debit/);
    assert.match(markup, /\+₹50\.00/);
    assert.match(markup, /−₹20\.00/);
    assert.match(markup, /Balance ₹250\.00/);
    assert.match(markup, /Refresh Wallet/);
    assert.ok(markup.indexOf("item unavailable") < markup.indexOf("Wallet used for checkout"));
});

test("empty history, loading, API error retry, and pagination states are displayed", () => {
    assert.match(renderWallet({ summary, transactions: [], pagination: { count: 0, page: 1, total_pages: 1 } }), /No Wallet transactions yet/);
    assert.match(renderWallet({ loading: true }), /Loading your Wallet/);
    const errorMarkup = renderWallet({ error: "Please try again.", onRetry() {} });
    assert.match(errorMarkup, /role="alert"/);
    assert.match(errorMarkup, /Please try again\./);
    assert.match(errorMarkup, /Try again/);
    const paginatedMarkup = renderWallet({ summary, transactions, pagination: transactionPage, onPageChange() {}, onRetry() {} });
    assert.match(paginatedMarkup, /Page 1 of 2/);
    assert.match(paginatedMarkup, /Next/);
});

test("Wallet route is registered under the customer ProtectedRoute", () => {
    assert.match(appSource, /<Route element=\{<ProtectedRoute\s*\/>\}>[\s\S]*?<Route path="\/wallet" element=\{<WalletPage\s*\/>\} \/>/);
});

test("customer route guard allows customers and blocks guest or admin Wallet access", () => {
    const renderGuardedWallet = (auth) => renderToString(React.createElement(
        MemoryRouter,
        { initialEntries: ["/wallet"] },
        React.createElement(AuthContext.Provider, { value: auth },
            React.createElement(Routes, null,
                React.createElement(Route, { element: React.createElement(ProtectedRoute) },
                    React.createElement(Route, { path: "/wallet", element: React.createElement("p", null, "Wallet route content") }),
                ),
            ),
        ),
    ));

    assert.match(renderGuardedWallet({ isAuthenticated: true, loading: false, user: { role: "customer" } }), /Wallet route content/);
    assert.doesNotMatch(renderGuardedWallet({ isAuthenticated: false, loading: false, user: null }), /Wallet route content/);
    assert.doesNotMatch(renderGuardedWallet({ isAuthenticated: true, loading: false, user: { role: "admin" } }), /Wallet route content/);
});

test("account menu exposes the Wallet route", () => {
    const markup = renderToString(React.createElement(
        MemoryRouter,
        null,
        React.createElement(HeaderAccountMenu, { open: true, onSelect() {}, onLogout() {} }),
    ));
    assert.match(markup, /href="\/wallet"[^>]*role="menuitem"|role="menuitem"[^>]*href="\/wallet"/);
    assert.match(markup, />Wallet<\/a>/);
});
