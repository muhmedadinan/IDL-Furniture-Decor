import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, afterEach, before, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import { createServer } from "vite";

const source = readFileSync(new URL("./AdminPaymentReconciliation.jsx", import.meta.url), "utf8");

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost:5173/admin/payments",
});

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.window = dom.window;
globalThis.document = dom.window.document;
Object.defineProperty(globalThis, "navigator", {
    value: dom.window.navigator,
    configurable: true,
});
globalThis.HTMLElement = dom.window.HTMLElement;
globalThis.HTMLInputElement = dom.window.HTMLInputElement;
globalThis.HTMLButtonElement = dom.window.HTMLButtonElement;
globalThis.Element = dom.window.Element;
globalThis.Node = dom.window.Node;
globalThis.Text = dom.window.Text;
globalThis.DocumentFragment = dom.window.DocumentFragment;
globalThis.Event = dom.window.Event;
globalThis.MouseEvent = dom.window.MouseEvent;
globalThis.KeyboardEvent = dom.window.KeyboardEvent;
globalThis.MutationObserver = dom.window.MutationObserver;
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);

const h = React.createElement;
let vite;
let PaymentReconciliationContent;
let adminPayments;
let render;
let screen;
let cleanup;
let userEvent;

before(async () => {
    const testingLibraryReact = await import("@testing-library/react");
    ({ render, screen, cleanup } = testingLibraryReact);
    ({ default: userEvent } = await import("@testing-library/user-event"));

    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ PaymentReconciliationContent } = await vite.ssrLoadModule(
        "/src/features/payments/pages/AdminPaymentReconciliation.jsx",
    ));
    adminPayments = await vite.ssrLoadModule("/src/utils/adminPayments.js");
});

