import api from "./api";

const getCategoryPath = (categoryId) => (
    `admin/categories/${encodeURIComponent(categoryId)}/`
);

export const getAdminCategories = async ({ page = 1, pageSize = 10, search = "", signal } = {}) => {
    const params = {
        page,
        page_size: pageSize,
    };
    const normalizedSearch = search.trim();

    if (normalizedSearch) {
        params.search = normalizedSearch;
    }

    return (await api.get("admin/categories/", {
        params,
        ...(signal ? { signal } : {}),
    })).data;
};

export const getAdminCategory = async (categoryId) => (
    (await api.get(getCategoryPath(categoryId))).data
);

export const createAdminCategory = async (data) => (
    (await api.post("admin/categories/", data)).data
);

export const updateAdminCategory = async (categoryId, data) => (
    (await api.patch(getCategoryPath(categoryId), data)).data
);

export const setAdminCategoryActive = async (categoryId, isActive) => (
    updateAdminCategory(categoryId, { is_active: isActive })
);

export const deleteAdminCategory = async (categoryId) => (
    (await api.delete(getCategoryPath(categoryId))).data
);
