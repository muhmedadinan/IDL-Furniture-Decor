import test from "node:test";
import assert from "node:assert/strict";
import api from "./api.js";
import { getAdminPayment, getAdminPayments, reconcileAdminRefund } from "./adminPaymentService.js";

test("admin payment list sends supported filters and pagination", async () => {
    const originalGet = api.get;
    let request;
    api.get = async (...args) => { request = args; return { data: { success: true, payments: [] } }; };
    try {
        await getAdminPayments({ page: 2, pageSize: 5, orderNumber: " order-uuid ", statusType: "refund", status: "failed", requiresReconciliation: "true" });
    } finally { api.get = originalGet; }
    assert.equal(request[0], "admin/payments/");
    assert.deepEqual(request[1].params, {
        page: 2, page_size: 5, order_number: "order-uuid", status_type: "refund", status: "failed", requires_reconciliation: "true",
    });
});

test("admin payment detail requests the selected order record", async () => {
    const originalGet = api.get;
    let path;
    api.get = async (value) => { path = value; return { data: { success: true, payment: { id: 7 } } }; };
    try { assert.deepEqual(await getAdminPayment(7), { success: true, payment: { id: 7 } }); }
    finally { api.get = originalGet; }
    assert.equal(path, "admin/payments/7/");
});

test("refund reconciliation posts only to the existing refund reconciliation endpoint", async () => {
    const originalPost = api.post;
    let request;
    api.post = async (...args) => { request = args; return { data: { success: true } }; };
    try { await reconcileAdminRefund(42); }
    finally { api.post = originalPost; }
    assert.deepEqual(request, ["admin/payments/razorpay/refunds/42/reconcile/"]);
});
