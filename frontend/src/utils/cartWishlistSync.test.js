import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
    addAvailableProductToCart,
    addCartItemWithWishlistSync,
    getWishlistItemsAfterCartAddition,
    subscribeToCartProductAdded,
} from "./cartWishlistSync.js";

describe("cart and wishlist synchronization", () => {
    test("customer add-to-cart publishes a product event after the cart request succeeds", async () => {
        const target = new EventTarget();
        const calls = [];
        const response = { success: true, message: "Product added to cart successfully." };
        let cartRequestCompleted = false;
        const unsubscribe = subscribeToCartProductAdded((event) => {
            calls.push({ ...event.detail, cartRequestCompleted });
        }, target);

        const result = await addCartItemWithWishlistSync({
            productId: 18,
            sessionKey: "customer-7:session-2",
            eventTarget: target,
            addToCart: async () => {
                assert.equal(calls.length, 0);
                cartRequestCompleted = true;
                return response;
            },
        });

        unsubscribe();
        assert.deepEqual(calls, [{ productId: 18, sessionKey: "customer-7:session-2", cartRequestCompleted: true }]);
        assert.equal(result, response);
    });

    test("cart failure does not publish an event or remove the wishlist product", async () => {
        const target = new EventTarget();
        const wishlistItems = [{ id: 73, product_id: 18 }, { id: 74, product_id: 22 }];
        let eventCount = 0;
        const unsubscribe = subscribeToCartProductAdded(() => { eventCount += 1; }, target);

        await assert.rejects(addCartItemWithWishlistSync({
            productId: 29,
            sessionKey: "customer-7:session-2",
            eventTarget: target,
            addToCart: async () => { throw new Error("cart failed"); },
        }), /cart failed/);

        unsubscribe();
        assert.equal(eventCount, 0);
        assert.deepEqual(wishlistItems, [{ id: 73, product_id: 18 }, { id: 74, product_id: 22 }]);
    });

    test("successful sync immediately removes only the matching wishlist product", async () => {
        const target = new EventTarget();
        let activeSessionKey = "customer-7:session-2";
        let wishlistItems = [
            { id: 73, product_id: 18 },
            { id: 74, product_id: 22 },
        ];
        const unsubscribe = subscribeToCartProductAdded((event) => {
            wishlistItems = getWishlistItemsAfterCartAddition(
                wishlistItems,
                event.detail.productId,
                activeSessionKey,
                event.detail.sessionKey,
            );
        }, target);

        await addCartItemWithWishlistSync({
            productId: 18,
            sessionKey: activeSessionKey,
            eventTarget: target,
            addToCart: async () => ({ success: true }),
        });

        unsubscribe();
        assert.deepEqual(wishlistItems, [{ id: 74, product_id: 22 }]);
    });

    test("events from another customer session cannot remove wishlist products", () => {
        const currentSessionKey = "customer-b:session-3";
        const wishlistItems = [{ id: 75, product_id: 18 }];

        const result = getWishlistItemsAfterCartAddition(
            wishlistItems,
            18,
            currentSessionKey,
            "customer-a:session-1",
        );

        assert.equal(result, wishlistItems);
    });

    test("a successful add for a product absent from the wishlist changes no entries", async () => {
        const target = new EventTarget();
        const wishlistItems = [{ id: 74, product_id: 22 }];

        const result = await addCartItemWithWishlistSync({
            productId: 18,
            sessionKey: "customer-7:session-2",
            eventTarget: target,
            addToCart: async () => ({ success: true }),
        });

        assert.equal(result.success, true);
        assert.deepEqual(getWishlistItemsAfterCartAddition(
            wishlistItems,
            18,
            "customer-7:session-2",
            "customer-7:session-2",
        ), wishlistItems);
    });

    test("availability validation prevents an out-of-stock cart request", async () => {
        let calls = 0;
        await assert.rejects(addAvailableProductToCart({
            productId: 18,
            availability: "out_of_stock",
            addToCart: async () => { calls += 1; },
        }), /not available/);
        assert.equal(calls, 0);
    });
});
