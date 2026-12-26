import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";

globalThis.sessionStorage = globalThis.sessionStorage || {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {},
};

const { default: api } = await import("./api.js");
const { authenticateWithGoogle, connectGoogleAccount, getGoogleConnection, getGoogleAuthenticationErrorMessage, getGoogleLinkErrorMessage } = await import("./authService.js");
let loginSource;
let registerSource;
let securitySource;
let googleButtonSource;

before(async () => {
    api.defaults.baseURL = "http://api.test/api";
    [loginSource, registerSource, securitySource, googleButtonSource] = await Promise.all([
        readFile(new URL("../../features/auth/pages/Login.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../features/auth/pages/Register.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../features/profile/pages/AccountSecuritySettings.jsx", import.meta.url), "utf8"),
        readFile(new URL("../components/common/GoogleIdentityButton.jsx", import.meta.url), "utf8"),
    ]);
});

after(() => { api.defaults.adapter = undefined; });

test("Google authentication service posts only the credential to the public endpoint", async () => {
    let request;
    api.defaults.adapter = async (config) => {
        request = config;
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true } };
    };
    await authenticateWithGoogle("verified-id-token");
    assert.equal(request.url, "accounts/google-auth/");
    assert.deepEqual(JSON.parse(request.data), { credential: "verified-id-token" });
    assert.equal(request.skipAuth, true);
});

test("Google connection status and linking use the protected existing customer API client", async () => {
    const requests = [];
    api.defaults.adapter = async (config) => {
        requests.push(config);
        return { status: 200, statusText: "OK", headers: {}, config, data: { success: true, connected: true } };
    };
    await getGoogleConnection();
    await connectGoogleAccount("verified-link-token");
    assert.equal(requests[0].url, "accounts/google-link/");
    assert.equal(requests[1].url, "accounts/google-link/");
    assert.deepEqual(JSON.parse(requests[1].data), { credential: "verified-link-token" });
    assert.notEqual(requests[1].skipAuth, true);
});

test("official GIS renderButton is used on customer Login, Registration, and Account Security only", () => {
    assert.match(googleButtonSource, /https:\/\/accounts\.google\.com\/gsi\/client/);
    assert.match(googleButtonSource, /identity\.renderButton/);
    assert.match(googleButtonSource, /text:\s*"continue_with"/);
    assert.match(googleButtonSource, /VITE_GOOGLE_CLIENT_ID/);
    assert.match(loginSource, /<GoogleIdentityButton/);
    assert.match(registerSource, /<GoogleIdentityButton/);
    assert.match(securitySource, /<GoogleIdentityButton/);
    assert.match(loginSource, /login\(response\.user, response\.tokens\)/);
    assert.match(registerSource, /login\(response\.user, response\.tokens\)/);
    assert.match(loginSource, /getSafeLoginDestination\(location\.state\?\.from\)/);
    assert.match(securitySource, /connectGoogleAccount\(credential\)/);
});

test("Google callback flow guards duplicate requests, reports script failures, and keeps admin login unchanged", async () => {
    const adminSource = await readFile(new URL("../../features/auth/pages/AdminLogin.jsx", import.meta.url), "utf8");
    assert.match(googleButtonSource, /busyRef\.current/);
    assert.match(googleButtonSource, /onError\?\./);
    assert.match(loginSource, /googleRequestRef\.current/);
    assert.match(registerSource, /googleRequestRef\.current/);
    assert.doesNotMatch(adminSource, /GoogleIdentityButton|authenticateWithGoogle/);
});

test("Google login errors give the supported-provider instructions without surfacing backend details", () => {
    const unsupported = getGoogleAuthenticationErrorMessage({
        response: { status: 403, data: { code: "google_provider_not_supported", message: "account exists" } },
    }, "fallback");
    assert.match(unsupported, /Gmail and Google Workspace/);
    assert.match(unsupported, /email and password/);
    assert.doesNotMatch(unsupported, /account exists/);

    const accountConflict = getGoogleAuthenticationErrorMessage({
        response: { status: 409, data: { message: "email is registered" } },
    }, "fallback");
    assert.match(accountConflict, /connect Google from Account Security/);
    assert.doesNotMatch(accountConflict, /email is registered/);

    assert.equal(
        getGoogleAuthenticationErrorMessage({ response: { status: 500, data: { message: "database traceback" } } }, "safe fallback"),
        "safe fallback",
    );
});

test("Google linking errors stay generic and do not disclose another customer's association", () => {
    const message = getGoogleLinkErrorMessage({
        response: { status: 409, data: { message: "linked to another customer" } },
    }, "safe fallback");
    assert.equal(message, "This Google account could not be connected. Please verify the account and try again.");
});

test("Login and Register preserve eligible email OTP navigation and use safe Google errors", () => {
    assert.match(loginSource, /response\.requires_email_verification/);
    assert.match(registerSource, /response\.requires_email_verification/);
    assert.match(loginSource, /getGoogleAuthenticationErrorMessage\(error/);
    assert.match(registerSource, /getGoogleAuthenticationErrorMessage\(error/);
    assert.doesNotMatch(loginSource, /error\.response\?\.data\?\.message \|\| "Google sign-in/);
    assert.doesNotMatch(registerSource, /error\.response\?\.data\?\.message \|\| "Google registration/);
});
