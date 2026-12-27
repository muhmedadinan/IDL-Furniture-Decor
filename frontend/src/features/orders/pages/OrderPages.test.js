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
    ({ MyOrdersContent } = await vite.ssrLoadModule("/src/features/orders/pages/MyOrdersPage.jsx"));
    ({ CustomerOrderCancellationDialog } = await vite.ssrLoadModule("/src/features/orders/pages/OrderDetailsPage.jsx"));
    [pageSource, routerSource, protectedRouteSource] = await Promise.all([
        readFile(new URL("./OrderDetailsPage.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../app/router/AppRoutes.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../components/common/ProtectedRoute.jsx", import.meta.url), "utf8"),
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
    const plainOrders = orders.replace(/<!--.*?-->/g, "");
    assert.match(plainOrders, /a9f42f5a/);
    assert.match(plainOrders, /Confirmed/);
    assert.match(plainOrders, /PAYMENT/);
    assert.match(plainOrders, /Pending/);
    assert.match(plainOrders, /href="\/orders\/23"/);
    assert.match(plainOrders, /All \(1\)/);
    assert.match(plainOrders, /In Progress \(1\)/);
    assert.match(plainOrders, /Delivered \(0\)/);
    assert.match(plainOrders, /Returned \(0\)/);
});

test("My Orders renders COD pending, Wallet Credited, item summaries, and pagination", () => {
    const sampleOrders = Array.from({ length: 12 }, (_, index) => ({
        id: index + 1,
        order_number: `ORD-${1000 + index}`,
        created_at: "2026-10-08T10:00:00Z",
        final_order_amount_inclusive: "82900.00",
        payable_total_inclusive: index === 1 ? "0.00" : "82900.00",
        payment_method: index === 0 ? "cod" : index === 1 ? "wallet" : "razorpay",
        payment_status: index === 0 ? "pending" : index === 1 ? "refunded" : "paid",
        status: index === 0 ? "processing" : index === 1 ? "delivered" : "delivered",
        items: [{
            id: index + 100,
            product_name_snapshot: index === 0 ? "Oslo Teak Sofa" : "Kyoto Dining Table",
            quantity: 2,
            line_total_inclusive: "82900.00",
        }],
        return_summary: index === 1
            ? { eligible: false, request: { id: 9, status: "approved", wallet_credited: true } }
            : { eligible: false, request: null },
    }));

    const markup = renderToString(h(MemoryRouter, null, h(MyOrdersContent, {
        orders: sampleOrders,
        loading: false,
        error: "",
        onPrintInvoice() {},
        onDownloadInvoice() {},
    })));

    assert.match(markup, /COD Pending/);
    assert.match(markup, /Wallet Credited/);
    assert.match(markup, /Oslo Teak Sofa · Cash on Delivery/);
    assert.match(markup, /Kyoto Dining Table · IDL Wallet/);
    assert.match(markup, /₹82,900/);
    assert.match(markup, /Showing <!-- -->1<!-- -->–<!-- -->10<!-- --> of <!-- -->12<!-- --> <!-- -->orders/);
    assert.match(markup, /Invoice/);
    assert.match(markup, /Track/);
    assert.match(markup, /Buy Again/);
    assert.match(markup, /Search order ID or item/);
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
    const checkoutSource = await readFile(new URL("../../checkout/pages/CheckoutPage.jsx", import.meta.url), "utf8");
    assert.match(checkoutSource, /navigate\(`\/orders\/\$\{outcome\.order\.id\}`/);
    assert.match(checkoutSource, /outcome\.type === "order" && isValidCheckoutOrderId\(outcome\.order\?\.id\)/);
    assert.doesNotMatch(checkoutSource, /startPayment:/);
    assert.match(pageSource, /Order placed successfully/);
    assert.match(pageSource, /Order created — Payment Pending/);
    assert.match(pageSource, /No payment success has been recorded yet/);
    assert.match(pageSource, /verifyCustomerRazorpayPayment/);
    assert.match(pageSource, /Pay securely with Razorpay/);
    assert.doesNotMatch(pageSource, /createCheckoutOrder/);
});

