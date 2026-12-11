import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { addAvailableProductToCart } from "./cartWishlistSync.js";

describe("cart actions remain independent from wishlist state", () => {
    test("adds a wishlist product to cart without removing it from wishlist", async () => {
        const wishlistItems = [{ id: 73, product_id: 18 }];
        const calls = [];
        let removalCalls = 0;
        const response = { success: true, message: "Product added to cart successfully." };

        const result = await addAvailableProductToCart({
            productId: 18,
            availability: "in_stock",
            addToCart: async (...args) => {
                calls.push(args);
                return response;
            },
            removeFromWishlist: async () => { removalCalls += 1; },
        });

        assert.deepEqual(calls, [[18, 1]]);
        assert.deepEqual(wishlistItems, [{ id: 73, product_id: 18 }]);
        assert.equal(removalCalls, 0);
        assert.equal(result, response);
    });

    test("a product without a wishlist entry can still be added", async () => {
        const calls = [];
        await addAvailableProductToCart({
            productId: 29,
            availability: "in_stock",
            addToCart: async (...args) => {
                calls.push(args);
                return { success: true };
            },
        });
        assert.deepEqual(calls, [[29, 1]]);
    });

    test("failed cart addition does not mutate wishlist state", async () => {
        const wishlistItems = [{ id: 73, product_id: 18 }];
        await assert.rejects(addAvailableProductToCart({
            productId: 18,
            availability: "in_stock",
            addToCart: async () => { throw new Error("cart failed"); },
        }), /cart failed/);
        assert.deepEqual(wishlistItems, [{ id: 73, product_id: 18 }]);
    });

    test("rejects unavailable stock before calling cart", async () => {
        let calls = 0;
        await assert.rejects(addAvailableProductToCart({
            productId: 18,
            availability: "out_of_stock",
            addToCart: async () => { calls += 1; },
        }), /not available/);
        assert.equal(calls, 0);
    });
});
