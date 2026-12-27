import api from "./api.js";

export const getWishlist = async (config = {}) => {
    const response = await api.get("wishlist/", config);
    return response.data;
};

export const addWishlistItem = async (productId) => {
    const response = await api.post("wishlist/items/", { product_id: productId });
    return response.data;
};

export const removeWishlistItem = async (itemId) => {
    const response = await api.delete(`wishlist/items/${itemId}/`);
    return response.data;
};
