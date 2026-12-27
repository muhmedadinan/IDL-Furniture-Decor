export const MAX_CART_ITEM_QUANTITY = 99;

export function getProductQuantityLimit(value) {
    const configuredLimit = Number(value);
    if (!Number.isInteger(configuredLimit)) return MAX_CART_ITEM_QUANTITY;
    return Math.max(1, Math.min(MAX_CART_ITEM_QUANTITY, configuredLimit));
}

export function isValidProductQuantityLimit(value) {
    return /^\d+$/.test(String(value))
        && Number(value) >= 1
        && Number(value) <= MAX_CART_ITEM_QUANTITY;
}

export function getQuantityAfterDecrease(currentQuantity, productLimit) {
    if (currentQuantity > productLimit) return productLimit;
    return Math.max(1, currentQuantity - 1);
}
