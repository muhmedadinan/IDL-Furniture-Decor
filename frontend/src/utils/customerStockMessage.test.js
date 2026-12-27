import assert from "node:assert/strict";
import { test } from "node:test";

import { getCustomerStockMessage, getLowStockWarning } from "./customerStockMessage.js";

test("customer stock messages cover zero, low, and normal stock", () => {
    assert.equal(getLowStockWarning(0), null);
    assert.equal(getCustomerStockMessage(0), null);
    for (const quantity of [1, 2, 3]) {
        assert.equal(getLowStockWarning(quantity), `Only ${quantity} left in stock`);
        assert.equal(getCustomerStockMessage(quantity), `Only ${quantity} left in stock`);
    }
    assert.equal(getLowStockWarning(4), null);
    assert.equal(getCustomerStockMessage(4), "4 units available");
    assert.equal(getCustomerStockMessage("invalid"), "Stock information unavailable");
});
