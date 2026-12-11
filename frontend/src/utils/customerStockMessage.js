export function getLowStockWarning(stockQuantity) {
    const quantity = Number(stockQuantity);
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > 3) return null;
    return `Only ${quantity} left in stock`;
}

export function getCustomerStockMessage(stockQuantity) {
    const quantity = Number(stockQuantity);
    if (!Number.isInteger(quantity) || quantity < 0) return "Stock information unavailable";
    if (quantity === 0) return null;
    return getLowStockWarning(quantity) || `${quantity} units available`;
}
