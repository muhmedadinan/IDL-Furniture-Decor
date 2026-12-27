import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Heart, ImageOff } from "lucide-react";

import LoadingSpinner from "../../../components/common/LoadingSpinner";
import WishlistIconButton from "../../../components/common/WishlistIconButton";
import MainLayout from "../../../layouts/storefront/MainLayout";
import { useCart } from "../../../context/CartContext.js";
import { useWishlist } from "../../../context/WishlistContext.js";
import { addAvailableProductToCart } from "../../../utils/cartWishlistSync.js";
import { getProductDetailsNavigationState } from "../../../utils/productNavigation.js";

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

const getProductDetailsPath = (slug) => {
    if (typeof slug !== "string") return null;
    const normalizedSlug = slug.trim();
    if (!/^[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*$/.test(normalizedSlug)) return null;
    return `/product/${encodeURIComponent(normalizedSlug)}`;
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
    const location = useLocation();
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
    const [pendingCartItemId, setPendingCartItemId] = useState(null);
    const cartPendingRef = useRef(false);

    const handleRetry = () => loadWishlist().catch(() => {});

    const handleRemove = async (itemId) => {
        clearError();
        try {
            await removeItem(itemId);
        } catch {
            // WishlistContext displays operation errors and retains the item for retry.
        }
    };

    const handleAddToCart = async (item) => {
        if (
            item.availability !== "in_stock"
            || !item.product
            || cartMutating
            || wishlistMutating
            || cartPendingRef.current
        ) return;

        cartPendingRef.current = true;
        setPendingCartItemId(item.id);
        try {
            await addAvailableProductToCart({
                productId: item.product.id,
                availability: item.availability,
                addToCart: addCartItem,
            });
        } catch {
            // CartContext displays operation errors through the shared toast system.
        } finally {
            cartPendingRef.current = false;
            setPendingCartItemId(null);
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
                            const productDetailsPath = product ? getProductDetailsPath(product.slug) : null;

                            return (
                                <article className="customer-wishlist-item" key={item.id}>
                                    <div className="customer-wishlist-item-image">
                                        {productDetailsPath ? (
                                            <Link
                                                className="customer-wishlist-product-image-link"
                                                to={productDetailsPath}
                                                state={getProductDetailsNavigationState(location)}
                                                aria-label={`View ${product.name || "product"} details`}
                                            >
                                                <WishlistImage
                                                    item={item}
                                                    product={product}
                                                    imageFailed={imageFailed}
                                                    onImageError={handleImageError}
                                                />
                                            </Link>
                                        ) : (
                                            <WishlistImage
                                                item={item}
                                                product={product}
                                                imageFailed={imageFailed}
                                                onImageError={handleImageError}
                                            />
                                        )}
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
                                                <h3>{productDetailsPath
                                                    ? <Link className="customer-wishlist-product-link" to={productDetailsPath} state={getProductDetailsNavigationState(location)}>{product.name}</Link>
                                                    : product.name}</h3>
                                                <p className="customer-wishlist-price">{formatPrice(product.price)}</p>
                                                <span className={`customer-wishlist-status ${outOfStock ? "out-of-stock" : "in-stock"}`}>
                                                    {outOfStock ? "Out of stock" : "In stock"}
                                                </span>
                                            </>
                                        )}

                                        <div className="customer-wishlist-actions">
                                            {!unavailable && (
                                                <button
                                                    className="customer-wishlist-add-button"
                                                    type="button"
                                                    onClick={() => handleAddToCart(item)}
                                                    disabled={item.availability !== "in_stock" || addPending || cartMutating || pendingCartItemId !== null}
                                                    aria-label={`Add ${product.name} to cart`}
                                                >
                                                    {addPending ? "Adding…" : outOfStock ? "Out of stock" : "Add to cart"}
                                                </button>
                                            )}
                                            <WishlistIconButton
                                                className="customer-wishlist-remove-button"
                                                isSaved
                                                onClick={() => handleRemove(item.id)}
                                                disabled={wishlistMutating || cartMutating || pendingCartItemId !== null}
                                                busy={wishlistMutating && mutatingItemId === item.id}
                                            />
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
