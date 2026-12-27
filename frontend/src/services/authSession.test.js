import { afterEach, describe, test } from "node:test";
import assert from "node:assert/strict";

import {
    markAuthSessionChanged,
    refreshAccessTokenOnce,
} from "./authSession.js";

const makeSessionStorage = () => {
    const values = new Map();
    return {
        getItem: (key) => values.get(key) ?? null,
        setItem: (key, value) => values.set(key, String(value)),
        removeItem: (key) => values.delete(key),
    };
};

afterEach(() => {
    globalThis.sessionStorage = makeSessionStorage();
    markAuthSessionChanged();
});

describe("auth refresh coordination", () => {
    test("concurrent failures share one refresh and store rotated tokens", async () => {
        globalThis.sessionStorage = makeSessionStorage();
        sessionStorage.setItem("refresh_token", "refresh-old");
        let resolveRefresh;
        let refreshCalls = 0;
        const refresh = () => {
            refreshCalls += 1;
            return new Promise((resolve) => { resolveRefresh = resolve; });
        };

        const first = refreshAccessTokenOnce("refresh-old", refresh);
        const second = refreshAccessTokenOnce("refresh-old", refresh);
        await Promise.resolve();
        resolveRefresh({ access: "access-new", refresh: "refresh-new" });

        assert.deepEqual(await Promise.all([first, second]), ["access-new", "access-new"]);
        assert.equal(refreshCalls, 1);
        assert.equal(sessionStorage.getItem("access_token"), "access-new");
        assert.equal(sessionStorage.getItem("refresh_token"), "refresh-new");
    });

    test("logout or account switch prevents an old refresh from restoring tokens", async () => {
        globalThis.sessionStorage = makeSessionStorage();
        sessionStorage.setItem("refresh_token", "refresh-old");
        let resolveRefresh;
        const pendingRefresh = refreshAccessTokenOnce(
            "refresh-old",
            () => new Promise((resolve) => { resolveRefresh = resolve; }),
        );
        await Promise.resolve();

        markAuthSessionChanged();
        sessionStorage.removeItem("refresh_token");
        sessionStorage.setItem("user", JSON.stringify({ role: "customer" }));
        resolveRefresh({ access: "stale-access", refresh: "stale-refresh" });

        await assert.rejects(pendingRefresh, /session changed/i);
        assert.equal(sessionStorage.getItem("access_token"), null);
        assert.equal(sessionStorage.getItem("refresh_token"), null);
    });

    test("missing access token in refresh response fails safely", async () => {
        globalThis.sessionStorage = makeSessionStorage();
        sessionStorage.setItem("refresh_token", "refresh-valid");

        await assert.rejects(
            refreshAccessTokenOnce("refresh-valid", async () => ({})),
            /no access token/i,
        );
    });
});
