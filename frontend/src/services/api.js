import axios from "axios";
import {
    getAuthSessionVersion,
    markAuthSessionChanged,
    refreshAccessTokenOnce,
} from "./authSession.js";

// Create Axios instance
const api = axios.create({
    baseURL: import.meta.env?.VITE_API_BASE_URL,
    headers: {
        "Content-Type": "application/json",
    },
});

const getStoredRole = () => {
    try {
        return JSON.parse(sessionStorage.getItem("user") || "null")?.role;
    } catch {
        return null;
    }
};

const loginPathForRole = (role) => (
    role === "admin" || window.location.pathname.startsWith("/admin")
        ? "/admin/login"
        : "/login"
);

const clearSessionAndRedirect = () => {
    const loginPath = loginPathForRole(getStoredRole());
    if (!sessionStorage.getItem("access_token") && !sessionStorage.getItem("refresh_token")) {
        return;
    }
    markAuthSessionChanged();
    sessionStorage.removeItem("access_token");
    sessionStorage.removeItem("refresh_token");
    sessionStorage.removeItem("user");
    sessionStorage.setItem("auth_expired_message", "Your session is no longer valid. Please sign in again.");

    if (window.location.pathname !== loginPath) {
        window.location.assign(loginPath);
    }
};

const normalizedEndpoint = (url) => {
    if (!url) return "";
    const configuredBaseURL = api.defaults.baseURL || window.location.origin;
    try {
        const base = new URL(`${configuredBaseURL.replace(/\/+$/, "")}/`);
        const resolved = new URL(url, base);
        if (resolved.origin !== base.origin) return "";
        const basePath = base.pathname.replace(/\/+$/, "");
        const requestPath = resolved.pathname;
        return requestPath.startsWith(`${basePath}/`)
            ? requestPath.slice(basePath.length + 1)
            : requestPath.replace(/^\/+/, "");
    } catch {
        return "";
    }
};

const tokenRefreshURL = () => {
    const configuredBaseURL = api.defaults.baseURL || window.location.origin;
    return new URL(
        "token/refresh/",
        `${configuredBaseURL.replace(/\/+$/, "")}/`,
    ).href;
};

const isRefreshableEndpoint = (url, role) => {
    const endpoint = normalizedEndpoint(url);
    if (role === "admin") {
        return endpoint.startsWith("admin/") && !endpoint.startsWith("admin/auth/login/");
    }
    if (role !== "customer") return false;
    if (endpoint.startsWith("cart/") || endpoint.startsWith("wishlist/") || endpoint.startsWith("wallet/") || endpoint.startsWith("coupons/")) return true;
    if (endpoint.startsWith("orders/") || endpoint.startsWith("commerce/")) return true;
    if (!endpoint.startsWith("accounts/")) return false;

    const publicEndpoints = [
        "accounts/register/",
        "accounts/verify-otp/",
        "accounts/resend-otp/",
        "accounts/login/",
        "accounts/google-auth/",
        "accounts/forgot-password/",
        "accounts/verify-reset-otp/",
        "accounts/reset-password/",
    ];
    return !publicEndpoints.some((prefix) => endpoint.startsWith(prefix));
};

const isProtectedEndpointForRole = (url, role) => {
    const endpoint = normalizedEndpoint(url);
    if (!endpoint) return false;

    if (role === "admin") {
        return endpoint.startsWith("admin/") && !endpoint.startsWith("admin/auth/login/");
    }

    if (role === "customer") {
        if (endpoint.startsWith("cart/") || endpoint.startsWith("wishlist/") || endpoint.startsWith("wallet/") || endpoint.startsWith("coupons/")) return true;
        if (endpoint.startsWith("orders/") || endpoint.startsWith("commerce/")) return true;
        return [
            "accounts/change-password/",
            "accounts/profile/",
            "accounts/addresses/",
            "accounts/change-email/",
            "accounts/verify-email-change/",
            "accounts/google-link/",
        ].some((prefix) => endpoint.startsWith(prefix));
    }

    return false;
};

// REQUEST INTERCEPTOR
// Automatically attach access token to API requests
api.interceptors.request.use(
    (config) => {
        config.authSessionVersion = getAuthSessionVersion();
        const accessToken = sessionStorage.getItem("access_token");

        if (accessToken && !config.skipAuth) {
            config.headers.Authorization = `Bearer ${accessToken}`;
        }

        return config;
    },
    (error) => Promise.reject(error)
);

// RESPONSE INTERCEPTOR
// Automatically refresh expired access tokens
api.interceptors.response.use(
    (response) => response,

    async (error) => {
        const originalRequest = error.config;

        if (
            originalRequest &&
            originalRequest.authSessionVersion !== getAuthSessionVersion()
        ) {
            return Promise.reject(error);
        }

        // Handle only 401 responses
        if (
            error.response?.status === 403 &&
            originalRequest &&
            isProtectedEndpointForRole(originalRequest.url, getStoredRole())
        ) {
            clearSessionAndRedirect();
            return Promise.reject(error);
        }

        if (
            error.response?.status !== 401 ||
            !originalRequest ||
            originalRequest.skipAuth ||
            originalRequest._retry ||
            originalRequest.url?.includes("token/refresh/") ||
            !isRefreshableEndpoint(originalRequest.url, getStoredRole())
        ) {
            return Promise.reject(error);
        }

        const refreshToken = sessionStorage.getItem("refresh_token");

        if (!refreshToken) {
            clearSessionAndRedirect();
            return Promise.reject(error);
        }

        originalRequest._retry = true;

        try {
            const failedAuthorization = originalRequest.headers?.Authorization;
            const currentAccessToken = sessionStorage.getItem("access_token");
            let newAccessToken;

            if (
                currentAccessToken &&
                failedAuthorization !== `Bearer ${currentAccessToken}`
            ) {
                // Another request already refreshed the token while this response was in flight.
                newAccessToken = currentAccessToken;
            } else {
                newAccessToken = await refreshAccessTokenOnce(refreshToken, async () => {
                    const response = await axios.post(
                        tokenRefreshURL(),
                        { refresh: refreshToken },
                    );
                    return response.data;
                });
            }

            // Retry original request with the new access token
            originalRequest.headers = originalRequest.headers || {};
            originalRequest.headers.Authorization = `Bearer ${newAccessToken}`;

            return api(originalRequest);

        } catch (refreshError) {
            if (refreshError.code !== "AUTH_SESSION_CHANGED") {
                clearSessionAndRedirect();
            }

            return Promise.reject(refreshError);
        }
    }
);

export default api;
