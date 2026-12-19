import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("./AdminPaymentReconciliation.jsx", import.meta.url), "utf8");

test("refund action is conditional, confirmed, guarded against duplicate requests, and refreshes details", () => {
    assert.match(source, /const reconciliationCandidate = getRefundReconciliationCandidate\(payment\)/);
    assert.match(source, /\{reconciliationCandidate &&/);
    assert.match(source, /role="alertdialog" aria-modal="true"/);
    assert.match(source, /requestInFlightRef\.current\) return/);
    assert.match(source, /reconcileAdminRefund\(reconciliationCandidate\.id\)/);
    assert.match(source, /await onRefresh\?\.\(payment\.id\)/);
    assert.doesNotMatch(source, /submitAdminRefund|submit_razorpay_refund/);
});

test("confirmation explains that reconciliation verifies the existing refund without submitting another", () => {
    assert.match(source, /verify the existing provider refund and matching webhook event/);
    assert.match(source, /will not submit another refund/);
    assert.match(source, /Confirm Reconciliation/);
});
