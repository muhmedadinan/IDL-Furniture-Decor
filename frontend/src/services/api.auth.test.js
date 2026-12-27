import assert from "node:assert/strict";
import { afterEach, before, describe, test } from "node:test";
import axios from "axios";

const storage = () => {
    const values = new Map();
    return {
        getItem: (key) => values.get(key) ?? null,
        setItem: (key, value) => values.set(key, String(value)),
        removeItem: (key) => values.delete(key),
    };
};

globalThis.sessionStorage = storage();
globalThis.window = {
    location: {
        pathname: "/profile",
        origin: "http://frontend.test",
        assignedPath: null,
        assign(path) { this.assignedPath = path; },
    },
};

const { default: api } = await import("./api.js");
const { validateApiBaseUrl } = await import("../../vite.config.js");
const originalAxiosPost = axios.post;

const unauthorized = (config) => {
    const response = {
        status: 401,
        statusText: "Unauthorized",
        headers: {},
        config,
        data: { detail: "Token is invalid or expired." },
    };
    return new axios.AxiosError("Unauthorized", "ERR_BAD_REQUEST", config, null, response);
};

const setCustomerSession = () => {
    sessionStorage.setItem("access_token", "expired-access");
    sessionStorage.setItem("refresh_token", "valid-refresh");
    sessionStorage.setItem("user", JSON.stringify({ role: "customer" }));
};

afterEach(() => {
    api.defaults.adapter = undefined;
    axios.post = originalAxiosPost;
    globalThis.sessionStorage = storage();
    window.location.pathname = "/profile";
    window.location.assignedPath = null;
});

before(() => {
    // Deliberately omit a trailing slash to cover the project's configured base URL form.
    api.defaults.baseURL = "http://api.test/api";
});

