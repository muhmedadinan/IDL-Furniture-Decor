import api from "./api.js";

export const getCustomerProducts = async ({
    page = 1,
    pageSize = 20,
    search = "",
    category = "",
    minPrice = "",
    maxPrice = "",
    sort = "",
    signal,
} = {}) => {
    const params = {
        page,
        page_size: pageSize,
    };
    const normalizedSearch = search.trim();

    if (normalizedSearch) params.search = normalizedSearch;
    if (category !== "") params.category = category;
    if (minPrice !== "") params.min_price = minPrice;
    if (maxPrice !== "") params.max_price = maxPrice;
    if (sort !== "") params.sort = sort;

    return (await api.get("products/", { params, signal })).data;
};

export const getCustomerProduct = async (slug, { signal } = {}) => (
    await api.get(`products/${encodeURIComponent(slug)}/`, { signal })
).data;
