import axios from "axios";

// Create Axios instance
const api = axios.create({
    baseURL: import.meta.env.VITE_API_BASE_URL,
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
    sessionStorage.removeItem("access_token");
    sessionStorage.removeItem("refresh_token");
    sessionStorage.removeItem("user");

    if (window.location.pathname !== loginPath) {
        window.location.assign(loginPath);
    }
};

const isProtectedEndpointForRole = (url, role) => {
    if (!url) return false;

    if (role === "admin") {
        return url.startsWith("admin/") && !url.startsWith("admin/auth/login/");
    }

    if (role === "customer") {
        return [
            "accounts/change-password/",
            "accounts/profile/",
            "accounts/addresses/",
            "accounts/change-email/",
            "accounts/verify-email-change/",
        ].some((prefix) => url.startsWith(prefix));
    }

    return false;
};

// Prevent multiple simultaneous refresh requests
let refreshPromise = null;

// REQUEST INTERCEPTOR
// Automatically attach access token to API requests
api.interceptors.request.use(
    (config) => {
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
            originalRequest.url?.includes("token/refresh/")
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
            // Create one refresh request for concurrent failures
            if (!refreshPromise) {
                refreshPromise = axios
                    .post(
                        `${api.defaults.baseURL}token/refresh/`,
                        {
                            refresh: refreshToken,
                        }
                    )
                    .then((response) => {
                        const newAccessToken = response.data.access;

                        sessionStorage.setItem(
                            "access_token",
                            newAccessToken
                        );

                        return newAccessToken;
                    })
                    .finally(() => {
                        refreshPromise = null;
                    });
            }

            const newAccessToken = await refreshPromise;

            // Retry original request with the new access token
            originalRequest.headers.Authorization =
                `Bearer ${newAccessToken}`;

            return api(originalRequest);

        } catch (refreshError) {
            clearSessionAndRedirect();

            return Promise.reject(refreshError);
        }
    }
);

export default api;
