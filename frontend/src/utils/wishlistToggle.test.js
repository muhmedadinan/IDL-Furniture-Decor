import assert from "node:assert/strict";
import { test } from "node:test";

import { toggleWishlistItem } from "./wishlistToggle.js";

test("unsaved wishlist toggle adds the product ID", async () => {
    const calls = [];
    await toggleWishlistItem({
        savedItem: null,
        productId: 42,
        addItem: async (id) => { calls.push(["add", id]); return { success: true }; },
        removeItem: async (id) => { calls.push(["remove", id]); },
    });
    assert.deepEqual(calls, [["add", 42]]);
});

test("saved wishlist toggle removes the wishlist entry ID", async () => {
    const calls = [];
    await toggleWishlistItem({
        savedItem: { id: 73, product_id: 42 },
        productId: 42,
        addItem: async (id) => { calls.push(["add", id]); },
        removeItem: async (id) => { calls.push(["remove", id]); return { success: true }; },
    });
    assert.deepEqual(calls, [["remove", 73]]);
});
