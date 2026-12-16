export const COD_MAX_TOTAL_PAISE = 1_000_000;

export function decimalToPaise(value) {
    if (typeof value !== "string" && typeof value !== "number") return null;
    const normalized = String(value).trim();
    if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) return null;
    const [whole, fraction = ""] = normalized.split(".");
    const paise = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
    return Number.isSafeInteger(paise) ? paise : null;
}

export function checkoutTotalPaise(subtotal, shipping) {
    const subtotalPaise = decimalToPaise(subtotal);
    const shippingPaise = decimalToPaise(shipping);
    return subtotalPaise === null || shippingPaise === null
        ? null
        : subtotalPaise + shippingPaise;
}

export function isCodEligible(totalPaise) {
    return Number.isSafeInteger(totalPaise) && totalPaise <= COD_MAX_TOTAL_PAISE;
}

export function checkoutCreationConfirmation(order) {
    return order?.payment_method === "cod"
        ? {
            title: "Order placed",
            message: "Your order has been placed.",
        }
        : {
            title: "Payment pending",
            message: "Your order is awaiting online payment. Payment has not been completed.",
        };
}

export function initialAddressId(addresses) {
    const selected = addresses.find((address) => address.is_default) || addresses[0];
    return selected ? String(selected.id) : "";
}

export async function submitCheckoutOnce(lock, operation) {
    if (lock.current) return null;
    lock.current = true;
    try {
        return await operation();
    } finally {
        lock.current = false;
    }
}

export function checkoutErrorMessage(error) {
    const data = error?.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error?.message
        || "We could not create your order. Please try again.";
}
