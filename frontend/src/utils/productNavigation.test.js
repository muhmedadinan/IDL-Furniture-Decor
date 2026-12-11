import assert from "node:assert/strict";
import { test } from "node:test";

import {
    getProductDetailsNavigationState,
    getProductReturnDestination,
    getProductReturnLabel,
} from "./productNavigation.js";

test("product navigation state preserves the originating path, query and hash", () => {
    assert.deepEqual(getProductDetailsNavigationState({
        pathname: "/shop",
        search: "?category=chairs&page=2",
        hash: "#results",
    }), {
        returnTo: {
            pathname: "/shop",
            search: "?category=chairs&page=2",
            hash: "#results",
        },
    });
});

test("safe product return destinations and labels match their source pages", () => {
    for (const [pathname, label] of [
        ["/shop", "Back to Shop"],
        ["/wishlist", "Back to Wishlist"],
        ["/cart", "Back to Cart"],
    ]) {
        const destination = getProductReturnDestination({ pathname, search: "?page=2", hash: "#items" });
        assert.equal(destination, `${pathname}?page=2#items`);
        assert.equal(getProductReturnLabel(destination), label);
    }
});

test("direct, invalid, and external return destinations safely fall back to Shop", () => {
    for (const invalidDestination of [
        undefined,
        null,
        { pathname: "/admin/dashboard" },
        { pathname: "//evil.example/path" },
        { pathname: "https://evil.example/path" },
        { pathname: "/shop\\\\evil" },
        { pathname: "/login" },
    ]) {
        assert.equal(getProductReturnDestination(invalidDestination), "/shop");
    }
    assert.equal(getProductReturnLabel("/shop"), "Back to Shop");
});
