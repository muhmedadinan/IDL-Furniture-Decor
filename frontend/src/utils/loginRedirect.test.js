import { describe, test } from "node:test";
import assert from "node:assert/strict";

import { getSafeLoginDestination } from "./loginRedirect.js";

describe("safe customer login destination", () => {
    test("restores an internal location including search and hash", () => {
        assert.equal(
            getSafeLoginDestination({
                pathname: "/product/wooden-chair",
                search: "?variant=natural",
                hash: "#gallery",
            }),
            "/product/wooden-chair?variant=natural#gallery",
        );
    });

    test("accepts a safe internal path string", () => {
        assert.equal(getSafeLoginDestination("/shop?category=chairs"), "/shop?category=chairs");
    });

    test("falls back for external, protocol-relative, and backslash paths", () => {
        assert.equal(getSafeLoginDestination("https://example.com/steal"), "/");
        assert.equal(getSafeLoginDestination({ pathname: "//example.com/steal" }), "/");
        assert.equal(getSafeLoginDestination({ pathname: "/\\example.com/steal" }), "/");
    });

    test("falls back for authentication routes to prevent redirect loops", () => {
        assert.equal(getSafeLoginDestination({ pathname: "/login", search: "?next=/shop" }), "/");
        assert.equal(getSafeLoginDestination({ pathname: "/register/" }), "/");
        assert.equal(getSafeLoginDestination({ pathname: "/admin/login" }), "/");
    });

    test("falls back for malformed or absent router state", () => {
        assert.equal(getSafeLoginDestination(null), "/");
        assert.equal(getSafeLoginDestination({ search: "?q=x" }), "/");
    });
});
