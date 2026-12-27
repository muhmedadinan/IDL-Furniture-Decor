import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let AdminPromotionPage;
let formatDateTimeLocalInput;
let formatPromotionCurrency;
let formatPromotionDateTime;
let formatOfferTargets;
let parseDateTimeLocalToISO;
let parsePositiveIdList;
let buildPromotionPayload;
let renderOfferTargetsCell;
let promotionSource;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: AdminPromotionPage },
        {
            formatDateTimeLocalInput,
            formatPromotionCurrency,
            formatPromotionDateTime,
            formatOfferTargets,
            parseDateTimeLocalToISO,
            parsePositiveIdList,
            buildPromotionPayload,
            renderOfferTargetsCell,
        },
        promotionSource,
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/offers/pages/AdminPromotionPage.jsx"),
        vite.ssrLoadModule("/src/features/offers/pages/AdminPromotionPage.helpers.jsx"),
        readFile(new URL("./AdminPromotionPage.jsx", import.meta.url), "utf8"),
    ]);
});

after(async () => {
    await vite?.close();
});

test("formatDateTimeLocalInput and parseDateTimeLocalToISO round-trip the exact UTC instant", () => {
    const startIso = "2026-12-27T04:30:00.000Z";
    const localInput = formatDateTimeLocalInput(startIso);
    const parsedBack = parseDateTimeLocalToISO(localInput, "Start date");
    assert.equal(parsedBack, startIso);

    const expected = new Date(startIso);
    const pad = (part) => String(part).padStart(2, "0");
    assert.equal(
        localInput,
        `${expected.getFullYear()}-${pad(expected.getMonth() + 1)}-${pad(expected.getDate())}`
        + `T${pad(expected.getHours())}:${pad(expected.getMinutes())}`,
    );
    assert.doesNotMatch(promotionSource, /toISOString\(\)\.slice\(0,\s*16\)/);
});

test("editing only is_active preserves Offer and Coupon dates including seconds", () => {
    const existingOffer = {
        id: 11,
        name: "Festive Offer",
        description: "Save big",
        discount_type: "fixed",
        discount_value: "300.00",
        eligible_products: [{ id: 1, name: "Sofa" }],
        eligible_categories: [{ id: 2, name: "Living" }],
        starts_at: "2026-12-27T04:30:45.123Z",
        ends_at: "2026-12-30T18:29:59.500Z",
        is_active: true,
        status: "active",
        created_at: "2026-12-20T00:00:00Z",
        updated_at: "2026-12-21T00:00:00Z",
    };
    const offerPayload = buildPromotionPayload({
        coupon: false,
        editing: existingOffer,
        form: {
            name: existingOffer.name,
            description: existingOffer.description,
            discount_type: existingOffer.discount_type,
            discount_value: existingOffer.discount_value,
            eligible_product_ids: "1",
            eligible_category_ids: "2",
            starts_at: formatDateTimeLocalInput(existingOffer.starts_at),
            ends_at: formatDateTimeLocalInput(existingOffer.ends_at),
            is_active: false,
        },
    });
    assert.equal(offerPayload.starts_at, existingOffer.starts_at);
    assert.equal(offerPayload.ends_at, existingOffer.ends_at);
    assert.equal(offerPayload.is_active, false);

    const existingCoupon = {
        id: 7,
        code: "SAVE300",
        discount_type: "fixed",
        discount_value: "300.00",
        valid_from: "2026-12-27T04:30:15.000Z",
        valid_until: "2026-12-31T18:29:59.000Z",
        is_active: true,
        status: "active",
    };
    const couponPayload = buildPromotionPayload({
        coupon: true,
        editing: existingCoupon,
        form: {
            code: existingCoupon.code,
            discount_type: existingCoupon.discount_type,
            valid_from: formatDateTimeLocalInput(existingCoupon.valid_from),
            valid_until: formatDateTimeLocalInput(existingCoupon.valid_until),
            is_active: false,
        },
    });
    assert.equal(couponPayload.valid_from, existingCoupon.valid_from);
    assert.equal(couponPayload.valid_until, existingCoupon.valid_until);
    assert.equal(couponPayload.is_active, false);
});

test("parsePositiveIdList rejects invalid, negative, zero, decimal, empty, and nonnumeric tokens", () => {
    assert.deepEqual(parsePositiveIdList("1, 2, 2, 10", "Product IDs"), [1, 2, 10]);
    assert.deepEqual(parsePositiveIdList("   ", "Product IDs"), []);
    for (const bad of ["abc", "1, abc", "-2", "0", "3.5", "1e2", "1,,2", "1, "]) {
        assert.throws(() => parsePositiveIdList(bad, "Product IDs"), /Product IDs/);
    }
});

