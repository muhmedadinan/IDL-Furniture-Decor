export function toggleWishlistItem({ savedItem, productId, addItem, removeItem }) {
    return savedItem ? removeItem(savedItem.id) : addItem(productId);
}
