import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ImageOff, Minus, Plus, ShoppingBag, Trash2, X } from "lucide-react";

import LoadingSpinner from "../../components/common/LoadingSpinner";
import MainLayout from "../../components/layout/MainLayout";
import { useCart } from "../../context/CartContext.js";
import {
    getProductQuantityLimit,
    getQuantityAfterDecrease,
    MAX_CART_ITEM_QUANTITY,
} from "../../utils/productQuantityLimit.js";
import { getProductDetailsNavigationState } from "../../utils/productNavigation.js";

import "./CartPage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatPrice = (value) => {
    if (value === null || value === undefined || value === "") return "Price unavailable";
    const price = Number(value);
    return Number.isFinite(price) ? currencyFormatter.format(price) : "Price unavailable";
};

const getImageUrl = (value) => {
    if (!value) return "";
    try {
        if (/^https?:\/\//i.test(value)) return new URL(value).href;
        const apiBaseUrl = import.meta.env.VITE_API_BASE_URL;
        return apiBaseUrl ? new URL(value, `${new URL(apiBaseUrl).origin}/`).href : value;
    } catch {
        return "";
    }
};

function ClearCartDialog({ busy, error, onCancel, onConfirm }) {
    const cancelButtonRef = useRef(null);
    const openerRef = useRef(null);
    const busyRef = useRef(busy);

    useEffect(() => {
        busyRef.current = busy;
    }, [busy]);

    useEffect(() => {
        openerRef.current = document.activeElement;
        cancelButtonRef.current?.focus();

        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !busyRef.current) {
                onCancel();
                return;
            }

            if (event.key === "Tab") {
                const dialog = event.currentTarget.querySelector("[role='alertdialog']");
                const controls = [...dialog.querySelectorAll("button:not(:disabled)")];
                if (!controls.length) return;
                const first = controls[0];
                const last = controls[controls.length - 1];
                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first.focus();
                }
            }
        };

        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            openerRef.current?.focus?.();
        };
    }, [onCancel]);

    return (
        <div
            className="customer-cart-dialog-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !busy) onCancel();
            }}
        >
            <section
                className="customer-cart-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="customer-cart-dialog-title"
                aria-describedby="customer-cart-dialog-description"
            >
                <button
                    className="customer-cart-dialog-close"
                    type="button"
                    onClick={onCancel}
                    disabled={busy}
                    aria-label="Close confirmation"
                >
                    <X aria-hidden="true" />
                </button>
                <h2 id="customer-cart-dialog-title">Clear your cart?</h2>
                <p id="customer-cart-dialog-description">
                    This will remove all items currently in your cart.
                </p>
                {error && <p className="customer-cart-dialog-error" role="alert">{error}</p>}
                <div className="customer-cart-dialog-actions">
                    <button
                        ref={cancelButtonRef}
                        className="customer-cart-dialog-secondary"
                        type="button"
                        onClick={onCancel}
                        disabled={busy}
                    >
                        Keep items
                    </button>
                    <button className="customer-cart-dialog-primary" type="button" onClick={onConfirm} disabled={busy}>
                        {busy ? "Please wait…" : "Clear cart"}
                    </button>
                </div>
            </section>
        </div>
    );
}

