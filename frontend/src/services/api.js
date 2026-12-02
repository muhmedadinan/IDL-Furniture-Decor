import axios from "axios";

// Create Axios instance
const api = axios.create({
    baseURL: import.meta.env.VITE_API_BASE_URL,
    headers: {
        "Content-Type": "application/json",
    },
});

// Prevent multiple simultaneous refresh requests
let refreshPromise = null;

// REQUEST INTERCEPTOR
// Automatically attach access token to API requests
api.interceptors.request.use(
    (config) => {
        const accessToken = sessionStorage.getItem("access_token");

        if (accessToken) {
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
            error.response?.status !== 401 ||
            !originalRequest ||
            originalRequest._retry ||
            originalRequest.url?.includes("token/refresh/")
        ) {
            return Promise.reject(error);
        }

        const refreshToken = sessionStorage.getItem("refresh_token");

        if (!refreshToken) {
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
            // Refresh failed: clear authentication data
            sessionStorage.removeItem("access_token");
            sessionStorage.removeItem("refresh_token");
            sessionStorage.removeItem("user");

            if (window.location.pathname !== "/login") {
                window.location.assign("/login");
            }

            return Promise.reject(refreshError);
        }
    }
);

export default api;