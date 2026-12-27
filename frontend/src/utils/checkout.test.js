import assert from "node:assert/strict";
import { test } from "node:test";

import {
    checkoutCreationConfirmation,
    checkoutTotalPaise,
    checkoutWalletContributionError,
    decimalToPaise,
    initialAddressId,
    isCodEligible,
    isValidCheckoutOrderId,
    submitCheckoutOnce,
    walletCanCoverCheckout,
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

test("checkout accepts only a positive integer Order ID for confirmation navigation", () => {
    assert.equal(isValidCheckoutOrderId(1), true);
    assert.equal(isValidCheckoutOrderId(19), true);
    assert.equal(isValidCheckoutOrderId(0), false);
    assert.equal(isValidCheckoutOrderId(-1), false);
    assert.equal(isValidCheckoutOrderId("19"), false);
    assert.equal(isValidCheckoutOrderId(undefined), false);
});

test("COD Wallet contribution validation respects available balance and remaining-payable limit", () => {
    const validate = (contributionPaise, totalPaise = 1_250_000, availableBalancePaise = 300_000) => (
        checkoutWalletContributionError({
            paymentMethod: "cod",
            contributionPaise,
            totalPaise,
            availableBalancePaise,
            walletLoaded: true,
        })
    );

    assert.equal(validate(250_000), ""); // ₹12,500 less ₹2,500 leaves exactly ₹10,000 COD.
    assert.equal(isCodEligible(1_000_000), true);
    assert.equal(validate(249_999), ""); // ₹10,000.01 is a valid input but not COD-eligible.
    assert.equal(isCodEligible(1_000_001), false);
    assert.match(validate(300_001), /available Wallet balance/);
    assert.match(validate(1_250_001), /cannot exceed the estimated checkout total/);
    assert.match(checkoutWalletContributionError({
        paymentMethod: "cod",
        contributionPaise: 100,
        totalPaise: 1000,
        availableBalancePaise: 500,
        walletLoaded: false,
    }), /Load your Wallet balance/);
});

test("Wallet-only eligibility requires a valid available balance covering a positive total", () => {
    assert.equal(walletCanCoverCheckout("125.00", 12500), true);
    assert.equal(walletCanCoverCheckout("125.01", 12500), true);
    assert.equal(walletCanCoverCheckout("124.99", 12500), false);
    assert.equal(walletCanCoverCheckout("-1.00", 12500), false);
    assert.equal(walletCanCoverCheckout("12.345", 12500), false);
    assert.equal(walletCanCoverCheckout("125.00", null), false);
    assert.equal(walletCanCoverCheckout("0.00", 0), false);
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

