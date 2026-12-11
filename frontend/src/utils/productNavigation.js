import { getSafeLoginDestination } from "./loginRedirect.js";

const APP_ORIGIN = "https://idl-furniture.invalid";
const RETURN_PATHS = new Set(["/shop", "/wishlist", "/cart"]);

export function getProductDetailsNavigationState(location) {
    return {
        returnTo: {
            pathname: location?.pathname || "/shop",
            search: location?.search || "",
            hash: location?.hash || "",
        },
    };
}

export function getProductReturnDestination(returnTo) {
    const safeDestination = getSafeLoginDestination(returnTo);
    if (safeDestination === "/") return "/shop";

    try {
        const parsed = new URL(safeDestination, APP_ORIGIN);
        if (parsed.origin !== APP_ORIGIN || !RETURN_PATHS.has(parsed.pathname.replace(/\/$/, "") || "/")) {
            return "/shop";
        }
        return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    } catch {
        return "/shop";
    }
}

export function getProductReturnLabel(destination) {
    const pathname = new URL(destination, APP_ORIGIN).pathname.replace(/\/$/, "") || "/";
    if (pathname === "/wishlist") return "Back to Wishlist";
    if (pathname === "/cart") return "Back to Cart";
    return "Back to Shop";
}
