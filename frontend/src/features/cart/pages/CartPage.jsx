import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ImageOff, Minus, Plus, ShoppingBag, Trash2, X } from "lucide-react";

import CouponSection from "../../../components/common/CouponSection.jsx";
import LoadingSpinner from "../../../components/common/LoadingSpinner";
import MainLayout from "../../../layouts/storefront/MainLayout";
import { useCart } from "../../../context/CartContext.js";
import { getCheckoutShipping } from "../../../services/checkoutService.js";
import {
    clearSavedCouponCode,
    couponErrorMessage,
    getSavedCouponCode,
    previewCoupon,
    saveCouponCode,
} from "../../../services/couponService.js";
import { getWalletSummary } from "../../../services/walletService.js";
import { checkoutTotalPaise, decimalToPaise } from "../../../utils/checkout.js";
import {
    getProductQuantityLimit,
    getQuantityAfterDecrease,
    MAX_CART_ITEM_QUANTITY,
} from "../../../utils/productQuantityLimit.js";
import { getProductDetailsNavigationState } from "../../../utils/productNavigation.js";

import "./CartPage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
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
    const [shipping, setShipping] = useState(null);
    const [shippingError, setShippingError] = useState("");
    const [walletAvailable, setWalletAvailable] = useState(null);
    const [appliedCoupon, setAppliedCoupon] = useState(null);
    const [couponApplying, setCouponApplying] = useState(false);
    const [couponValidatedKey, setCouponValidatedKey] = useState("");
    const [couponError, setCouponError] = useState("");
    const [couponMessage, setCouponMessage] = useState("");

    const closeClearDialog = useCallback(() => setClearDialogOpen(false), []);

    const items = Array.isArray(cart?.items) ? cart.items : [];
    const itemCount = items.reduce((count, item) => count + Number(item.quantity || 0), 0);
    const hasCartItems = items.length > 0;
    const cartTotal = cart?.total ?? null;
    const shippingLoading = hasCartItems && shipping === null && !shippingError;
    const savedCouponCode = cart && hasCartItems ? getSavedCouponCode() : "";
    const savedCouponKey = savedCouponCode ? `${cartTotal}:${savedCouponCode}` : "";
    const isValidatingSavedCoupon = Boolean(
        savedCouponKey
        && couponValidatedKey !== savedCouponKey
        && (!appliedCoupon || appliedCoupon.code !== savedCouponCode || appliedCoupon.cartTotal !== cartTotal)
        && !couponError,
    );
    const couponBusy = couponApplying || isValidatingSavedCoupon;

    useEffect(() => {
        if (!hasCartItems) return undefined;
        let active = true;
        getCheckoutShipping()
            .then((amount) => {
                if (active) {
                    setShipping(amount);
                    setShippingError("");
                }
            })
            .catch(() => {
                if (active) {
                    setShipping(null);
                    setShippingError("Shipping unavailable");
                }
            });
        getWalletSummary()
            .then((response) => {
                if (!active) return;
                const available = response?.success ? response.wallet?.available_balance : null;
                setWalletAvailable(available ?? null);
            })
            .catch(() => {
                if (active) setWalletAvailable(null);
            });
        return () => { active = false; };
    }, [hasCartItems]);

    useEffect(() => {
        if (!cart) return undefined;
        if (!hasCartItems) {
            clearSavedCouponCode();
            return undefined;
        }
        const savedCode = getSavedCouponCode();
        if (!savedCode) return undefined;

        const controller = new AbortController();
        const requestKey = `${cartTotal}:${savedCode}`;
        let active = true;
        previewCoupon(savedCode, { signal: controller.signal })
            .then((response) => {
                if (!active) return;
                if (!response?.success || !response.coupon?.code) {
                    throw new Error(response?.message || "Coupon could not be validated.");
                }
                setAppliedCoupon({
                    code: response.coupon.code,
                    discountAmount: response.coupon.discount_amount,
                    summary: response.summary,
                    cartTotal,
                });
                setCouponError("");
            })
            .catch((requestError) => {
                if (
                    !active
                    || requestError?.name === "CanceledError"
                    || requestError?.code === "ERR_CANCELED"
                ) return;
                clearSavedCouponCode();
                setAppliedCoupon(null);
                setCouponMessage("");
                setCouponError(couponErrorMessage(requestError));
            })
            .finally(() => {
                if (active) setCouponValidatedKey(requestKey);
            });
        return () => {
            active = false;
            controller.abort();
        };
    }, [cart, cartTotal, hasCartItems]);

    const handleApplyCoupon = async (code) => {
        if (couponBusy || appliedCoupon?.code) return false;
        setCouponApplying(true);
        setCouponError("");
        setCouponMessage("");
        try {
            const response = await previewCoupon(code);
            if (!response?.success || !response.coupon?.code) {
                throw new Error(response?.message || "Coupon could not be applied.");
            }
            saveCouponCode(response.coupon.code);
            setAppliedCoupon({
                code: response.coupon.code,
                discountAmount: response.coupon.discount_amount,
                summary: response.summary,
                cartTotal,
            });
            setCouponMessage(response.message || `Coupon ${response.coupon.code} applied.`);
            return true;
        } catch (requestError) {
            setCouponError(couponErrorMessage(requestError));
            return false;
        } finally {
            setCouponApplying(false);
        }
    };

    const handleRemoveCoupon = () => {
        clearSavedCouponCode();
        setAppliedCoupon(null);
        setCouponError("");
        setCouponMessage("Coupon removed.");
    };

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
            if (items.length <= 1) {
                clearSavedCouponCode();
                setAppliedCoupon(null);
                setCouponValidatedKey("");
                setCouponError("");
                setCouponMessage("");
            }
        } catch {
            // Preserve the shared cart state when the request fails.
        }
    };

    const handleClearCart = async () => {
        clearError();
        try {
            await clearItems();
            clearSavedCouponCode();
            setAppliedCoupon(null);
            setCouponError("");
            setCouponMessage("");
            setClearDialogOpen(false);
        } catch {
            // Keep the dialog open to allow retry or cancellation.
        }
    };

    const handleImageError = (itemId) => {
        setFailedImages((current) => new Set(current).add(itemId));
    };

    const activeCoupon = hasCartItems && appliedCoupon && appliedCoupon.cartTotal === cartTotal
        ? appliedCoupon
        : null;
    const originalSubtotal = activeCoupon?.summary?.original_product_subtotal
        ?? cart?.original_subtotal
        ?? cart?.total;
    const productDiscountValue = Number(
        activeCoupon?.summary?.product_discount_total
        ?? cart?.product_discount_total
        ?? 0,
    );
    const hasProductDiscount = Number.isFinite(productDiscountValue) && productDiscountValue > 0;
    const offerDiscountValue = Number(
        activeCoupon?.summary?.offer_discount_total
        ?? cart?.offer_discount_total
        ?? 0,
    );
    const hasOfferDiscount = Number.isFinite(offerDiscountValue) && offerDiscountValue > 0;
    const discountedSubtotal = activeCoupon?.summary?.discounted_product_subtotal
        ?? cart?.total;
    const shippingAmount = activeCoupon?.summary?.shipping_amount_inclusive ?? shipping;
    const estimatedTotalPaise = activeCoupon?.summary?.estimated_total_before_wallet !== undefined
        ? decimalToPaise(activeCoupon.summary.estimated_total_before_wallet)
        : checkoutTotalPaise(cart?.total, shippingAmount);
    const walletAvailablePaise = decimalToPaise(walletAvailable);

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
                                                {formatPrice(productNoLongerAvailable ? null : (item.final_price ?? item.unit_price))} <span>each</span>
                                            </p>
                                            {!productNoLongerAvailable && item.active_offer?.name && (
                                                <p className="customer-cart-quantity-limit">
                                                    Offer: <strong>{item.active_offer.name}</strong>
                                                    {Number(item.offer_discount_total ?? 0) > 0
                                                        ? ` (−${formatPrice(item.offer_discount_total)})`
                                                        : ""}
                                                </p>
                                            )}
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
                            <div className="customer-cart-summary-rows">
                                <div className="customer-cart-summary-row">
                                    <span>Items</span>
                                    <strong>{itemCount} {itemCount === 1 ? "item" : "items"}</strong>
                                </div>
                                <div className="customer-cart-summary-row">
                                    <span>Product subtotal</span>
                                    <strong>{formatPrice(originalSubtotal)}</strong>
                                </div>
                                {hasProductDiscount && (
                                    <div className="customer-cart-summary-row is-discount">
                                        <span>Product discount</span>
                                        <strong>−{formatPrice(productDiscountValue)}</strong>
                                    </div>
                                )}
                                {hasOfferDiscount && (
                                    <div className="customer-cart-summary-row is-discount">
                                        <span>Offer discount</span>
                                        <strong>−{formatPrice(offerDiscountValue)}</strong>
                                    </div>
                                )}
                                {(hasProductDiscount || hasOfferDiscount) && (
                                    <div className="customer-cart-summary-row">
                                        <span>Discounted subtotal</span>
                                        <strong>{formatPrice(discountedSubtotal)}</strong>
                                    </div>
                                )}
                                {activeCoupon && (
                                    <div className="customer-cart-summary-row is-discount">
                                        <span>Coupon ({activeCoupon.code})</span>
                                        <strong>−{formatPrice(activeCoupon.discountAmount)}</strong>
                                    </div>
                                )}
                                <div className="customer-cart-summary-row">
                                    <span>Shipping (GST-inclusive)</span>
                                    <strong>
                                        {shippingLoading && shippingAmount === null
                                            ? "Loading…"
                                            : shippingAmount !== null
                                                ? formatPrice(shippingAmount)
                                                : shippingError || "Calculated at checkout"}
                                    </strong>
                                </div>
                                {walletAvailablePaise !== null && walletAvailablePaise > 0 && (
                                    <div className="customer-cart-summary-row is-note">
                                        <span>Wallet balance available</span>
                                        <strong>{formatPrice(walletAvailable)}</strong>
                                    </div>
                                )}
                            </div>
                            <CouponSection
                                appliedCoupon={activeCoupon}
                                applying={couponBusy}
                                disabled={mutating}
                                error={couponError}
                                message={couponMessage}
                                onApply={handleApplyCoupon}
                                onRemove={handleRemoveCoupon}
                                onClearFeedback={() => {
                                    setCouponError("");
                                    setCouponMessage("");
                                }}
                            />
                            <div className="customer-cart-total">
                                <span>{estimatedTotalPaise !== null ? "Estimated payable" : "Product total"}</span>
                                <strong>{estimatedTotalPaise !== null ? formatPrice(estimatedTotalPaise / 100) : formatPrice(cart.total)}</strong>
                            </div>
                            <p className="customer-cart-estimate-note">
                                Estimate only. Final coupon eligibility, shipping, Wallet contribution, and payable amount are validated at checkout.
                            </p>
                            <Link className="customer-cart-checkout" to="/checkout">
                                Checkout
                            </Link>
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
