import { describe, test } from "node:test";
import assert from "node:assert/strict";

import { addToCartAndSyncWishlist } from "./cartWishlistSync.js";

describe("cart and wishlist synchronization", () => {
    test("successful cart addition removes the matching wishlist item ID", async () => {
        const calls = [];
        const result = await addToCartAndSyncWishlist({
            productId: 18,
            wishlistItemId: 73,
            availability: "in_stock",
            addToCart: async (...args) => { calls.push(["cart", ...args]); return { success: true }; },
            removeFromWishlist: async (itemId) => { calls.push(["wishlist", itemId]); return { success: true }; },
        });

        assert.deepEqual(calls, [["cart", 18, 1], ["wishlist", 73]]);
        assert.equal(result.wishlistRemoved, true);
        assert.equal(result.wishlistError, null);
    });

    test("failed cart addition preserves the wishlist item", async () => {
        let removeCalls = 0;
        await assert.rejects(addToCartAndSyncWishlist({
            productId: 18,
            wishlistItemId: 73,
            availability: "in_stock",
            addToCart: async () => { throw new Error("cart failed"); },
            removeFromWishlist: async () => { removeCalls += 1; },
        }), /cart failed/);
        assert.equal(removeCalls, 0);
    });

    test("reports wishlist removal failure after cart addition without retrying the cart", async () => {
        const cartResponse = { success: true };
        const result = await addToCartAndSyncWishlist({
            productId: 18,
            wishlistItemId: 73,
            availability: "in_stock",
            addToCart: async () => cartResponse,
            removeFromWishlist: async () => { throw new Error("wishlist failed"); },
        });

        assert.equal(result.cartResponse, cartResponse);
        assert.equal(result.wishlistRemoved, false);
        assert.match(result.wishlistError.message, /wishlist failed/);
    });

    test("does not remove anything when the product is not in the wishlist", async () => {
        let removeCalls = 0;
        const result = await addToCartAndSyncWishlist({
            productId: 18,
            wishlistItemId: null,
            availability: "in_stock",
            addToCart: async () => ({ success: true }),
            removeFromWishlist: async () => { removeCalls += 1; },
        });

        assert.equal(result.wishlistRemoved, false);
        assert.equal(removeCalls, 0);
    });

    test("rejects out-of-stock and unavailable products before calling the cart", async () => {
        let cartCalls = 0;
        for (const availability of ["out_of_stock", "unavailable"]) {
            await assert.rejects(addToCartAndSyncWishlist({
                productId: 18,
                wishlistItemId: 73,
                availability,
                addToCart: async () => { cartCalls += 1; },
                removeFromWishlist: async () => {},
            }), /not available/);
        }
        assert.equal(cartCalls, 0);
    });
});
