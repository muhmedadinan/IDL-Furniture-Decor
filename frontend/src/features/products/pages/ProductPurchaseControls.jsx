export default function ProductPurchaseControls({
    productName,
    availability,
    quantity,
    quantityLimit,
    quantityIsValid,
    busy,
    pendingAction,
    error,
    onQuantityChange,
    onAddToCart,
    onBuyNow,
}) {
    const unavailable = availability !== "in_stock" || quantityLimit < 1;

    return (
        <>
            <div className="product-detail-quantity-control">
                <label htmlFor="product-detail-quantity">Quantity</label>
                <input
                    id="product-detail-quantity"
                    type="number"
                    min="1"
                    max={quantityLimit || undefined}
                    step="1"
                    value={quantity}
                    onChange={(event) => onQuantityChange(event.target.value)}
                    disabled={busy || unavailable}
                    aria-invalid={!quantityIsValid}
                    aria-describedby="product-detail-quantity-help"
                />
                <span id="product-detail-quantity-help">
                    {quantityLimit > 0 ? `Maximum ${quantityLimit} per order` : "Currently unavailable"}
                </span>
            </div>
            <div className="product-detail-purchase-actions">
                <button
                    className="product-detail-add-button"
                    type="button"
                    onClick={onAddToCart}
                    disabled={busy || unavailable || !quantityIsValid}
                    aria-label={`Add ${productName} to cart`}
                >
                    {pendingAction === "add" ? "Adding…" : unavailable ? "Out of stock" : "Add to cart"}
                </button>
                <button
                    className="product-detail-buy-now-button"
                    type="button"
                    onClick={onBuyNow}
                    disabled={busy || unavailable || !quantityIsValid}
                    aria-label={`Buy ${productName} now`}
                >
                    {pendingAction === "buy" ? "Preparing checkout…" : "Buy now"}
                </button>
            </div>
            {error && <p className="product-detail-cart-error" role="alert">{error}</p>}
        </>
    );
}
