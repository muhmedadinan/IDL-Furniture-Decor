import { getProductQuantityLimit } from "./productQuantityLimit.js";
import { addAvailableProductToCart } from "./cartWishlistSync.js";

const BUY_NOW_STORAGE_PREFIX = "idl.checkout.buy-now.v1";

const getBuyNowStorageKey = () => {
    try {
        const user = JSON.parse(globalThis.sessionStorage?.getItem("user") || "null");
        const scope = user?.id === undefined || user?.id === null ? "anonymous" : String(user.id);
        return `${BUY_NOW_STORAGE_PREFIX}:${scope}`;
    } catch {
        return `${BUY_NOW_STORAGE_PREFIX}:anonymous`;
    }
};

export function saveBuyNowSelection(selection) {
    const productId = Number(selection?.productId);
    const quantity = Number(selection?.quantity);
    const slug = typeof selection?.slug === "string" ? selection.slug.trim() : "";
    if (!Number.isSafeInteger(productId) || productId <= 0 || !Number.isSafeInteger(quantity) || quantity <= 0 || !slug) {
        throw new Error("Select a valid product and quantity for Buy Now.");
    }
    const payload = {
        productId,
        slug,
        quantity,
        name: typeof selection?.name === "string" ? selection.name : "",
    };
    try {
        globalThis.sessionStorage?.setItem(getBuyNowStorageKey(), JSON.stringify(payload));
    } catch {
        throw new Error("Unable to store your Buy Now selection. Please enable browser storage and retry.");
    }
    return payload;
}

export function getBuyNowSelection() {
    try {
        const raw = globalThis.sessionStorage?.getItem(getBuyNowStorageKey());
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        const productId = Number(parsed?.productId);
        const quantity = Number(parsed?.quantity);
        const slug = typeof parsed?.slug === "string" ? parsed.slug.trim() : "";
        if (!Number.isSafeInteger(productId) || productId <= 0 || !Number.isSafeInteger(quantity) || quantity <= 0 || !slug) {
            return null;
        }
        return { productId, slug, quantity, name: typeof parsed?.name === "string" ? parsed.name : "" };
    } catch {
        return null;
    }
}

export function clearBuyNowSelection() {
    try {
        globalThis.sessionStorage?.removeItem(getBuyNowStorageKey());
    } catch {
        // Ignore storage errors.
    }
}

export async function startBuyNowCheckout(lock, {
    product,
    quantity,
    navigate,
}) {
    if (lock.current || !isValidBuyNowQuantity(product, quantity)) return null;

    lock.current = true;
    try {
        const selection = saveBuyNowSelection({
            productId: product.id,
            slug: product.slug,
            name: product.name,
            quantity: Number(quantity),
        });
        navigate("/checkout?mode=buy-now");
        return selection;
    } finally {
        lock.current = false;
    }
}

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
