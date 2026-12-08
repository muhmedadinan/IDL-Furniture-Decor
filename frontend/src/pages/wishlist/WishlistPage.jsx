import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Heart, ImageOff, Trash2 } from "lucide-react";

import LoadingSpinner from "../../components/common/LoadingSpinner";
import MainLayout from "../../components/layout/MainLayout";
import { useCart } from "../../context/CartContext.js";
import { useWishlist } from "../../context/WishlistContext.js";
import { getAuthSessionVersion } from "../../services/authSession.js";
import { addToCartAndSyncWishlist } from "../../utils/cartWishlistSync.js";

import "./WishlistPage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatPrice = (price) => {
    const numericPrice = Number(price);
    return Number.isFinite(numericPrice) ? currencyFormatter.format(numericPrice) : "Price unavailable";
};

const getErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error.message || "Cart request failed.";
};

const getImageUrl = (image) => {
    if (!image) return "";
    try {
        if (/^https?:\/\//i.test(image)) return new URL(image).href;
        const apiBaseUrl = import.meta.env.VITE_API_BASE_URL;
        return apiBaseUrl ? new URL(image, `${new URL(apiBaseUrl).origin}/`).href : image;
    } catch {
        return image;
    }
};

function WishlistImage({ item, product, imageFailed, onImageError }) {
    const images = Array.isArray(product?.images) ? product.images : [];
    const image = images.find((candidate) => candidate.is_primary) || images[0];
    const imageUrl = getImageUrl(image?.image);

    if (imageUrl && !imageFailed) {
        return (
            <img
                src={imageUrl}
                alt={image?.alt_text || product?.name || "Saved product"}
                loading="lazy"
                onError={() => onImageError(item.id)}
            />
        );
    }

    return (
        <span className="customer-wishlist-image-fallback">
            <ImageOff aria-hidden="true" />
            <span>{product ? "Image unavailable" : "Product unavailable"}</span>
        </span>
    );
}

function WishlistPage() {
    const { addItem: addCartItem, mutating: cartMutating } = useCart();
    const {
        items,
        loading,
        error,
        itemCount,
        mutating: wishlistMutating,
        mutatingItemId,
        loadWishlist,
        removeItem,
        clearError,
    } = useWishlist();
    const [failedImages, setFailedImages] = useState(() => new Set());
    const [cartNotice, setCartNotice] = useState("");
    const [cartError, setCartError] = useState("");
    const [syncFailure, setSyncFailure] = useState(null);
    const [pendingCartItemId, setPendingCartItemId] = useState(null);
    const [retryRemovalPending, setRetryRemovalPending] = useState(false);
    const cartPendingRef = useRef(false);
    const retryRemovalPendingRef = useRef(false);

    const handleRetry = () => loadWishlist().catch(() => {});

    const handleRemove = async (itemId) => {
        clearError();
        try {
            await removeItem(itemId);
        } catch {
            // Keep the item visible and let the customer retry.
        }
    };

    const handleAddToCart = async (item) => {
        if (
            item.availability !== "in_stock"
            || !item.product
            || cartMutating
            || wishlistMutating
            || cartPendingRef.current
            || syncFailure?.itemId === item.id
        ) return;

        cartPendingRef.current = true;
        setPendingCartItemId(item.id);
        setCartNotice("");
        setCartError("");
        setSyncFailure(null);
        const sessionVersion = getAuthSessionVersion();
        try {
            const result = await addToCartAndSyncWishlist({
                productId: item.product.id,
                wishlistItemId: item.id,
                availability: item.availability,
                addToCart: addCartItem,
                removeFromWishlist: removeItem,
            });
            if (sessionVersion !== getAuthSessionVersion()) return;

            if (result.wishlistRemoved) {
                setCartNotice("Added to cart and removed from your wishlist.");
            } else if (result.wishlistError) {
                const message = getErrorMessage(result.wishlistError);
                setCartNotice("Added to cart, but this item could not be removed from your wishlist.");
                setSyncFailure({ itemId: item.id, message });
            } else {
                setCartNotice(result.cartResponse.message || "Added to cart.");
            }
        } catch (requestError) {
            if (sessionVersion !== getAuthSessionVersion()) return;
            setCartError(getErrorMessage(requestError));
        } finally {
            cartPendingRef.current = false;
            setPendingCartItemId(null);
        }
    };

    const handleRetryRemoval = async (itemId) => {
        if (!syncFailure || syncFailure.itemId !== itemId || retryRemovalPendingRef.current || wishlistMutating) return;
        retryRemovalPendingRef.current = true;
        setRetryRemovalPending(true);
        const sessionVersion = getAuthSessionVersion();
        try {
            const response = await removeItem(itemId);
            if (sessionVersion !== getAuthSessionVersion()) return;
            if (!response?.success) throw new Error(response?.message || "Wishlist removal was not confirmed.");
            setSyncFailure(null);
            setCartNotice("The item was removed from your wishlist.");
        } catch (requestError) {
            if (sessionVersion !== getAuthSessionVersion()) return;
            setSyncFailure({ itemId, message: getErrorMessage(requestError) });
        } finally {
            retryRemovalPendingRef.current = false;
            setRetryRemovalPending(false);
        }
    };

    const handleImageError = (itemId) => {
        setFailedImages((current) => new Set(current).add(itemId));
    };

    return (
        <MainLayout>
            <main className="customer-wishlist-page" aria-busy={loading || wishlistMutating || cartMutating || pendingCartItemId !== null}>
                <header className="customer-wishlist-heading">
                    <p className="customer-wishlist-eyebrow">IDL FURNITURE &amp; DECOR</p>
                    <h1>Your wishlist</h1>
                    <p>Keep the pieces you love in one place.</p>
                </header>

                {cartNotice && <p className="customer-wishlist-cart-notice" role="status">{cartNotice}</p>}
                {cartError && <p className="customer-wishlist-cart-error" role="alert">{cartError}</p>}

                {error && (
                    <div className="customer-wishlist-error" role="alert">
                        <p>{error}</p>
                        <button type="button" onClick={handleRetry} disabled={loading || wishlistMutating}>
                            Try again
                        </button>
                    </div>
                )}

                {loading && items.length > 0 && (
                    <p className="customer-wishlist-progress" role="status">Refreshing your wishlist…</p>
                )}

                {loading && items.length === 0 ? (
                    <div className="customer-wishlist-loading">
                        <LoadingSpinner message="Loading your wishlist…" />
                    </div>
                ) : error && items.length === 0 ? (
                    <section className="customer-wishlist-empty" role="status">
                        <Heart aria-hidden="true" />
                        <h2>Your wishlist could not be loaded</h2>
                        <p>Check your connection and try again.</p>
                        <button className="customer-wishlist-primary-button" type="button" onClick={handleRetry} disabled={loading}>
                            Try again
                        </button>
                    </section>
                ) : items.length === 0 ? (
                    <section className="customer-wishlist-empty" role="status">
                        <Heart aria-hidden="true" />
                        <h2>Your wishlist is empty</h2>
                        <p>Save products from the shop to find them here later.</p>
                        <Link className="customer-wishlist-primary-link" to="/shop">
                            Explore the collection
                        </Link>
                    </section>
                ) : (
                    <section className="customer-wishlist-list" aria-labelledby="customer-wishlist-items-heading">
                        <div className="customer-wishlist-list-heading">
                            <h2 id="customer-wishlist-items-heading">Saved items ({itemCount})</h2>
                            <Link to="/shop">Continue shopping</Link>
                        </div>

                        {items.map((item) => {
                            const product = item.product;
                            const unavailable = item.availability === "unavailable" || !product;
                            const outOfStock = item.availability === "out_of_stock";
                            const imageFailed = failedImages.has(item.id);
                            const addPending = pendingCartItemId === item.id;

                            return (
                                <article className="customer-wishlist-item" key={item.id}>
                                    <div className="customer-wishlist-item-image">
                                        <WishlistImage
                                            item={item}
                                            product={product}
                                            imageFailed={imageFailed}
                                            onImageError={handleImageError}
                                        />
                                    </div>

                                    <div className="customer-wishlist-item-info">
                                        {unavailable ? (
                                            <>
                                                <span className="customer-wishlist-status unavailable">Unavailable</span>
                                                <h3>Saved product</h3>
                                                <p className="customer-wishlist-unavailable-copy">
                                                    This product is no longer available to view.
                                                </p>
                                            </>
                                        ) : (
                                            <>
                                                {product.category?.name && (
                                                    <p className="customer-wishlist-category">{product.category.name}</p>
                                                )}
                                                <h3><Link className="customer-wishlist-product-link" to={`/product/${encodeURIComponent(product.slug)}`}>{product.name}</Link></h3>
                                                <p className="customer-wishlist-price">{formatPrice(product.price)}</p>
                                                <span className={`customer-wishlist-status ${outOfStock ? "out-of-stock" : "in-stock"}`}>
                                                    {outOfStock ? "Out of stock" : "In stock"}
                                                </span>
                                            </>
                                        )}

                                        {syncFailure?.itemId === item.id && (
                                            <div className="customer-wishlist-sync-error" role="alert">
                                                <p>
                                                    The product was added to your cart, but it remains in your wishlist.
                                                    {syncFailure.message ? ` ${syncFailure.message}` : ""}
                                                </p>
                                                <button
                                                    className="customer-wishlist-retry-removal"
                                                    type="button"
                                                    onClick={() => handleRetryRemoval(item.id)}
                                                    disabled={retryRemovalPending || wishlistMutating}
                                                >
                                                    {retryRemovalPending ? "Removing…" : "Retry wishlist removal"}
                                                </button>
                                            </div>
                                        )}

                                        <div className="customer-wishlist-actions">
                                            {!unavailable && (
                                                <button
                                                    className="customer-wishlist-add-button"
                                                    type="button"
                                                    onClick={() => handleAddToCart(item)}
                                                    disabled={item.availability !== "in_stock" || addPending || cartMutating || wishlistMutating || pendingCartItemId !== null || syncFailure?.itemId === item.id}
                                                    aria-label={`Add ${product.name} to cart`}
                                                >
                                                    {addPending ? "Adding…" : outOfStock ? "Out of stock" : "Add to cart"}
                                                </button>
                                            )}
                                            <button
                                                className="customer-wishlist-remove-button"
                                                type="button"
                                                onClick={() => handleRemove(item.id)}
                                                disabled={wishlistMutating || cartMutating || pendingCartItemId !== null}
                                                aria-label={`Remove ${product?.name || "unavailable product"} from wishlist`}
                                            >
                                                <Trash2 aria-hidden="true" />
                                                {wishlistMutating && mutatingItemId === item.id ? "Removing…" : "Remove"}
                                            </button>
                                        </div>
                                    </div>
                                </article>
                            );
                        })}
                    </section>
                )}

                {wishlistMutating && (
                    <p className="customer-wishlist-progress" role="status">Updating your wishlist…</p>
                )}
            </main>
        </MainLayout>
    );
}

export default WishlistPage;
