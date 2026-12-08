export async function addToCartAndSyncWishlist({
    productId,
    wishlistItemId,
    availability,
    addToCart,
    removeFromWishlist,
}) {
    if (availability !== "in_stock") {
        throw new Error("This product is not available to add to your cart.");
    }

    const cartResponse = await addToCart(productId, 1);
    if (!cartResponse) throw new Error("The cart could not be updated. Please try again.");

    if (wishlistItemId === null || wishlistItemId === undefined) {
        return { cartResponse, wishlistRemoved: false, wishlistError: null };
    }

    try {
        const removalResponse = await removeFromWishlist(wishlistItemId);
        if (!removalResponse?.success) {
            throw new Error(removalResponse?.message || "Wishlist removal was not confirmed.");
        }
        return { cartResponse, wishlistRemoved: true, wishlistError: null };
    } catch (wishlistError) {
        return { cartResponse, wishlistRemoved: false, wishlistError };
    }
}