afterEach(() => {
    cleanup();
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

test("refund reconciliation action is conditional, confirmed, guarded against duplicate requests, and refreshes details", () => {
    assert.match(source, /const reconciliationCandidate = getRefundReconciliationCandidate\(payment\)/);
    assert.match(source, /\{reconciliationCandidate &&/);
    assert.match(source, /role="alertdialog"/);
    assert.match(source, /aria-modal="true"/);
    assert.match(source, /requestInFlightRef\.current\) return/);
    assert.match(source, /reconcileAdminRefund\(reconciliationCandidate\.id\)/);
    assert.match(source, /await onRefresh\?\.\(payment\.id\)/);
});

test("reconciliation confirmation explains verification without submitting another refund", () => {
    assert.match(source, /verify the existing provider refund and matching webhook event/);
    assert.match(source, /will not submit another refund/);
    assert.match(source, /Confirm Reconciliation/);
});

test("issue refund action uses existing pending refund submission or links to Returns & Refunds", () => {
    assert.match(source, /refundTarget\.pending_refund_id/);
    assert.match(source, /submitAdminRefund\(refundId\)/);
    assert.match(source, /to="\/admin\/returns-refunds"/);
    assert.match(source, /recordAdminCODCollection\(codTarget\.id, codIdempotencyKey\)/);
    assert.match(source, /Record COD/);
});

test("payment formatting helpers support Razorpay, COD, and Wallet records", () => {
    assert.equal(adminPayments.formatPaymentMethodLabel("razorpay"), "Razorpay");
    assert.equal(adminPayments.formatPaymentMethodLabel("cod"), "Cash on Delivery");
    assert.equal(adminPayments.formatPaymentMethodLabel("wallet"), "Wallet");
    assert.equal(adminPayments.formatPaymentCurrency("1299.00", "INR"), "₹1,299");
    assert.equal(adminPayments.getPaymentStatusTone("paid"), "paid");
    assert.equal(adminPayments.getPaymentStatusTone("pending"), "pending");
    assert.equal(adminPayments.getPaymentStatusTone("refunded"), "refunded");
    assert.equal(adminPayments.getPaymentStatusTone("failed"), "failed");
    assert.equal(
        adminPayments.getPaymentReferenceLine({
            id: 42,
            payment_method: "cod",
            cod_collected_at: null,
            status: "confirmed",
        }),
        "PAY-42 · Awaiting collection",
    );
    assert.equal(
        adminPayments.getPaymentReferenceLine({
            id: 42,
            payment_method: "cod",
            cod_collected_at: "2026-12-26T10:00:00Z",
            status: "delivered",
        }),
        "PAY-42 · COD-DEL-42",
    );
    assert.equal(
        adminPayments.getPaymentReferenceLine({
            id: 77,
            payment_method: "razorpay",
            provider_capture_id: "pay_test_123",
        }),
        "PAY-77 · pay_test_123",
    );
    assert.equal(
        adminPayments.getRefundReconciliationCandidate({
            payment_method: "cod",
            requires_reconciliation: true,
            refunds: [],
        }),
        null,
    );
});

test("3-dot actions menu renders status-specific items for paid, pending COD, and failed records", async () => {
    const user = userEvent.setup();
    const selectedIds = [];
    const collectedIds = [];
    const refundedIds = [];

    const samplePayments = [
        {
            id: 101,
            order_number: "11111111-1111-1111-1111-111111111111",
            customer_name: "Aarav Mehta",
            payment_method: "razorpay",
            payment_status: "paid",
            status: "confirmed",
            currency: "INR",
            payable_total_inclusive: "1299.00",
            provider_capture_id: "pay_test_101",
            can_mark_cod_collected: false,
            requires_reconciliation: false,
        },
        {
            id: 102,
            order_number: "22222222-2222-2222-2222-222222222222",
            customer_name: "Priya Nair",
            payment_method: "cod",
            payment_status: "pending",
            status: "confirmed",
            currency: "INR",
            payable_total_inclusive: "599.00",
            cod_collected_at: null,
            can_mark_cod_collected: false,
            requires_reconciliation: false,
        },
        {
            id: 103,
            order_number: "33333333-3333-3333-3333-333333333333",
            customer_name: "Neha Sharma",
            payment_method: "cod",
            payment_status: "pending",
            status: "out_for_delivery",
            currency: "INR",
            payable_total_inclusive: "499.00",
            cod_collected_at: null,
            can_mark_cod_collected: true,
            requires_reconciliation: false,
        },
        {
            id: 104,
            order_number: "44444444-4444-4444-4444-444444444444",
            customer_name: "Divya Iyer",
            payment_method: "razorpay",
            payment_status: "failed",
            status: "pending_payment",
            currency: "INR",
            payable_total_inclusive: "299.00",
            can_mark_cod_collected: false,
            requires_reconciliation: false,
        },
    ];

    render(h(PaymentReconciliationContent, {
        loading: false,
        error: "",
        payments: samplePayments,
        selectedPayment: null,
        detailLoading: false,
        detailError: "",
        pagination: { count: 4, page: 1, page_size: 10, total_pages: 1 },
        onRetry: () => {},
        onSelect: (id) => selectedIds.push(id),
        onPageChange: () => {},
        onCloseDetails: () => {},
        onMarkCollected: (payment) => collectedIds.push(payment.id),
        onIssueRefund: (payment) => refundedIds.push(payment.id),
    }));

    // Paid Razorpay row: View details + Issue refund
    await user.click(screen.getByRole("button", { name: "Actions for ORD-101" }));
    assert.ok(screen.getByRole("menuitem", { name: "View details" }));
    const issueRefundItem = screen.getByRole("menuitem", { name: "Issue refund" });
    assert.equal(screen.queryByRole("menuitem", { name: "Mark collected" }), null);
    await user.click(issueRefundItem);
    assert.deepEqual(refundedIds, [101]);

    // Pending COD before delivery: View details + disabled Mark collected
    await user.click(screen.getByRole("button", { name: "Actions for ORD-102" }));
    const disabledCollect = screen.getByRole("menuitem", { name: "Mark collected" });
    assert.equal(disabledCollect.disabled, true);
    assert.equal(screen.queryByRole("menuitem", { name: "Issue refund" }), null);
    await user.click(screen.getByRole("menuitem", { name: "View details" }));
    assert.deepEqual(selectedIds, [102]);

    // Pending COD at delivery: View details + enabled Mark collected
    await user.click(screen.getByRole("button", { name: "Actions for ORD-103" }));
    const enabledCollect = screen.getByRole("menuitem", { name: "Mark collected" });
    assert.equal(enabledCollect.disabled, false);
    await user.click(enabledCollect);
    assert.deepEqual(collectedIds, [103]);

    // Failed Razorpay row: View details only
    await user.click(screen.getByRole("button", { name: "Actions for ORD-104" }));
    assert.ok(screen.getByRole("menuitem", { name: "View details" }));
    assert.equal(screen.queryByRole("menuitem", { name: "Issue refund" }), null);
    assert.equal(screen.queryByRole("menuitem", { name: "Mark collected" }), null);
    assert.ok(screen.getByText("Showing 1 to 4 of 4 payments"));
});
