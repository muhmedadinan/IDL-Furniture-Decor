import api from "./api.js";

export const getAdminProducts = async ({
    page = 1,
    pageSize = 10,
    search = "",
    category = "",
    isPublished = "",
    stockStatus = "",
    signal,
} = {}) => {
    const params = { page, page_size: pageSize };
    const normalizedSearch = search.trim();

    if (normalizedSearch) params.search = normalizedSearch;
    if (category !== "") params.category = category;
    if (isPublished !== "") params.is_published = isPublished;
    if (stockStatus !== "") params.stock_status = stockStatus;

    return (await api.get("admin/products/", {
        params,
        ...(signal ? { signal } : {}),
    })).data;
};

export const createAdminProduct = async (productData, images) => {
    const formData = new FormData();
    Object.entries(productData).forEach(([field, value]) => formData.append(field, value));
    const metadata = images.map(({ altText, sortOrder, isPrimary }) => ({
        alt_text: altText.trim(),
        sort_order: Number(sortOrder),
        is_primary: Boolean(isPrimary),
    }));
    images.forEach(({ file }) => formData.append("images", file));
    formData.append("metadata", JSON.stringify(metadata));

    return (await api.post("admin/products/", formData, {
        headers: { "Content-Type": "multipart/form-data" },
    })).data;
};

const getAdminProductPath = (productId) => (
    `admin/products/${encodeURIComponent(productId)}/`
);

export const getAdminProduct = async (productId) => (
    (await api.get(getAdminProductPath(productId))).data
);

export const updateAdminProduct = async (productId, productData) => (
    (await api.patch(getAdminProductPath(productId), productData)).data
);

export const deleteAdminProduct = async (productId) => (
    (await api.delete(getAdminProductPath(productId))).data
);

const getAdminProductImagesPath = (productId) => (
    `admin/products/${encodeURIComponent(productId)}/images/`
);

export const getAdminProductImages = async (productId) => (
    (await api.get(getAdminProductImagesPath(productId))).data
);

export const updateAdminProductImage = async (productId, imageId, imageData) => (
    (await api.patch(
        `admin/products/${encodeURIComponent(productId)}/images/${encodeURIComponent(imageId)}/`,
        imageData,
    )).data
);

export const deleteAdminProductImage = async (productId, imageId) => (
    (await api.delete(
        `admin/products/${encodeURIComponent(productId)}/images/${encodeURIComponent(imageId)}/`,
    )).data
);

export const uploadAdminProductImages = async (productId, images) => {
    const formData = new FormData();
    const metadata = images.map(({ altText, sortOrder, isPrimary }) => ({
        alt_text: altText.trim(),
        sort_order: Number(sortOrder),
        is_primary: Boolean(isPrimary),
    }));

    images.forEach(({ file }) => formData.append("images", file));
    formData.append("metadata", JSON.stringify(metadata));

    return (await api.post(getAdminProductImagesPath(productId), formData, {
        headers: { "Content-Type": "multipart/form-data" },
    })).data;
};
