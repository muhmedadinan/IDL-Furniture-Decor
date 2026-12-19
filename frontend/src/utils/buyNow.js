import { getProductQuantityLimit } from "./productQuantityLimit.js";
import { addAvailableProductToCart } from "./cartWishlistSync.js";

export function getBuyNowQuantityLimit(product) {
    const availableStock = Number(product?.stock_quantity);
    if (
        product?.availability !== "in_stock"
        || product?.is_active === false
        || product?.is_published === false
        || product?.is_deleted === true
        || product?.category?.is_active === false
        || !Number.isSafeInteger(availableStock)
        || availableStock < 1
    ) return 0;

    return Math.min(
        availableStock,
        getProductQuantityLimit(product.maximum_quantity_per_customer),
    );
}

export function isValidBuyNowQuantity(product, quantity) {
    if (typeof quantity === "string" && !/^\d+$/.test(quantity)) return false;
    const normalizedQuantity = Number(quantity);
    const limit = getBuyNowQuantityLimit(product);
    return Number.isSafeInteger(normalizedQuantity)
        && normalizedQuantity >= 1
        && normalizedQuantity <= limit;
}

export function getBuyNowReturnLocation(location, quantity) {
    const search = new URLSearchParams(location?.search || "");
    search.set("quantity", String(quantity));
    return {
        pathname: location?.pathname || "/shop",
        search: `?${search.toString()}`,
        hash: location?.hash || "",
    };
}

export async function submitBuyNowOnce(lock, {
    product,
    quantity,
    addToCart,
    navigate,
}) {
    if (lock.current || !isValidBuyNowQuantity(product, quantity)) return null;

    lock.current = true;
    try {
        const response = await addAvailableProductToCart({
            productId: product.id,
            availability: product.availability,
            quantity: Number(quantity),
            addToCart,
        });
        navigate("/checkout");
        return response;
    } finally {
        lock.current = false;
    }
}
