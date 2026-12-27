import api from "./api.js";

export const getWalletSummary = async (config = {}) => {
    const response = await api.get("wallet/", config);
    return response.data;
};

export const getWalletTransactions = async ({ page = 1, pageSize = 20, signal } = {}) => {
    const response = await api.get("wallet/transactions/", {
        params: { page, page_size: pageSize },
        signal,
    });
    return response.data;
};
