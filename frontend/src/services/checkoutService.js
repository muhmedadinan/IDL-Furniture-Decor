import api from "./api.js";
import { getAddresses } from "./accountService.js";

export const getCheckoutAddresses = async () => {
    const response = await getAddresses();
    if (!response?.success || !Array.isArray(response.addresses)) {
        throw new Error(response?.message || "Saved addresses could not be loaded.");
    }
    return response.addresses;
};

export const getCheckoutShipping = async () => {
    const response = (await api.get("commerce/shipping/")).data;
    const amount = response?.shipping_charge;
    if (
        !response?.success
        || (typeof amount !== "string" && typeof amount !== "number")
        || !/^\d+(?:\.\d{1,2})?$/.test(String(amount))
    ) {
        throw new Error(response?.message || "Shipping charge is unavailable.");
    }
    return amount;
};

export const createCheckoutOrder = async ({ deliveryAddressId, paymentMethod }) => (
    (await api.post("orders/", {
        delivery_address_id: Number(deliveryAddressId),
        payment_method: paymentMethod,
    })).data
);