describe("shared API JWT refresh", () => {
    test("attaches access token, refreshes once for concurrent 401s, and retries requests", async () => {
        setCustomerSession();
        const axiosCalls = [];
        const seenAuthorization = [];
        axios.post = async (url, body) => {
            axiosCalls.push({ url, body });
            await new Promise((resolve) => setTimeout(resolve, 10));
            return { data: { access: "fresh-access", refresh: "rotated-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            const authorization = config.headers.get("Authorization");
            seenAuthorization.push(authorization);
            if (authorization === "Bearer expired-access") throw unauthorized(config);
            return { status: 200, statusText: "OK", headers: {}, config, data: { ok: true } };
        };

        const [first, second] = await Promise.all([
            api.get("accounts/profile/"),
            api.get("accounts/addresses/"),
        ]);

        assert.equal(first.data.ok, true);
        assert.equal(second.data.ok, true);
        assert.equal(axiosCalls.length, 1);
        assert.equal(axiosCalls[0].url, "http://api.test/api/token/refresh/");
        assert.equal(axiosCalls[0].body.refresh, "valid-refresh");
        assert.ok(seenAuthorization.includes("Bearer expired-access"));
        assert.ok(seenAuthorization.includes("Bearer fresh-access"));
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-refresh");
    });

    test("does not refresh a permission-denied response", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        axios.post = async () => { refreshCalls += 1; throw new Error("must not refresh"); };
        api.defaults.adapter = async (config) => {
            const response = {
                status: 403,
                statusText: "Forbidden",
                headers: {},
                config,
                data: { detail: "Forbidden" },
            };
            throw new axios.AxiosError("Forbidden", "ERR_BAD_REQUEST", config, null, response);
        };

        await assert.rejects(api.get("accounts/profile/"));
        assert.equal(refreshCalls, 0);
        assert.equal(window.location.assignedPath, "/login");
    });

    test("admin requests refresh through the shared interceptor without changing the role", async () => {
        sessionStorage.setItem("access_token", "expired-admin-access");
        sessionStorage.setItem("refresh_token", "admin-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "admin" }));
        let refreshCalls = 0;
        axios.post = async (url) => {
            refreshCalls += 1;
            assert.equal(url, "http://api.test/api/token/refresh/");
            return { data: { access: "fresh-admin-access", refresh: "rotated-admin-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            if (config.headers.get("Authorization") === "Bearer expired-admin-access") {
                throw unauthorized(config);
            }
            return { status: 200, statusText: "OK", headers: {}, config, data: { ok: true } };
        };

        const response = await api.get("admin/products/");
        assert.equal(response.data.ok, true);
        assert.equal(refreshCalls, 1);
        assert.equal(sessionStorage.getItem("user"), JSON.stringify({ role: "admin" }));
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-admin-refresh");
    });

    test("customer cart requests refresh and retry through the existing shared flow", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        const seenAuthorization = [];
        axios.post = async (url, body) => {
            refreshCalls += 1;
            assert.equal(url, "http://api.test/api/token/refresh/");
            assert.equal(body.refresh, "valid-refresh");
            return { data: { access: "fresh-cart-access", refresh: "rotated-cart-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            const authorization = config.headers.get("Authorization");
            seenAuthorization.push(authorization);
            if (authorization === "Bearer expired-access") throw unauthorized(config);
            return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
        };

        const response = await api.get("cart/");

        assert.equal(response.data.success, true);
        assert.equal(refreshCalls, 1);
        assert.ok(seenAuthorization.includes("Bearer expired-access"));
        assert.ok(seenAuthorization.includes("Bearer fresh-cart-access"));
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-cart-refresh");
    });

    test("customer wishlist requests refresh and retry through the existing shared flow", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        const seenAuthorization = [];
        axios.post = async () => {
            refreshCalls += 1;
            return { data: { access: "fresh-wishlist-access", refresh: "rotated-wishlist-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            const authorization = config.headers.get("Authorization");
            seenAuthorization.push(authorization);
            if (authorization === "Bearer expired-access") throw unauthorized(config);
            return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
        };

        const response = await api.get("wishlist/");

        assert.equal(response.data.success, true);
        assert.equal(refreshCalls, 1);
        assert.ok(seenAuthorization.includes("Bearer expired-access"));
        assert.ok(seenAuthorization.includes("Bearer fresh-wishlist-access"));
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-wishlist-refresh");
    });

    test("customer Wallet requests refresh and retry through the shared flow", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        const seenAuthorization = [];
        axios.post = async () => {
            refreshCalls += 1;
            return { data: { access: "fresh-wallet-access", refresh: "rotated-wallet-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            const authorization = config.headers.get("Authorization");
            seenAuthorization.push(authorization);
            if (authorization === "Bearer expired-access") throw unauthorized(config);
            return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
        };

        const response = await api.get("wallet/");

        assert.equal(response.data.success, true);
        assert.equal(refreshCalls, 1);
        assert.ok(seenAuthorization.includes("Bearer expired-access"));
        assert.ok(seenAuthorization.includes("Bearer fresh-wallet-access"));
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-wallet-refresh");
    });

    test("customer checkout and order requests refresh through the shared flow", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        const paths = [];
        axios.post = async () => {
            refreshCalls += 1;
            return { data: { access: "fresh-checkout-access", refresh: "rotated-checkout-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            paths.push(config.url);
            if (config.headers.get("Authorization") === "Bearer expired-access") throw unauthorized(config);
            return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
        };

        await api.get("commerce/shipping/");
        sessionStorage.setItem("access_token", "expired-access");
        await api.post("orders/", { delivery_address_id: 3, payment_method: "cod" });

        assert.deepEqual(paths, ["commerce/shipping/", "commerce/shipping/", "orders/", "orders/"]);
        assert.equal(refreshCalls, 2);
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-checkout-refresh");
    });

    test("admin sessions do not use customer refresh handling for cart requests", async () => {
        sessionStorage.setItem("access_token", "admin-access");
        sessionStorage.setItem("refresh_token", "admin-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "admin" }));
        let refreshCalls = 0;
        axios.post = async () => { refreshCalls += 1; throw new Error("must not refresh"); };
        api.defaults.adapter = async (config) => { throw unauthorized(config); };

        await assert.rejects(api.get("cart/"));

        assert.equal(refreshCalls, 0);
        assert.equal(sessionStorage.getItem("user"), JSON.stringify({ role: "admin" }));
        assert.equal(sessionStorage.getItem("refresh_token"), "admin-refresh");
    });

    test("admin sessions do not use customer refresh handling for wishlist requests", async () => {
        sessionStorage.setItem("access_token", "admin-access");
        sessionStorage.setItem("refresh_token", "admin-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "admin" }));
        let refreshCalls = 0;
        axios.post = async () => { refreshCalls += 1; throw new Error("must not refresh"); };
        api.defaults.adapter = async (config) => { throw unauthorized(config); };

        await assert.rejects(api.get("wishlist/"));

        assert.equal(refreshCalls, 0);
        assert.equal(sessionStorage.getItem("user"), JSON.stringify({ role: "admin" }));
        assert.equal(sessionStorage.getItem("refresh_token"), "admin-refresh");
    });

    test("failed refresh clears the session and redirects to the role-specific login", async () => {
        setCustomerSession();
        axios.post = async () => { throw new Error("refresh rejected"); };
        api.defaults.adapter = async (config) => { throw unauthorized(config); };

        await assert.rejects(api.get("accounts/profile/"));
        assert.equal(sessionStorage.getItem("access_token"), null);
        assert.equal(sessionStorage.getItem("refresh_token"), null);
        assert.equal(sessionStorage.getItem("auth_expired_message"), "Your session is no longer valid. Please sign in again.");
        assert.equal(window.location.assignedPath, "/login");
    });

    test("customer coupon preview succeeds with a valid access token without refreshing", async () => {
        sessionStorage.setItem("access_token", "valid-access");
        sessionStorage.setItem("refresh_token", "valid-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "customer" }));
        let refreshCalls = 0;
        let seenAuthorization;
        axios.post = async () => { refreshCalls += 1; throw new Error("must not refresh"); };
        api.defaults.adapter = async (config) => {
            seenAuthorization = config.headers.get("Authorization");
            return {
                status: 200,
                statusText: "OK",
                headers: {},
                config,
                data: { success: true, coupon: { code: "SAVE10", discount_amount: "500.00" } },
            };
        };

        const response = await api.post("coupons/preview/", { coupon_code: "SAVE10" });

        assert.equal(response.data.success, true);
        assert.equal(seenAuthorization, "Bearer valid-access");
        assert.equal(refreshCalls, 0);
    });

    test("customer coupon preview refreshes an expired access token and retries once", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        const seenAuthorization = [];
        axios.post = async (url, body) => {
            refreshCalls += 1;
            assert.equal(url, "http://api.test/api/token/refresh/");
            assert.equal(body.refresh, "valid-refresh");
            return { data: { access: "fresh-coupon-access", refresh: "rotated-coupon-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            const authorization = config.headers.get("Authorization");
            seenAuthorization.push(authorization);
            if (authorization === "Bearer expired-access") throw unauthorized(config);
            return {
                status: 200,
                statusText: "OK",
                headers: {},
                config,
                data: { success: true, coupon: { code: "SAVE10", discount_amount: "500.00" } },
            };
        };

        const response = await api.post("coupons/preview/", { coupon_code: "SAVE10" });

        assert.equal(response.data.success, true);
        assert.equal(refreshCalls, 1);
        assert.deepEqual(seenAuthorization, ["Bearer expired-access", "Bearer fresh-coupon-access"]);
        assert.equal(sessionStorage.getItem("refresh_token"), "rotated-coupon-refresh");
    });

    test("customer coupon preview refresh failure clears the session and redirects to login", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        axios.post = async () => {
            refreshCalls += 1;
            throw new Error("refresh rejected");
        };
        api.defaults.adapter = async (config) => { throw unauthorized(config); };

        await assert.rejects(api.post("coupons/preview/", { coupon_code: "SAVE10" }));

        assert.equal(refreshCalls, 1);
        assert.equal(sessionStorage.getItem("access_token"), null);
        assert.equal(sessionStorage.getItem("refresh_token"), null);
        assert.equal(window.location.assignedPath, "/login");
    });

    test("customer coupon preview does not refresh a genuine 403 response and redirects to login", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        axios.post = async () => { refreshCalls += 1; throw new Error("must not refresh"); };
        api.defaults.adapter = async (config) => {
            const response = {
                status: 403,
                statusText: "Forbidden",
                headers: {},
                config,
                data: { detail: "Forbidden" },
            };
            throw new axios.AxiosError("Forbidden", "ERR_BAD_REQUEST", config, null, response);
        };

        await assert.rejects(api.post("coupons/preview/", { coupon_code: "SAVE10" }));

        assert.equal(refreshCalls, 0);
        assert.equal(window.location.assignedPath, "/login");
    });

    test("customer coupon preview does not retry indefinitely when the retried request still returns 401", async () => {
        setCustomerSession();
        let refreshCalls = 0;
        let requestCalls = 0;
        axios.post = async () => {
            refreshCalls += 1;
            return { data: { access: "still-rejected-access", refresh: "rotated-refresh" } };
        };
        api.defaults.adapter = async (config) => {
            requestCalls += 1;
            throw unauthorized(config);
        };

        await assert.rejects(api.post("coupons/preview/", { coupon_code: "SAVE10" }));

        assert.equal(refreshCalls, 1);
        assert.equal(requestCalls, 2);
    });
});

describe("VITE_API_BASE_URL build validation", () => {
    test("rejects missing or empty values in production without leaking values", () => {
        for (const value of [undefined, "", "   "]) {
            assert.throws(
                () => validateApiBaseUrl(value, { mode: "production" }),
                /VITE_API_BASE_URL must be configured for production builds\./,
            );
        }
    });

    test("rejects malformed URLs and credentials/query/fragment without echoing input", () => {
        const secretUrl = "https://user:do-not-leak@api.example.com/api";
        assert.throws(
            () => validateApiBaseUrl("not-a-valid-url", { mode: "production" }),
            (error) => /valid absolute URL/.test(error.message) && !error.message.includes("not-a-valid-url"),
        );
        assert.throws(
            () => validateApiBaseUrl(secretUrl, { mode: "production" }),
            (error) => /credentials, query parameters, or fragments/.test(error.message) && !error.message.includes("do-not-leak"),
        );
    });

    test("rejects HTTP in production and accepts HTTPS", () => {
        assert.throws(
            () => validateApiBaseUrl("http://api.example.com/api", { mode: "production" }),
            (error) => /must use HTTPS/.test(error.message) && !error.message.includes("api.example.com"),
        );
        assert.throws(
            () => validateApiBaseUrl("http://127.0.0.1:8000/api", { mode: "production" }),
            /must use HTTPS/,
        );
        assert.equal(
            validateApiBaseUrl("https://api.example.com/api", { mode: "production" }),
            "https://api.example.com/api",
        );
    });

    test("allows omitted or localhost HTTP URLs in development and rejects non-local HTTP", () => {
        assert.equal(validateApiBaseUrl(undefined, { mode: "development" }), "");
        assert.equal(
            validateApiBaseUrl("http://localhost:8000/api", { mode: "development" }),
            "http://localhost:8000/api",
        );
        assert.equal(
            validateApiBaseUrl("http://127.0.0.1:8000/api", { mode: "development" }),
            "http://127.0.0.1:8000/api",
        );
        assert.throws(
            () => validateApiBaseUrl("http://api.example.com/api", { mode: "development" }),
            (error) => /HTTPS or a localhost HTTP URL/.test(error.message) && !error.message.includes("api.example.com"),
        );
    });
});

describe("protected endpoint normalization", () => {
    const forbidden = (config) => new axios.AxiosError("Forbidden", "ERR_BAD_REQUEST", config, null, {
        status: 403,
        statusText: "Forbidden",
        headers: {},
        config,
        data: { detail: "Forbidden" },
    });

    test("treats leading slashes, query strings, and same-origin API URLs as protected", async () => {
        for (const url of [
            "/accounts/profile/?tab=security",
            "http://api.test/api/accounts/addresses/?page=1",
            "/api/orders/?status=paid",
        ]) {
            setCustomerSession();
            window.location.assignedPath = null;
            api.defaults.adapter = async (config) => { throw forbidden(config); };
            await assert.rejects(api.get(url));
            assert.equal(window.location.assignedPath, "/login", `Expected redirect for ${url}`);
        }

        sessionStorage.setItem("access_token", "admin-access");
        sessionStorage.setItem("refresh_token", "admin-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "admin" }));
        window.location.assignedPath = null;
        api.defaults.adapter = async (config) => { throw forbidden(config); };
        await assert.rejects(api.get("/admin/products/?search=sofa"));
        assert.equal(window.location.assignedPath, "/admin/login");
    });

    test("excludes external URLs and admin login from protected endpoint redirects", async () => {
        setCustomerSession();
        window.location.assignedPath = null;
        api.defaults.adapter = async (config) => { throw forbidden(config); };
        await assert.rejects(api.get("https://external.example/api/orders/"));
        assert.equal(window.location.assignedPath, null);
        assert.equal(sessionStorage.getItem("access_token"), "expired-access");

        sessionStorage.setItem("access_token", "admin-access");
        sessionStorage.setItem("refresh_token", "admin-refresh");
        sessionStorage.setItem("user", JSON.stringify({ role: "admin" }));
        window.location.assignedPath = null;
        await assert.rejects(api.get("https://external.example/api/admin/products/"));
        assert.equal(window.location.assignedPath, null);
        await assert.rejects(api.get("/admin/auth/login/"));
        assert.equal(window.location.assignedPath, null);
    });
});
