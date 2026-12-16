import assert from "node:assert/strict";
import { test } from "node:test";

import {
    checkoutCreationConfirmation,
    checkoutTotalPaise,
    decimalToPaise,
    initialAddressId,
    isCodEligible,
    submitCheckoutOnce,
} from "./checkout.js";

test("checkout money parsing preserves decimal cents and rejects malformed values", () => {
    assert.equal(decimalToPaise("9999.99"), 999999);
    assert.equal(decimalToPaise("10000"), 1000000);
    assert.equal(decimalToPaise("1.2"), 120);
    assert.equal(decimalToPaise("-1.00"), null);
    assert.equal(checkoutTotalPaise("9950.00", "50.00"), 1000000);
});

test("default address is preferred and first saved address is the fallback", () => {
    assert.equal(initialAddressId([{ id: 3 }, { id: 8, is_default: true }]), "8");
    assert.equal(initialAddressId([{ id: 3 }, { id: 8 }]), "3");
    assert.equal(initialAddressId([]), "");
});

test("COD is available at exactly ₹10,000 and unavailable above it", () => {
    assert.equal(isCodEligible(1_000_000), true);
    assert.equal(isCodEligible(1_000_001), false);
    assert.equal(isCodEligible(null), false);
});

test("checkout confirmation distinguishes a placed COD order from pending online payment", () => {
    assert.deepEqual(checkoutCreationConfirmation({ payment_method: "cod" }), {
        title: "Order placed",
        message: "Your order has been placed.",
    });
    assert.deepEqual(checkoutCreationConfirmation({ payment_method: "razorpay" }), {
        title: "Payment pending",
        message: "Your order is awaiting online payment. Payment has not been completed.",
    });
});

test("submission lock prevents overlapping order creation calls", async () => {
    const lock = { current: false };
    let finish;
    let calls = 0;
    const first = submitCheckoutOnce(lock, () => {
        calls += 1;
        return new Promise((resolve) => { finish = resolve; });
    });

    assert.equal(await submitCheckoutOnce(lock, async () => { calls += 1; }), null);
    assert.equal(calls, 1);
    finish("created");
    assert.equal(await first, "created");
    assert.equal(lock.current, false);
});

