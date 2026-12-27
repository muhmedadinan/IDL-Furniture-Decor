import assert from "node:assert/strict";
import { afterEach, before, test } from "node:test";

globalThis.sessionStorage = {
    getItem: () => null,
    setItem() {},
    removeItem() {},
};
globalThis.window = { location: { pathname: "/wallet", origin: "http://frontend.test" } };

const { default: api } = await import("./api.js");
const { getWalletSummary, getWalletTransactions } = await import("./walletService.js");

before(() => {
    api.defaults.baseURL = "http://api.test/api";
});

afterEach(() => {
    api.defaults.adapter = undefined;
});

test("Wallet service reads the summary and paginated transaction response contracts", async () => {
    const requests = [];
    const summary = {
        success: true,
        message: "Wallet retrieved successfully.",
        wallet: { balance: "250.00", available_balance: "180.00", currency: "INR" },
    };
    const history = {
        success: true,
        message: "Wallet transactions retrieved successfully.",
        count: 21,
        page: 2,
        page_size: 5,
        total_pages: 5,
        next: "http://api.test/api/wallet/transactions/?page=3&page_size=5",
        previous: "http://api.test/api/wallet/transactions/?page=1&page_size=5",
        transactions: [{ id: 7, entry_type: "credit", amount: "50.00", currency: "INR", reason_label: "Wallet refund", balance_after: "250.00", created_at: "2026-12-20T10:00:00Z" }],
    };
    api.defaults.adapter = async (config) => {
        requests.push(config);
        const data = config.url === "wallet/" ? summary : history;
        return { status: 200, statusText: "OK", headers: {}, config, data };
    };

    assert.deepEqual(await getWalletSummary(), summary);
    assert.deepEqual(await getWalletTransactions({ page: 2, pageSize: 5 }), history);
    assert.equal(requests[0].url, "wallet/");
    assert.equal(requests[1].url, "wallet/transactions/");
    assert.deepEqual(requests[1].params, { page: 2, page_size: 5 });
});
