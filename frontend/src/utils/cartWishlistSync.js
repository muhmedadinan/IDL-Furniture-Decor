export const CART_PRODUCT_ADDED_EVENT = "idl:cart-product-added";

export function dispatchCartProductAdded(productId, sessionKey, target = globalThis.window) {
    if (
        !target?.dispatchEvent
        || !sessionKey
        || !Number.isSafeInteger(Number(productId))
        || Number(productId) < 1
    ) return false;

    target.dispatchEvent(new CustomEvent(CART_PRODUCT_ADDED_EVENT, {
        detail: { productId: Number(productId), sessionKey },
    }));
    return true;
}

export function subscribeToCartProductAdded(handler, target = globalThis.window) {
    if (!target?.addEventListener || typeof handler !== "function") return () => {};
    target.addEventListener(CART_PRODUCT_ADDED_EVENT, handler);
    return () => target.removeEventListener(CART_PRODUCT_ADDED_EVENT, handler);
}

export function removeCartedProductFromWishlist(items, productId) {
    const normalizedProductId = Number(productId);
    if (!Array.isArray(items) || !Number.isSafeInteger(normalizedProductId)) return items || [];
    return items.filter((item) => Number(item.product_id) !== normalizedProductId);
}

export function getWishlistItemsAfterCartAddition(
    items,
    productId,
    currentSessionKey,
    eventSessionKey,
) {
    if (!currentSessionKey || currentSessionKey !== eventSessionKey) return items;
    return removeCartedProductFromWishlist(items, productId);
}

export async function addCartItemWithWishlistSync({
    productId,
    sessionKey,
    addToCart,
    eventTarget,
}) {
    const response = await addToCart();
    if (response) dispatchCartProductAdded(productId, sessionKey, eventTarget);
    return response;
}

export async function addAvailableProductToCart({
    productId,
    availability,
    quantity = 1,
    addToCart,
}) {
    if (availability !== "in_stock") {
        throw new Error("This product is not available to add to your cart.");
    }
    if (
        (typeof quantity === "string" && !/^\d+$/.test(quantity))
        || !Number.isSafeInteger(Number(quantity))
        || Number(quantity) < 1
        || Number(quantity) > 99
    ) {
        throw new Error("Choose a valid product quantity.");
    }

    const cartResponse = await addToCart(productId, Number(quantity));
    if (!cartResponse) throw new Error("The cart could not be updated. Please try again.");
    return cartResponse;
}