function CartPage() {
    const location = useLocation();
    const {
        cart,
        loading,
        mutating,
        error,
        refreshCart,
        updateItemQuantity,
        removeItem,
        clearItems,
        clearError,
    } = useCart();
    const [clearDialogOpen, setClearDialogOpen] = useState(false);
    const [failedImages, setFailedImages] = useState(() => new Set());

    const closeClearDialog = useCallback(() => setClearDialogOpen(false), []);

    const handleRetry = () => {
        refreshCart().catch(() => {});
    };

    const handleQuantityChange = async (itemId, quantity) => {
        clearError();
        try {
            await updateItemQuantity(itemId, quantity);
        } catch {
            // CartContext keeps the backend validation or network error visible.
        }
    };

    const handleRemove = async (itemId) => {
        clearError();
        try {
            await removeItem(itemId);
        } catch {
            // Preserve the shared cart state when the request fails.
        }
    };

    const handleClearCart = async () => {
        clearError();
        try {
            await clearItems();
            setClearDialogOpen(false);
        } catch {
            // Keep the dialog open to allow retry or cancellation.
        }
    };

    const handleImageError = (itemId) => {
        setFailedImages((current) => new Set(current).add(itemId));
    };

    const items = Array.isArray(cart?.items) ? cart.items : [];
    const itemCount = items.reduce((count, item) => count + Number(item.quantity || 0), 0);

    return (
        <MainLayout>
            <main className="customer-cart-page" aria-busy={loading || mutating}>
                <header className="customer-cart-heading">
                    <p className="customer-cart-eyebrow">IDL FURNITURE &amp; DECOR</p>
                    <h1>Your shopping cart</h1>
                    <p>Review your selected pieces.</p>
                </header>

                {error && !clearDialogOpen && (
                    <div className="customer-cart-error" role="alert">
                        <p>{error}</p>
                        <button type="button" onClick={handleRetry} disabled={loading || mutating}>
                            Try again
                        </button>
                    </div>
                )}

                {loading && cart && <p className="customer-cart-progress" role="status">Refreshing cart…</p>}

                {loading && !cart ? (
                    <div className="customer-cart-loading">
                        <LoadingSpinner message="Loading your cart…" />
                    </div>
                ) : !cart ? (
                    <section className="customer-cart-empty" role="status">
                        <ShoppingBag aria-hidden="true" />
                        <h2>Your cart could not be loaded</h2>
                        <p>Check your connection and try again.</p>
                        <button className="customer-cart-retry-button" type="button" onClick={handleRetry} disabled={loading}>Try again</button>
                    </section>
                ) : items.length === 0 ? (
                    <section className="customer-cart-empty" role="status">
                        <ShoppingBag aria-hidden="true" />
                        <h2>Your cart is empty</h2>
                        <p>Explore the collection and add something you love.</p>
                        <Link className="customer-cart-primary-link" to="/shop">
                            Continue shopping
                        </Link>
                    </section>
                ) : (
                    <div className="customer-cart-layout">
                        <section className="customer-cart-items" aria-label="Cart items">
                            <div className="customer-cart-list-heading">
                                <h2>Items ({itemCount})</h2>
                                <button
                                    className="customer-cart-text-button"
                                    type="button"
                                    onClick={() => {
                                        clearError();
                                        setClearDialogOpen(true);
                                    }}
                                    disabled={mutating}
                                >
                                    Clear cart
                                </button>
                            </div>

                            {items.map((item) => {
                                const product = item.product || {};
                                const productImages = Array.isArray(product.images) ? product.images : [];
                                const image = productImages.find((candidate) => candidate.is_primary) || productImages[0];
                                const imageUrl = getImageUrl(image?.image);
                                const showImage = imageUrl && !failedImages.has(item.id);
                                const productNoLongerAvailable = !item.product;
                                const unavailable = productNoLongerAvailable || product.availability === "out_of_stock";
                                const productLimit = getProductQuantityLimit(product.maximum_quantity_per_customer);
                                const overConfiguredLimit = Number(item.quantity) > productLimit;
                                const productDetailsPath = typeof product.slug === "string" && product.slug.trim()
                                    ? `/product/${encodeURIComponent(product.slug)}`
                                    : null;
                                const imageContent = showImage ? (
                                    <img
                                        src={imageUrl}
                                        alt={image?.alt_text || product.name || "Product"}
                                        onError={() => handleImageError(item.id)}
                                    />
                                ) : (
                                    <span className="customer-cart-image-fallback">
                                        <ImageOff aria-hidden="true" />
                                        <span>Image unavailable</span>
                                    </span>
                                );

                                return (
                                    <article className="customer-cart-item" key={item.id}>
                                        {productDetailsPath ? (
                                            <Link
                                                className="customer-cart-item-image customer-cart-product-link"
                                                to={productDetailsPath}
                                                state={getProductDetailsNavigationState(location)}
                                                aria-label={`View ${product.name || "product"} details`}
                                            >
                                                {imageContent}
                                            </Link>
                                        ) : (
                                            <div className="customer-cart-item-image">
                                                {imageContent}
                                            </div>
                                        )}

                                        <div className="customer-cart-item-info">
                                            {product.category?.name && (
                                                <p className="customer-cart-category">{product.category.name}</p>
                                            )}
                                            <h3>
                                                {productDetailsPath
                                                    ? <Link className="customer-cart-product-name-link" to={productDetailsPath} state={getProductDetailsNavigationState(location)}>{product.name || "View product details"}</Link>
                                                    : product.name || "Product unavailable"}
                                            </h3>
                                            <p className="customer-cart-unit-price">
                                                {formatPrice(productNoLongerAvailable ? null : item.unit_price)} <span>each</span>
                                            </p>
                                            {unavailable && (
                                                <p className="customer-cart-unavailable" role="status">
                                                    {productNoLongerAvailable
                                                        ? "This product is no longer available. Remove this item to continue."
                                                        : "Currently out of stock. Remove this item to continue."}
                                                </p>
                                            )}
                                            <div className="customer-cart-item-controls">
                                                {!productNoLongerAvailable && (
                                                    <p className="customer-cart-quantity-limit" role="status">
                                                        This product has a limit of {productLimit} per customer.
                                                        {overConfiguredLimit && ` Your current quantity is above this limit. Reduce it to ${productLimit} or remove this item.`}
                                                    </p>
                                                )}
                                                <div className="customer-cart-quantity" aria-label={`Quantity for ${product.name || "product"}`}>
                                                    <button
                                                        type="button"
                                                        aria-label={`Decrease ${product.name || "product"} quantity`}
                                                        disabled={mutating || unavailable || item.quantity <= 1}
                                                        onClick={() => handleQuantityChange(
                                                            item.id,
                                                            getQuantityAfterDecrease(Number(item.quantity), productLimit),
                                                        )}
                                                    >
                                                        <Minus aria-hidden="true" />
                                                    </button>
                                                    <span aria-live="polite">{item.quantity}</span>
                                                    <button
                                                        type="button"
                                                        aria-label={`Increase ${product.name || "product"} quantity`}
                                                        disabled={mutating || unavailable || item.quantity >= productLimit || item.quantity >= MAX_CART_ITEM_QUANTITY}
                                                        onClick={() => handleQuantityChange(item.id, item.quantity + 1)}
                                                    >
                                                        <Plus aria-hidden="true" />
                                                    </button>
                                                </div>
                                                <button
                                                    className="customer-cart-remove-button"
                                                    type="button"
                                                    onClick={() => handleRemove(item.id)}
                                                    disabled={mutating}
                                                >
                                                    <Trash2 aria-hidden="true" />
                                                    Remove
                                                </button>
                                            </div>
                                        </div>

                                        <p className="customer-cart-subtotal" aria-label="Item subtotal">
                                            {formatPrice(productNoLongerAvailable ? null : item.item_subtotal)}
                                        </p>
                                    </article>
                                );
                            })}
                        </section>

                        <aside className="customer-cart-summary" aria-label="Cart summary">
                            <h2>Cart summary</h2>
                            <div className="customer-cart-total">
                                <span>Total</span>
                                <strong>{formatPrice(cart.total)}</strong>
                            </div>
                            <button className="customer-cart-checkout" type="button" disabled>
                                Checkout
                            </button>
                            <Link to="/shop">Continue shopping</Link>
                        </aside>
                    </div>
                )}

                {mutating && <p className="customer-cart-progress" role="status">Saving cart changes…</p>}
            </main>

            {clearDialogOpen && (
                <ClearCartDialog
                    busy={mutating}
                    error={error}
                    onCancel={closeClearDialog}
                    onConfirm={handleClearCart}
                />
            )}
        </MainLayout>
    );
}

export default CartPage;
