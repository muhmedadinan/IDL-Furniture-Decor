import api from "./api.js";

const shippingConfigurationPath = "admin/settings/shipping/";

export const getAdminShippingConfiguration = async () => (
    (await api.get(shippingConfigurationPath)).data
);

export const updateAdminShippingConfiguration = async (shippingAmountInclusive) => (
    (await api.patch(shippingConfigurationPath, {
        shipping_amount_inclusive: shippingAmountInclusive,
    })).data
);
