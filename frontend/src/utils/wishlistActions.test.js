import assert from "node:assert/strict";
import { test } from "node:test";

import { removeWishlistItemWithSuccessMessage } from "./wishlistActions.js";

test("explicit wishlist removal returns success feedback only after API success", async () => {
    let removedId;
    const message = await removeWishlistItemWithSuccessMessage(73, async (itemId) => {
        removedId = itemId;
        return { success: true, message: "Saved item removed." };
    });

    assert.equal(removedId, 73);
    assert.equal(message, "Saved item removed.");
});

test("explicit wishlist removal has a fallback success message", async () => {
    const message = await removeWishlistItemWithSuccessMessage(73, async () => ({ success: true }));
    assert.equal(message, "Removed from your wishlist.");
});

test("failed wishlist removal never returns success feedback", async () => {
    await assert.rejects(removeWishlistItemWithSuccessMessage(73, async () => {
        throw new Error("network unavailable");
    }), /network unavailable/);

    await assert.rejects(removeWishlistItemWithSuccessMessage(73, async () => ({
        success: false,
        message: "Removal failed.",
    })), /Removal failed/);
});
