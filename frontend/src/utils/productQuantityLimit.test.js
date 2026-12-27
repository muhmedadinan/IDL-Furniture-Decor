import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
    getProductQuantityLimit,
    getQuantityAfterDecrease,
    isValidProductQuantityLimit,
    MAX_CART_ITEM_QUANTITY,
} from "./productQuantityLimit.js";

describe("product quantity limits", () => {
    test("keeps the existing global safety maximum at 99", () => {
        assert.equal(MAX_CART_ITEM_QUANTITY, 99);
    });

    test("accepts integer limits from 1 through 99 and rejects invalid values", () => {
        for (const value of ["1", "3", "99"]) {
            assert.equal(isValidProductQuantityLimit(value), true);
        }
        for (const value of ["", "0", "-1", "100", "1.5", "three"]) {
            assert.equal(isValidProductQuantityLimit(value), false);
        }
    });

    test("uses a safe display limit for missing or out-of-range API values", () => {
        assert.equal(getProductQuantityLimit(undefined), 99);
        assert.equal(getProductQuantityLimit(3), 3);
        assert.equal(getProductQuantityLimit(100), 99);
        assert.equal(getProductQuantityLimit(0), 1);
    });

    test("decrease moves an over-limit cart item directly to the new valid limit", () => {
        assert.equal(getQuantityAfterDecrease(5, 3), 3);
        assert.equal(getQuantityAfterDecrease(3, 3), 2);
        assert.equal(getQuantityAfterDecrease(1, 3), 1);
    });
});
