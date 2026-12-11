import assert from "node:assert/strict";
import test from "node:test";
import {
    getCategoryIdFromSearchParams,
    getCustomerCategoryShopUrl,
    updateCategorySearchParams,
} from "./customerCategoryNavigation.js";

test("category URL state initializes the selected category after refresh", () => {
    const params = new URLSearchParams("category=17&sort=price_asc");

    assert.equal(getCategoryIdFromSearchParams(params), "17");
});

test("navbar category links target the Shop filter using the category ID", () => {
    assert.equal(getCustomerCategoryShopUrl(17), "/shop?category=17");
});

test("category changes preserve other query parameters and reset pagination", () => {
    const updated = updateCategorySearchParams(
        new URLSearchParams("category=4&search=wood&sort=price_desc&page=3&campaign=spring"),
        17,
    );

    assert.equal(updated.get("category"), "17");
    assert.equal(updated.get("search"), "wood");
    assert.equal(updated.get("sort"), "price_desc");
    assert.equal(updated.get("campaign"), "spring");
    assert.equal(updated.has("page"), false);
});

test("clearing category preserves other query parameters", () => {
    const updated = updateCategorySearchParams(
        new URLSearchParams("category=4&search=wood&page=2"),
        "",
    );

    assert.equal(updated.has("category"), false);
    assert.equal(updated.get("search"), "wood");
    assert.equal(updated.has("page"), false);
});
