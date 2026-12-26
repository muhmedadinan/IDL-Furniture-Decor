import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, afterEach, before, test } from "node:test";
import React from "react";
import { MemoryRouter } from "react-router-dom";
import { JSDOM } from "jsdom";
import { createServer } from "vite";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost:5173/admin/orders",
});

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.sessionStorage = dom.window.sessionStorage;
globalThis.localStorage = dom.window.localStorage;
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
let api;
let AdminOrders;
let AdminPaymentReconciliation;
let AdminCustomers;
let AdminCategories;
let AdminProducts;
let adminManagementService;
let adminCustomerService;
let adminCategoryService;
let adminProductService;
let render;
let screen;
let cleanup;
let fireEvent;
let waitFor;
let act;

before(async () => {
    ({ render, screen, cleanup, fireEvent, waitFor, act } = await import("@testing-library/react"));
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: api } = await vite.ssrLoadModule("/src/services/api.js"));
    ({ default: AdminOrders } = await vite.ssrLoadModule("/src/features/orders/pages/AdminOrders.jsx"));
    ({ default: AdminPaymentReconciliation } = await vite.ssrLoadModule(
        "/src/features/payments/pages/AdminPaymentReconciliation.jsx",
    ));
    ({ default: AdminCustomers } = await vite.ssrLoadModule("/src/features/profile/pages/AdminCustomers.jsx"));
    ({ default: AdminCategories } = await vite.ssrLoadModule("/src/features/category/pages/AdminCategories.jsx"));
    ({ default: AdminProducts } = await vite.ssrLoadModule("/src/features/products/pages/AdminProducts.jsx"));
    adminManagementService = await vite.ssrLoadModule("/src/services/adminManagementService.js");
    adminCustomerService = await vite.ssrLoadModule("/src/services/adminCustomerService.js");
    adminCategoryService = await vite.ssrLoadModule("/src/services/adminCategoryService.js");
    adminProductService = await vite.ssrLoadModule("/src/services/adminProductService.js");
});

afterEach(() => {
    cleanup();
    api.defaults.adapter = undefined;
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test("API services forward AbortSignal to Axios config without leaking it into query params", async () => {
    const controller = new AbortController();
    const captured = [];
    api.defaults.adapter = async (config) => {
        captured.push(config);
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
    };

    await adminManagementService.getAdminOrders({ page: 1, search: "chair", signal: controller.signal });
    await adminManagementService.getAdminInventory({ page: 1, search: "oak", signal: controller.signal });
    await adminManagementService.getAdminCoupons({ page: 1, search: "SAVE", signal: controller.signal });
    await adminManagementService.getAdminOffers({ page: 1, search: "fest", signal: controller.signal });
    await adminCustomerService.getAdminCustomers({ page: 1, search: "priya", signal: controller.signal });
    await adminCategoryService.getAdminCategories({ page: 1, search: "sofas", signal: controller.signal });
    await adminProductService.getAdminProducts({ page: 1, search: "table", signal: controller.signal });

    assert.equal(captured.length, 7);
    for (const config of captured) {
        assert.equal(config.signal, controller.signal);
        assert.equal("signal" in (config.params || {}), false);
    }
});

test("AdminOrders supports 300ms instant search, Enter submit, AbortSignal cancellation, and immediate Clear", async () => {
    const calls = [];
    api.defaults.adapter = async (config) => {
        calls.push(config);
        const q = config.params?.search || "";
        const page = Number(config.params?.page || 1);
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: {
                success: true,
                count: 20,
                page,
                page_size: 10,
                total_pages: 2,
                previous: page > 1 ? "prev" : null,
                next: page < 2 ? "next" : null,
                orders: [{
                    id: 1,
                    order_number: "11111111-1111-1111-1111-111111111111",
                    customer: `Order:${q || "all"}:p${page}`,
                    items: [{ product: "Teak Chair", quantity: 1 }],
                    payable_total_inclusive: "500.00",
                    payment_method: "cod",
                    payment_status: "pending",
                    status: "confirmed",
                    allowed_transitions: [],
                    created_at: "2026-12-26T10:00:00Z",
                }],
            },
        };
    };

    render(h(MemoryRouter, null, h(AdminOrders)));
    await waitFor(() => assert.ok(screen.getByText(/Order:all:p1/)));
    assert.equal(calls.length, 1);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => assert.ok(screen.getByText(/Order:all:p2/)));
    assert.equal(calls.length, 2);

    const input = screen.getByRole("searchbox", { name: "Search orders" });
    fireEvent.change(input, { target: { value: "priya" } });
    assert.equal(screen.getAllByRole("button", { name: "Clear order search" }).length, 1);

    await act(async () => { await sleep(120); });
    assert.equal(calls.length, 2);

    await waitFor(() => assert.equal(calls.length, 3), { timeout: 1500 });
    assert.equal(calls[2].params.search, "priya");
    assert.equal(calls[2].params.page, 1);
    assert.ok(calls[2].signal instanceof AbortSignal);

    // Unchanged whitespace-padded query skips redundant request
    fireEvent.change(input, { target: { value: " priya " } });
    await act(async () => { await sleep(360); });
    assert.equal(calls.length, 3);

    // Clear resets immediately without waiting 300ms
    const start = Date.now();
    fireEvent.click(screen.getByRole("button", { name: "Clear order search" }));
    assert.equal(input.value, "");
    await waitFor(() => assert.equal(calls.length, 4), { timeout: 200 });
    assert.ok(Date.now() - start < 250);
    assert.equal(calls[3].params.search, "");
    assert.equal(calls[3].params.page, 1);
});

