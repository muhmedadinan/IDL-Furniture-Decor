import assert from "node:assert/strict";
import { after, afterEach, before, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import { createServer } from "vite";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost:5173/admin/inventory",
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
let AdminListPage;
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
    ({ default: AdminListPage } = await vite.ssrLoadModule("/src/components/admin/AdminListPage.jsx"));
});

afterEach(() => {
    cleanup();
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const makeProps = (load) => ({
    title: "Inventory Management",
    description: "Monitor sellable stock.",
    noun: "Inventory items",
    load,
    fields: { collection: "items", columns: ["Name"] },
    renderRow: (item) => h("tr", { key: item.id }, h("td", null, item.name)),
});

test("AdminListPage debounces instant search by 300ms without Enter and resets pagination to page 1", async () => {
    const calls = [];
    const load = async (params) => {
        calls.push(params);
        return {
            success: true,
            items: [{ id: 1, name: `Result:${params.search || "all"}:p${params.page}` }],
            count: 20,
            page: params.page,
            page_size: 10,
            total_pages: 2,
            previous: params.page > 1 ? "prev" : null,
            next: params.page < 2 ? "next" : null,
        };
    };

    render(h(AdminListPage, makeProps(load)));
    await waitFor(() => assert.ok(screen.getByText("Result:all:p1")));
    assert.equal(calls.length, 1);

    // Move to page 2 first
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => assert.ok(screen.getByText("Result:all:p2")));
    assert.equal(calls.length, 2);

    // Type without pressing Enter: should NOT fire immediately before 300ms
    const input = screen.getByRole("searchbox", { name: "Search inventory items" });
    assert.equal(screen.queryByRole("button", { name: "Clear inventory items search" }), null);

    fireEvent.change(input, { target: { value: "teak" } });
    assert.equal(screen.getAllByRole("button", { name: "Clear inventory items search" }).length, 1);

    await act(async () => { await sleep(120); });
    assert.equal(calls.length, 2);

    // Fires automatically after 300ms on page 1
    await waitFor(() => assert.equal(calls.length, 3), { timeout: 1500 });
    assert.equal(calls[2].search, "teak");
    assert.equal(calls[2].page, 1);
    assert.ok(calls[2].signal instanceof AbortSignal);
    await waitFor(() => assert.ok(screen.getByText("Result:teak:p1")));
});

test("AdminListPage Clear button immediately clears, cancels pending debounce, and resets to page 1", async () => {
    const calls = [];
    const load = async (params) => {
        calls.push(params);
        return {
            success: true,
            items: [{ id: 1, name: `Row:${params.search || "all"}:p${params.page}` }],
            count: 20,
            page: params.page,
            page_size: 10,
            total_pages: 2,
            previous: params.page > 1 ? "prev" : null,
            next: params.page < 2 ? "next" : null,
        };
    };

    render(h(AdminListPage, makeProps(load)));
    await waitFor(() => assert.ok(screen.getByText("Row:all:p1")));

    // Apply search "oak", move to page 2
    const input = screen.getByRole("searchbox", { name: "Search inventory items" });
    fireEvent.change(input, { target: { value: "oak" } });
    fireEvent.submit(input.closest("form")); // Enter triggers immediately
    await waitFor(() => assert.ok(screen.getByText("Row:oak:p1")));
    assert.equal(calls.length, 2);
    assert.equal(calls[1].search, "oak");

    // Unchanged whitespace-padded query does not trigger redundant request
    fireEvent.change(input, { target: { value: "  oak  " } });
    await act(async () => { await sleep(380); });
    assert.equal(calls.length, 2);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => assert.ok(screen.getByText("Row:oak:p2")));
    assert.equal(calls.length, 3);

    // Click Clear: immediately empties input, resets search & page 1 without waiting 300ms
    const clearedAt = Date.now();
    fireEvent.click(screen.getByRole("button", { name: "Clear inventory items search" }));
    assert.equal(input.value, "");
    assert.equal(screen.queryByRole("button", { name: "Clear inventory items search" }), null);

    await waitFor(() => assert.equal(calls.length, 4), { timeout: 200 });
    assert.ok(Date.now() - clearedAt < 250);
    assert.equal(calls[3].search, "");
    assert.equal(calls[3].page, 1);
    await waitFor(() => assert.ok(screen.getByText("Row:all:p1")));
});

test("AdminListPage aborts previous request and ignores stale response", async () => {
    const requests = [];
    const load = (params) => new Promise((resolve) => {
        requests.push({ params, resolve, signal: params.signal });
    });

    render(h(AdminListPage, makeProps(load)));
    await waitFor(() => assert.equal(requests.length, 1));
    act(() => {
        requests[0].resolve({
            success: true,
            items: [{ id: 1, name: "Initial" }],
            count: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
            previous: null,
            next: null,
        });
    });
    await waitFor(() => assert.ok(screen.getByText("Initial")));

    const input = screen.getByRole("searchbox", { name: "Search inventory items" });
    // Trigger request #1 immediately via submit
    fireEvent.change(input, { target: { value: "slow" } });
    fireEvent.submit(input.closest("form"));
    await waitFor(() => assert.equal(requests.length, 2));
    assert.equal(requests[1].signal.aborted, false);

    // Trigger request #2 immediately via submit -> should abort #1
    fireEvent.change(input, { target: { value: "fast" } });
    fireEvent.submit(input.closest("form"));
    await waitFor(() => assert.equal(requests.length, 3));
    assert.equal(requests[1].signal.aborted, true);

    // Resolve newer request first
    act(() => {
        requests[2].resolve({
            success: true,
            items: [{ id: 2, name: "Fast Result" }],
            count: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
            previous: null,
            next: null,
        });
    });
    await waitFor(() => assert.ok(screen.getByText("Fast Result")));

    // Resolve stale aborted request afterward -> must NOT overwrite
    act(() => {
        requests[1].resolve({
            success: true,
            items: [{ id: 3, name: "Stale Result" }],
            count: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
            previous: null,
            next: null,
        });
    });
    await act(async () => { await sleep(30); });
    assert.ok(screen.getByText("Fast Result"));
    assert.equal(screen.queryByText("Stale Result"), null);
});
