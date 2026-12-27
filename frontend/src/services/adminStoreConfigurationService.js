import api from "./api.js";

const storeConfigurationPath = "admin/settings/store/";

export const getAdminStoreConfiguration = async () => (
    (await api.get(storeConfigurationPath)).data
);

export const updateAdminStoreConfiguration = async (formData) => (
    (await api.patch(storeConfigurationPath, formData, {
        headers: { "Content-Type": "multipart/form-data" },
    })).data
);
