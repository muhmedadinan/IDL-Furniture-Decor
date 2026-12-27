const APP_ORIGIN = "https://idl-furniture.invalid";
const AUTH_PATHS = [
    "/login",
    "/admin/login",
    "/register",
    "/verify-otp",
    "/forgot-password",
    "/verify-reset-otp",
    "/reset-password",
];

export function getSafeLoginDestination(from) {
    const location = typeof from === "string"
        ? { pathname: from, search: "", hash: "" }
        : from;

    if (!location || typeof location.pathname !== "string") return "/";

    const { pathname, search = "", hash = "" } = location;
    const containsUnsafePathCharacters = [...pathname].some((character) => {
        const codePoint = character.charCodeAt(0);
        return character === "\\" || codePoint <= 0x1f || codePoint === 0x7f;
    });

    if (
        !pathname.startsWith("/")
        || pathname.startsWith("//")
        || containsUnsafePathCharacters
        || (search && (typeof search !== "string" || !search.startsWith("?")))
        || (hash && (typeof hash !== "string" || !hash.startsWith("#")))
    ) return "/";

    try {
        const destination = new URL(`${pathname}${search}${hash}`, APP_ORIGIN);
        if (destination.origin !== APP_ORIGIN) return "/";

        const normalizedPath = destination.pathname.replace(/\/+$/, "") || "/";
        const isAuthenticationPath = AUTH_PATHS.some((authPath) => (
            normalizedPath === authPath || normalizedPath.startsWith(`${authPath}/`)
        ));
        if (isAuthenticationPath) return "/";

        return `${destination.pathname}${destination.search}${destination.hash}`;
    } catch {
        return "/";
    }
}