test("buildPromotionPayload rejects invalid dates, reversed ranges, missing targets, and bad discounts", () => {
    const baseOfferForm = {
        name: "Bad Dates",
        description: "",
        discount_type: "percentage",
        discount_value: "15.00",
        eligible_product_ids: "1",
        eligible_category_ids: "",
        starts_at: "2026-12-28T10:00",
        ends_at: "2026-12-28T10:00",
        is_active: true,
    };
    assert.throws(() => buildPromotionPayload({ coupon: false, form: baseOfferForm }), /End date must be later/);
    assert.throws(() => buildPromotionPayload({ coupon: false, form: { ...baseOfferForm, starts_at: "not-a-date" } }), /valid date and time/);
    assert.throws(() => buildPromotionPayload({ coupon: false, form: { ...baseOfferForm, starts_at: "2026-02-31T10:00", ends_at: "2026-03-05T10:00" } }), /valid date and time/);
    assert.throws(() => buildPromotionPayload({ coupon: false, form: { ...baseOfferForm, ends_at: "2026-12-29T10:00", eligible_product_ids: "", eligible_category_ids: "" } }), /at least one eligible product or category/);
    assert.throws(() => buildPromotionPayload({ coupon: false, form: { ...baseOfferForm, ends_at: "2026-12-29T10:00", discount_value: "100.00" } }), /99% or less/);
    assert.throws(() => buildPromotionPayload({ coupon: true, form: { code: "BAD", discount_type: "fixed", valid_from: "2026-12-28T10:00", valid_until: "2026-12-27T10:00", is_active: true } }), /Valid until must be later/);
});

test("PATCH payloads use an explicit allow-list and exclude read-only API fields", () => {
    const offerPayload = buildPromotionPayload({
        coupon: false,
        editing: { id: 5, starts_at: "2026-12-27T04:30:00.000Z", ends_at: "2026-12-29T04:30:00.000Z" },
        form: {
            id: 5,
            name: "Clean Offer",
            description: "Allowed",
            discount_type: "fixed",
            discount_value: "250.00",
            eligible_product_ids: "3, 4",
            eligible_category_ids: "9",
            eligible_products: [{ id: 3, name: "Chair" }],
            eligible_categories: [{ id: 9, name: "Seating" }],
            starts_at: formatDateTimeLocalInput("2026-12-27T04:30:00.000Z"),
            ends_at: formatDateTimeLocalInput("2026-12-29T04:30:00.000Z"),
            is_active: true,
            status: "active",
            created_at: "2026-12-01T00:00:00Z",
            updated_at: "2026-12-02T00:00:00Z",
        },
    });
    assert.deepEqual(Object.keys(offerPayload).sort(), [
        "description",
        "discount_type",
        "discount_value",
        "eligible_category_ids",
        "eligible_product_ids",
        "ends_at",
        "is_active",
        "name",
        "starts_at",
    ]);

    const couponPayload = buildPromotionPayload({
        coupon: true,
        editing: { id: 8, valid_from: null, valid_until: null },
        form: {
            id: 8,
            code: "save300",
            discount_type: "fixed",
            discount_value: "300.00",
            is_active: true,
            valid_from: "",
            valid_until: "",
            status: "active",
            created_at: "2026-12-01T00:00:00Z",
            updated_at: "2026-12-02T00:00:00Z",
        },
    });
    assert.deepEqual(Object.keys(couponPayload).sort(), [
        "code",
        "discount_type",
        "discount_value",
        "is_active",
        "valid_from",
        "valid_until",
    ]);
    assert.equal(couponPayload.code, "SAVE300");
});

test("save builds payload inside try/catch/finally so pending always resets", () => {
    const saveStart = promotionSource.indexOf("const save = async (event) => {");
    const removeStart = promotionSource.indexOf("const remove = async () => {", saveStart);
    assert.ok(saveStart >= 0 && removeStart > saveStart);
    const saveBlock = promotionSource.slice(saveStart, removeStart);
    assert.ok(saveBlock.indexOf("try {") < saveBlock.indexOf("buildPromotionPayload("));
    assert.match(saveBlock, /finally\s*\{\s*setPending\(false\);\s*\}/);
    assert.match(saveBlock, /requestError\?\.message/);
});

test("Offer targets render Products and Categories separately and guard non-arrays", () => {
    assert.deepEqual(formatOfferTargets({ eligible_products: null, eligible_categories: undefined }), {
        products: [],
        categories: [],
    });
    assert.equal(renderOfferTargetsCell({ eligible_products: null, eligible_categories: null }), "None");
    const markup = renderToString(renderOfferTargetsCell({
        eligible_products: [{ id: 1, name: "Teak Chair" }],
        eligible_categories: [{ id: 2, name: "Dining" }],
    })).replace(/<!--.*?-->/g, "");
    assert.match(markup, /<strong>Products:<\/strong> Teak Chair/);
    assert.match(markup, /<strong>Categories:<\/strong> Dining/);
});

test("currency, date/time formatting, and admin pricing guidance render clearly", () => {
    assert.equal(formatPromotionCurrency("300"), "₹300.00");
    assert.equal(formatPromotionCurrency("1250.5"), "₹1,250.50");
    assert.equal(formatPromotionCurrency("invalid"), "₹0.00");
    const formattedDateTime = formatPromotionDateTime("2026-12-27T04:30:00.000Z");
    assert.match(formattedDateTime, /:/);
    assert.equal(formatPromotionDateTime(null, "Any start"), "Any start");

    const offerMarkup = renderToString(h(AdminPromotionPage, { kind: "offer" }));
    assert.match(offerMarkup, /Offers do not stack/);
    assert.match(offerMarkup, /Product discount is applied before Offer discount/);
    assert.match(offerMarkup, /post-Offer product subtotal/);
    assert.match(offerMarkup, /Shipping and Wallet are calculated separately/);
});
