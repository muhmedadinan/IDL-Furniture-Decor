export async function addAvailableProductToCart({
    productId,
    availability,
    addToCart,
}) {
    if (availability !== "in_stock") {
        throw new Error("This product is not available to add to your cart.");
    }

    const cartResponse = await addToCart(productId, 1);
    if (!cartResponse) throw new Error("The cart could not be updated. Please try again.");
    return cartResponse;
}
