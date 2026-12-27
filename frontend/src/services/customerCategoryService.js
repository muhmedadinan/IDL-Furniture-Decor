import api from "./api.js";

export const getCustomerCategories = async ({ signal } = {}) => (
    await api.get("products/categories/", { signal })
).data;