test("AdminPaymentReconciliation preserves Record COD/Filters and supports instant search + immediate Clear", async () => {
    const calls = [];
    api.defaults.adapter = async (config) => {
        calls.push(config);
        const q = config.params?.search || "";
        return {
            status: 200,
            statusText: "OK",
            headers: {},
            config,
            data: {
                success: true,
                count: 1,
                page: 1,
                page_size: 10,
                total_pages: 1,
                payments: [{
                    id: 101,
                    order_number: "22222222-2222-2222-2222-222222222222",
                    customer_name: `Pay:${q || "all"}`,
                    payment_method: "cod",
                    payment_status: "pending",
                    status: "confirmed",
                    currency: "INR",
                    payable_total_inclusive: "599.00",
                    can_mark_cod_collected: false,
                    requires_reconciliation: false,
                }],
            },
        };
    };

    render(h(MemoryRouter, null, h(AdminPaymentReconciliation)));
    await waitFor(() => assert.ok(screen.getByText(/Pay:all/)));
    assert.ok(screen.getByRole("button", { name: "Record COD" }));
    assert.ok(screen.getByRole("button", { name: /Filters/ }));
    assert.equal(calls.length, 1);

    const input = screen.getByRole("searchbox", { name: "Search payments" });
    fireEvent.change(input, { target: { value: "ORD" } });
    assert.equal(screen.getAllByRole("button", { name: "Clear payment search" }).length, 1);

    await waitFor(() => assert.equal(calls.length, 2), { timeout: 1500 });
    assert.equal(calls[1].params.search, "ORD");
    assert.equal(calls[1].params.page, 1);
    assert.ok(calls[1].signal instanceof AbortSignal);

    const start = Date.now();
    fireEvent.click(screen.getByRole("button", { name: "Clear payment search" }));
    assert.equal(input.value, "");
    await waitFor(() => assert.equal(calls.length, 3), { timeout: 200 });
    assert.ok(Date.now() - start < 250);
    assert.equal(calls[2].params.search, undefined);
});

