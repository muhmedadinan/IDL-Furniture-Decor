export async function removeWishlistItemWithSuccessMessage(itemId, removeItem) {
    const response = await removeItem(itemId);
    if (!response?.success) {
        throw new Error(response?.message || "Wishlist removal was not confirmed.");
    }
    return response.message || "Removed from your wishlist.";
}
