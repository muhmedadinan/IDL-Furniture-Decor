import api from "./api";

const getCustomerPath = (customerId) => (
    `admin/customers/${encodeURIComponent(customerId)}/`
);

export const getAdminCustomers = async ({ page = 1, pageSize = 10, search = "", signal } = {}) => {
    const params = {
        page,
        page_size: pageSize,
    };
    const normalizedSearch = search.trim();

    if (normalizedSearch) {
        params.search = normalizedSearch;
    }

    return (await api.get("admin/customers/", {
        params,
        ...(signal ? { signal } : {}),
    })).data;
};

export const getAdminCustomer = async (customerId) => (
    (await api.get(getCustomerPath(customerId))).data
);

export const blockAdminCustomer = async (customerId) => (
    (await api.post(`${getCustomerPath(customerId)}block/`, {})).data
);

export const unblockAdminCustomer = async (customerId) => (
    (await api.post(`${getCustomerPath(customerId)}unblock/`, {})).data
);
