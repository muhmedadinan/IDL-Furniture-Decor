import assert from "node:assert/strict";
import { after, afterEach, before, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import { createServer } from "vite";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost:5173/checkout",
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
let CouponSection;
let render;
let screen;
let cleanup;
let fireEvent;
let userEvent;

before(async () => {
    const testingLibraryReact = await import("@testing-library/react");
    ({ render, screen, cleanup, fireEvent } = testingLibraryReact);
    ({ default: userEvent } = await import("@testing-library/user-event"));

    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: CouponSection } = await vite.ssrLoadModule("/src/components/common/CouponSection.jsx"));
});

afterEach(() => {
    cleanup();
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

function renderInCheckoutForm(couponProps = {}) {
    let parentSubmits = 0;
    const onParentSubmit = (event) => {
        event.preventDefault();
        parentSubmits += 1;
    };
    const result = render(
        h(
            "form",
            { "data-testid": "checkout-form", onSubmit: onParentSubmit },
            h(CouponSection, {
                appliedCoupon: null,
                applying: false,
                disabled: false,
                disabledNote: "",
                error: "",
                message: "",
                onApply: async () => false,
                onRemove() {},
                onClearFeedback() {},
                ...couponProps,
            }),
            h("button", { type: "submit" }, "Continue to payment"),
        ),
    );
    return {
        ...result,
        getParentSubmits: () => parentSubmits,
    };
}

test("renders inside a parent checkout form with no nested form element", () => {
    renderInCheckoutForm();
    assert.equal(document.querySelectorAll("form").length, 1);
    const applyButton = screen.getByRole("button", { name: "Apply" });
    assert.equal(applyButton.getAttribute("type"), "button");
    assert.ok(screen.getByRole("group", { name: "Coupon code entry" }));
});

test("clicking Apply invokes onApply once, does not submit parent form, and clears input on success", async () => {
    const user = userEvent.setup();
    const appliedCodes = [];
    const { getParentSubmits } = renderInCheckoutForm({
        onApply: async (code) => {
            appliedCodes.push(code);
            return true;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    await user.type(input, "  SAVE10  ");
    await user.click(screen.getByRole("button", { name: "Apply" }));

    assert.deepEqual(appliedCodes, ["SAVE10"]);
    assert.equal(getParentSubmits(), 0);
    assert.equal(input.value, "");
});

test("pressing Enter invokes onApply once, does not submit parent form, and clears input on success", async () => {
    const user = userEvent.setup();
    const appliedCodes = [];
    const { getParentSubmits } = renderInCheckoutForm({
        onApply: async (code) => {
            appliedCodes.push(code);
            return true;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    await user.type(input, "FESTIVE50{Enter}");

    assert.deepEqual(appliedCodes, ["FESTIVE50"]);
    assert.equal(getParentSubmits(), 0);
    assert.equal(input.value, "");
});

test("IME-composing Enter does not trigger coupon submission or parent form submission", async () => {
    const user = userEvent.setup();
    let applyCount = 0;
    const { getParentSubmits } = renderInCheckoutForm({
        onApply: async () => {
            applyCount += 1;
            return true;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    await user.type(input, "SAVE10");
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });

    assert.equal(applyCount, 0);
    assert.equal(getParentSubmits(), 0);
    assert.equal(input.value, "SAVE10");
});

test("empty or whitespace-only input shows validation error on Enter and keeps Apply disabled", async () => {
    const user = userEvent.setup();
    let applyCount = 0;
    const { getParentSubmits } = renderInCheckoutForm({
        onApply: async () => {
            applyCount += 1;
            return true;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    const applyButton = screen.getByRole("button", { name: "Apply" });
    assert.equal(applyButton.disabled, true);

    await user.click(input);
    await user.keyboard("{Enter}");
    assert.equal(screen.getByRole("alert").textContent, "Enter a coupon code.");
    assert.equal(input.getAttribute("aria-invalid"), "true");
    assert.equal(applyCount, 0);
    assert.equal(getParentSubmits(), 0);

    await user.type(input, "   ");
    assert.equal(applyButton.disabled, true);
    await user.keyboard("{Enter}");
    assert.equal(screen.getByRole("alert").textContent, "Enter a coupon code.");
    assert.equal(applyCount, 0);
    assert.equal(getParentSubmits(), 0);
});

test("failed application preserves the entered coupon code", async () => {
    const user = userEvent.setup();
    const appliedCodes = [];
    const { getParentSubmits } = renderInCheckoutForm({
        onApply: async (code) => {
            appliedCodes.push(code);
            return false;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    await user.type(input, "EXPIRED");
    await user.click(screen.getByRole("button", { name: "Apply" }));

    assert.deepEqual(appliedCodes, ["EXPIRED"]);
    assert.equal(input.value, "EXPIRED");
    assert.equal(getParentSubmits(), 0);
});

test("applying state displays Applying… and disables input, Apply, and Remove controls", async () => {
    const user = userEvent.setup();
    let applyCount = 0;
    let removeCount = 0;

    const { rerender } = render(
        h(CouponSection, {
            appliedCoupon: null,
            applying: true,
            onApply: async () => {
                applyCount += 1;
                return true;
            },
            onRemove: () => {
                removeCount += 1;
            },
        }),
    );

    const input = screen.getByLabelText("Coupon code");
    const applyingButton = screen.getByRole("button", { name: "Applying…" });
    assert.equal(input.disabled, true);
    assert.equal(applyingButton.disabled, true);

    await user.click(applyingButton);
    assert.equal(applyCount, 0);

    rerender(
        h(CouponSection, {
            appliedCoupon: { code: "SAVE10", discountAmount: "500.00" },
            applying: true,
            onApply: async () => true,
            onRemove: () => {
                removeCount += 1;
            },
        }),
    );
    const removeButton = screen.getByRole("button", { name: "Remove coupon SAVE10" });
    assert.equal(removeButton.disabled, true);
    await user.click(removeButton);
    assert.equal(removeCount, 0);
});

test("API error renders accessibly and clears feedback when user edits input", async () => {
    const user = userEvent.setup();
    let clearedCount = 0;
    renderInCheckoutForm({
        error: "Coupon SAVE10 requires a minimum order of ₹5,000.00.",
        message: "Applied successfully.",
        onClearFeedback: () => {
            clearedCount += 1;
        },
    });

    const input = screen.getByLabelText("Coupon code");
    const alert = screen.getByRole("alert");
    assert.equal(alert.textContent, "Coupon SAVE10 requires a minimum order of ₹5,000.00.");
    assert.equal(input.getAttribute("aria-invalid"), "true");
    assert.equal(screen.queryByText("Applied successfully."), null);

    await user.type(input, "A");
    assert.equal(clearedCount, 1);
});

test("remove coupon button invokes onClearFeedback and onRemove without submitting parent form", async () => {
    const user = userEvent.setup();
    const events = [];
    const { getParentSubmits } = renderInCheckoutForm({
        appliedCoupon: { code: "SAVE10", discountAmount: "500.00" },
        onClearFeedback: () => events.push("clear"),
        onRemove: () => events.push("remove"),
    });

    assert.ok(screen.getByText("SAVE10"));
    assert.ok(screen.getByText("−₹500.00 off"));

    await user.click(screen.getByRole("button", { name: "Remove coupon SAVE10" }));
    assert.deepEqual(events, ["clear", "remove"]);
    assert.equal(getParentSubmits(), 0);
});

test("disabled state shows note and prevents coupon interactions", async () => {
    const user = userEvent.setup();
    let applyCount = 0;
    let removeCount = 0;

    const { rerender } = render(
        h(CouponSection, {
            appliedCoupon: null,
            disabled: true,
            disabledNote: "Cancel the active checkout before changing your coupon.",
            onApply: async () => {
                applyCount += 1;
                return true;
            },
            onRemove: () => {
                removeCount += 1;
            },
        }),
    );

    const input = screen.getByLabelText("Coupon code");
    const applyButton = screen.getByRole("button", { name: "Apply" });
    assert.equal(input.disabled, true);
    assert.equal(applyButton.disabled, true);
    assert.ok(screen.getByText("Cancel the active checkout before changing your coupon."));

    fireEvent.keyDown(input, { key: "Enter" });
    await user.click(applyButton);
    assert.equal(applyCount, 0);

    rerender(
        h(CouponSection, {
            appliedCoupon: { code: "SAVE10", discountAmount: "500.00" },
            disabled: true,
            onApply: async () => true,
            onRemove: () => {
                removeCount += 1;
            },
        }),
    );
    const removeButton = screen.getByRole("button", { name: "Remove coupon SAVE10" });
    assert.equal(removeButton.disabled, true);
    await user.click(removeButton);
    assert.equal(removeCount, 0);
});
