import api from "./api.js";

export const getCart = async (config = {}) => {
    const response = await api.get("cart/", config);
    return response.data;
};

export const addCartItem = async (productId, quantity = 1) => {
    const response = await api.post("cart/items/", {
        product_id: productId,
        quantity,
    });
    return response.data;
};

export const updateCartItem = async (itemId, quantity) => {
    const response = await api.patch(`cart/items/${itemId}/`, { quantity });
    return response.data;
};

export const removeCartItem = async (itemId) => {
    const response = await api.delete(`cart/items/${itemId}/`);
    return response.data;
};

export const clearCart = async () => {
    const response = await api.delete("cart/");
    return response.data;
};