test("AdminCustomers, AdminCategories, and AdminProducts debounce 300ms with AbortSignal and single Clear button", async () => {
    const cases = [
        {
            name: "AdminCustomers",
            element: h(MemoryRouter, null, h(AdminCustomers)),
            searchLabel: "Search customers",
            clearLabel: "Clear customer search",
            urlPart: "admin/customers/",
            collection: "customers",
            row: (q) => ({ id: 1, full_name: `Cust:${q}`, email: "a@b.test", account_status: "active", is_active: true, is_blocked: false }),
        },
        {
            name: "AdminCategories",
            element: h(MemoryRouter, null, h(AdminCategories)),
            searchLabel: "Search categories",
            clearLabel: "Clear category search",
            urlPart: "admin/categories/",
            collection: "categories",
            row: (q) => ({ id: 1, name: `Cat:${q}`, is_active: true, product_count: 1 }),
        },
        {
            name: "AdminProducts",
            element: h(MemoryRouter, null, h(AdminProducts)),
            searchLabel: "Search products by name",
            clearLabel: "Clear product search",
            urlPart: "admin/products/",
            collection: "products",
            row: (q) => ({ id: 1, name: `Prod:${q}`, price: "100.00", selling_price: "100.00", stock_quantity: 5, is_published: true, images: [] }),
            extra: { total_stock: 5 },
        },
    ];

    for (const item of cases) {
        cleanup();
        const searchCalls = [];
        api.defaults.adapter = async (config) => {
            if (config.url?.includes(item.urlPart)) {
                searchCalls.push(config);
                const q = config.params?.search || "all";
                return {
                    status: 200,
                    statusText: "OK",
                    headers: {},
                    config,
                    data: {
                        success: true,
                        count: 1,
                        page: 1,
                        page_size: 10,
                        total_pages: 1,
                        previous: null,
                        next: null,
                        [item.collection]: [item.row(q)],
                        ...(item.extra || {}),
                    },
                };
            }
            return {
                status: 200,
                statusText: "OK",
                headers: {},
                config,
                data: { success: true, categories: [], count: 0, page: 1, page_size: 100, total_pages: 1 },
            };
        };

        render(item.element);
        await waitFor(() => assert.ok(searchCalls.length >= 1), { timeout: 1500 });
        const initialCount = searchCalls.length;

        const input = item.name === "AdminProducts"
            ? screen.getByRole("textbox", { name: item.searchLabel })
            : screen.getByRole("searchbox", { name: item.searchLabel });
        assert.equal(screen.queryByRole("button", { name: item.clearLabel }), null);

        fireEvent.change(input, { target: { value: "teak" } });
        assert.equal(screen.getAllByRole("button", { name: item.clearLabel }).length, 1);

        await waitFor(() => assert.equal(searchCalls.length, initialCount + 1), { timeout: 1500 });
        assert.equal(searchCalls[initialCount].params.search, "teak");
        assert.equal(searchCalls[initialCount].params.page, 1);
        assert.ok(searchCalls[initialCount].signal instanceof AbortSignal);

        fireEvent.click(screen.getByRole("button", { name: item.clearLabel }));
        assert.equal(input.value, "");
        await waitFor(() => assert.equal(searchCalls.length, initialCount + 2), { timeout: 250 });
        assert.equal(searchCalls[initialCount + 1].params.search, undefined);
    }
});

test("all type=search CSS files suppress native browser clear buttons and ProductListing uses 300ms debounce", () => {
    const cssFiles = [
        "../../features/products/pages/ProductListing.css",
        "../../features/profile/pages/AdminCustomers.css",
        "../../features/category/pages/AdminCategories.css",
        "../../features/payments/pages/AdminPaymentReconciliation.css",
        "./AdminManagement.css",
    ];
    for (const relPath of cssFiles) {
        const css = readFileSync(new URL(relPath, import.meta.url), "utf8");
        assert.match(css, /::-webkit-search-cancel-button/, `${relPath} must hide native search cancel button`);
    }
    const listingSource = readFileSync(new URL("../../features/products/pages/ProductListing.jsx", import.meta.url), "utf8");
    assert.match(listingSource, /const SEARCH_DEBOUNCE_MS = 300;/);
    assert.match(listingSource, /aria-label="Clear search"/);
    assert.match(listingSource, /new AbortController\(\)/);
});
