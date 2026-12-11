export function getCategoryIdFromSearchParams(searchParams) {
    return searchParams.get("category") || "";
}

export function updateCategorySearchParams(searchParams, categoryId) {
    const nextParams = new URLSearchParams(searchParams);
    if (categoryId) nextParams.set("category", String(categoryId));
    else nextParams.delete("category");
    nextParams.delete("page");
    return nextParams;
}

export function getCustomerCategoryShopUrl(categoryId) {
    const params = new URLSearchParams({ category: String(categoryId) });
    return `/shop?${params.toString()}`;
}
