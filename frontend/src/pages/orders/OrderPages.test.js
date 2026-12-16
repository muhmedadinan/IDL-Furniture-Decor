import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let MyOrdersContent;
let CustomerOrderCancellationDialog;
let pageSource;
let routerSource;
let protectedRouteSource;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ MyOrdersContent } = await vite.ssrLoadModule("/src/pages/orders/MyOrdersPage.jsx"));
    ({ CustomerOrderCancellationDialog } = await vite.ssrLoadModule("/src/pages/orders/OrderDetailsPage.jsx"));
    [pageSource, routerSource, protectedRouteSource] = await Promise.all([
        readFile(new URL("./OrderDetailsPage.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../App.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../components/common/ProtectedRoute.jsx", import.meta.url), "utf8"),
    ]);
});

after(async () => { await vite?.close(); });

test("My Orders exposes loading, empty, error, and order navigation states", () => {
    const loading = renderToString(h(MyOrdersContent, { orders: [], loading: true, error: "" }));
    const empty = renderToString(h(MemoryRouter, null, h(MyOrdersContent, { orders: [], loading: false, error: "" })));
    const failure = renderToString(h(MyOrdersContent, { orders: [], loading: false, error: "Orders unavailable", onRetry() {} }));
    const orders = renderToString(h(MemoryRouter, null, h(MyOrdersContent, {
        orders: [{
            id: 23,
            order_number: "a9f42f5a",
            created_at: "2026-01-01T10:00:00Z",
            payable_total_inclusive: "432.50",
            status: "confirmed",
            payment_status: "pending",
        }],
        loading: false,
        error: "",
    })));

    assert.match(loading, /Loading your orders/);
    assert.match(empty, /No orders yet/);
    assert.match(empty, /href="\/shop"/);
    assert.match(failure, /role="alert"/);
    assert.match(failure, /Try again/);
    assert.match(orders, /a9f42f5a/);
    assert.match(orders, /Confirmed/);
    assert.match(orders, /Payment: <!-- -->Pending/);
    assert.match(orders, /href="\/orders\/23"/);
});

test("cancellation dialog requires an explanation for Other and offers the approved reasons", () => {
    const markup = renderToString(h(CustomerOrderCancellationDialog, {
        openerRef: { current: null },
        initialReason: "Other",
        error: "",
        pending: false,
        onClose() {},
        onSubmit() {},
    }));
    assert.match(markup, /role="alertdialog"/);
    assert.match(markup, /required=""/);
    for (const reason of ["Ordered by mistake", "Found a better price", "Delivery taking too long", "No longer needed", "Other"]) {
        assert.match(markup, new RegExp(reason));
    }
    assert.match(markup, /Confirm cancellation/);
});

test("order routes remain customer-protected and successful checkout navigates to details", async () => {
    assert.match(routerSource, /<Route element=\{<ProtectedRoute \/>\}>[\s\S]*?path="\/orders"/);
    assert.match(routerSource, /path="\/orders\/:orderId"/);
    assert.match(protectedRouteSource, /if \(!isAuthenticated\)[\s\S]*?to="\/login"/);
    assert.match(pageSource, /status history/);
    assert.match(pageSource, /cancelOrder|submitCancellation/);
    const checkoutSource = await readFile(new URL("../checkout/CheckoutPage.jsx", import.meta.url), "utf8");
    assert.match(checkoutSource, /navigate\(`\/orders\/\$\{response\.order\.id\}`/);
    assert.match(pageSource, /Order placed successfully/);
    assert.match(pageSource, /Order created — Payment Pending/);
    assert.match(pageSource, /No payment success has been recorded yet/);
    assert.match(pageSource, /verifyCustomerRazorpayPayment/);
    assert.match(pageSource, /Pay securely with Razorpay/);
    assert.match(checkoutSource, /startPayment: paymentMethod === "razorpay"/);
    assert.doesNotMatch(pageSource, /createCheckoutOrder/);
});

