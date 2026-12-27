import assert from "node:assert/strict";
import { test } from "node:test";
import {
    getBuyNowQuantityLimit,
    getBuyNowReturnLocation,
    isValidBuyNowQuantity,
    submitBuyNowOnce,
} from "./buyNow.js";
import { getSafeLoginDestination } from "./loginRedirect.js";

const product = {
    id: 42,
    availability: "in_stock",
    stock_quantity: 8,
    maximum_quantity_per_customer: 5,
};

test("Buy Now quantity is capped by both available stock and the per-order limit", () => {
    assert.equal(getBuyNowQuantityLimit(product), 5);
    assert.equal(getBuyNowQuantityLimit({ ...product, stock_quantity: 2 }), 2);
    assert.equal(isValidBuyNowQuantity(product, "3"), true);
    assert.equal(isValidBuyNowQuantity(product, "0"), false);
    assert.equal(isValidBuyNowQuantity(product, "6"), false);
    assert.equal(isValidBuyNowQuantity({ ...product, availability: "out_of_stock" }, 1), false);
    assert.equal(isValidBuyNowQuantity({ ...product, is_published: false }, 1), false);
});

test("Buy Now adds the selected quantity before navigating to Checkout", async () => {
    const calls = [];
    const lock = { current: false };
    await submitBuyNowOnce(lock, {
        product,
        quantity: "3",
        addToCart: async (productId, quantity) => {
            calls.push([productId, quantity]);
            return { success: true };
        },
        navigate: (path) => calls.push(path),
    });
    assert.deepEqual(calls, [[42, 3], "/checkout"]);
    assert.equal(lock.current, false);
});

test("Buy Now does not navigate when cart addition fails or quantity is unavailable", async () => {
    const navigation = [];
    await assert.rejects(submitBuyNowOnce({ current: false }, {
        product,
        quantity: 2,
        addToCart: async () => { throw new Error("Cart API unavailable"); },
        navigate: (path) => navigation.push(path),
    }), /Cart API unavailable/);
    assert.equal(await submitBuyNowOnce({ current: false }, {
        product: { ...product, availability: "out_of_stock" },
        quantity: 1,
        addToCart: async () => assert.fail("Unavailable product must not be added"),
        navigate: (path) => navigation.push(path),
    }), null);
    assert.deepEqual(navigation, []);
});

test("Buy Now ignores duplicate submissions while the first cart request is pending", async () => {
    const lock = { current: false };
    let resolveRequest;
    let additions = 0;
    const first = submitBuyNowOnce(lock, {
        product,
        quantity: 2,
        addToCart: () => {
            additions += 1;
            return new Promise((resolve) => { resolveRequest = resolve; });
        },
        navigate() {},
    });
    const second = await submitBuyNowOnce(lock, {
        product,
        quantity: 2,
        addToCart: async () => { additions += 1; return { success: true }; },
        navigate() {},
    });
    assert.equal(second, null);
    assert.equal(additions, 1);
    resolveRequest({ success: true });
    await first;
});

test("unauthenticated Buy Now return keeps the product route and selected quantity", () => {
    const returnLocation = getBuyNowReturnLocation({
        pathname: "/product/wooden-chair",
        search: "?campaign=spring",
        hash: "#details",
    }, 4);
    assert.equal(
        getSafeLoginDestination(returnLocation),
        "/product/wooden-chair?campaign=spring&quantity=4#details",
    );
});
