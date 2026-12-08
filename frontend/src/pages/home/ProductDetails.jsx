import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ChevronLeft, ChevronRight, Heart, ImageOff, RotateCcw, X } from "lucide-react";

import MainLayout from "../../components/layout/MainLayout";
import { useAuth } from "../../context/AuthContext";
import { useCart } from "../../context/CartContext.js";
import { useWishlist } from "../../context/WishlistContext.js";
import { getAuthSessionVersion } from "../../services/authSession.js";
import { getCustomerProduct } from "../../services/customerProductService";
import { addToCartAndSyncWishlist } from "../../utils/cartWishlistSync.js";

import "./ProductDetails.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatPrice = (price) => {
    const numericPrice = Number(price);
    return Number.isFinite(numericPrice) ? currencyFormatter.format(numericPrice) : "Price unavailable";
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

const getErrorMessage = (error) => {
    const data = error.response?.data;
    return data?.message || data?.detail || error.message || "Product details could not be loaded.";
};

const getWishlistErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error.message || "Could not update your wishlist.";
};

function ProductImageFallback() {
    return (
        <span className="product-detail-image-fallback">
            <ImageOff aria-hidden="true" />
            <span>Image unavailable</span>
        </span>
    );
}

function RelatedProductCard({ product }) {
    const images = Array.isArray(product.images) ? product.images : [];
    const image = images.find((item) => item.is_primary) || images[0];
    const imageUrl = getImageUrl(image?.image);
    const [imageFailed, setImageFailed] = useState(false);

    return (
        <article className="product-detail-related-card">
            <Link to={`/product/${encodeURIComponent(product.slug)}`} aria-label={`View ${product.name}`}>
                <div className="product-detail-related-image">
                    {imageUrl && !imageFailed ? (
                        <img src={imageUrl} alt={image?.alt_text || product.name} loading="lazy" onError={() => setImageFailed(true)} />
                    ) : <ProductImageFallback />}
                </div>
                <h3>{product.name}</h3>
                <p>{formatPrice(product.price)}</p>
            </Link>
        </article>
    );
}

function ProductDetails() {
    const { slug = "" } = useParams();
    const navigate = useNavigate();
    const location = useLocation();
    const { isAuthenticated, user, loading: authLoading } = useAuth();
    const { addItem, mutating } = useCart();
    const {
        items: wishlistItems,
        loading: wishlistLoading,
        mutating: wishlistMutating,
        addItem: addWishlistItem,
        removeItem: removeWishlistItem,
    } = useWishlist();
    const [retryVersion, setRetryVersion] = useState(0);
    const [settledRequestKey, setSettledRequestKey] = useState("");
    const [detailState, setDetailState] = useState(null);
    const [errorState, setErrorState] = useState(null);
    const [selectedImage, setSelectedImage] = useState(null);
    const [failedImages, setFailedImages] = useState(() => new Set());
    const [zoomOpen, setZoomOpen] = useState(false);
    const [addPending, setAddPending] = useState(false);
    const [addMessage, setAddMessage] = useState("");
    const [addError, setAddError] = useState("");
    const addPendingRef = useRef(false);
    const [wishlistPending, setWishlistPending] = useState(false);
    const [wishlistMessage, setWishlistMessage] = useState("");
    const [wishlistError, setWishlistError] = useState("");
    const wishlistPendingRef = useRef(false);
    const [wishlistRemovalFailure, setWishlistRemovalFailure] = useState(null);
    const [wishlistRemovalPending, setWishlistRemovalPending] = useState(false);
    const wishlistRemovalPendingRef = useRef(false);
    const zoomDialogRef = useRef(null);
    const zoomCloseRef = useRef(null);
    const zoomOpenerRef = useRef(null);
    const requestKey = JSON.stringify([slug, retryVersion]);
    const loading = settledRequestKey !== requestKey;
    const product = detailState?.slug === slug ? detailState.product : null;
    const requestError = errorState?.slug === slug ? errorState.error : null;
    const images = useMemo(() => (Array.isArray(product?.images) ? product.images : []), [product]);
    const selectedImageId = selectedImage?.slug === slug ? selectedImage.id : null;
    const selectedIndex = selectedImageId
        ? Math.max(0, images.findIndex((image) => image.id === selectedImageId))
        : Math.max(0, images.findIndex((image) => image.is_primary));
    const activeImage = images[selectedIndex] || images.find((image) => image.is_primary) || images[0] || null;
    const activeImageUrl = getImageUrl(activeImage?.image);
    const activeImageFailed = activeImage && failedImages.has(`${slug}:${activeImage.id}`);
    const savedItem = product
        ? wishlistItems.find((item) => item.product_id === product.id)
        : null;
    const customerSession = isAuthenticated && user?.role === "customer";

    const handleAddToCart = async () => {
        if (!isAuthenticated || user?.role !== "customer") {
            navigate("/login");
            return;
        }
        if (
            !product
            || addPendingRef.current
            || mutating
            || product.availability !== "in_stock"
            || (customerSession && wishlistLoading)
            || (customerSession && wishlistMutating)
            || wishlistRemovalFailure?.itemId === savedItem?.id
        ) return;

        addPendingRef.current = true;
        setAddPending(true);
        setAddMessage("");
        setAddError("");
        setWishlistMessage("");
        setWishlistError("");
        setWishlistRemovalFailure(null);
        const sessionVersion = getAuthSessionVersion();
        try {
            const result = await addToCartAndSyncWishlist({
                productId: product.id,
                wishlistItemId: customerSession ? savedItem?.id : null,
                availability: product.availability,
                addToCart: addItem,
                removeFromWishlist: removeWishlistItem,
            });
            if (sessionVersion !== getAuthSessionVersion()) return;
            setAddMessage(result.wishlistRemoved
                ? "Added to cart and removed from your wishlist."
                : result.cartResponse.message || "Added to cart.");
            if (result.wishlistError) {
                setWishlistRemovalFailure({
                    itemId: savedItem.id,
                    message: getWishlistErrorMessage(result.wishlistError),
                });
                setAddMessage("Added to cart, but it could not be removed from your wishlist.");
            }
        } catch (error) {
            if (sessionVersion !== getAuthSessionVersion()) return;
            const data = error.response?.data;
            const fieldErrors = data?.errors
                ? Object.values(data.errors).flat().filter(Boolean).join(" ")
                : "";
            setAddError(fieldErrors || data?.message || data?.detail || error.message || "Could not add this item to your cart.");
        } finally {
            addPendingRef.current = false;
            setAddPending(false);
        }
    };

    const handleRetryWishlistRemoval = async () => {
        if (!wishlistRemovalFailure || wishlistRemovalPendingRef.current || wishlistMutating) return;
        wishlistRemovalPendingRef.current = true;
        setWishlistRemovalPending(true);
        const sessionVersion = getAuthSessionVersion();
        try {
            const response = await removeWishlistItem(wishlistRemovalFailure.itemId);
            if (sessionVersion !== getAuthSessionVersion()) return;
            if (!response?.success) throw new Error(response?.message || "Wishlist removal was not confirmed.");
            setWishlistRemovalFailure(null);
            setWishlistMessage("Removed from your wishlist.");
        } catch (error) {
            if (sessionVersion !== getAuthSessionVersion()) return;
            const data = error.response?.data;
            const fieldErrors = data?.errors
                ? Object.values(data.errors).flat().filter(Boolean).join(" ")
                : "";
            setWishlistRemovalFailure((current) => current && ({
                ...current,
                message: fieldErrors || data?.message || data?.detail || error.message || "Could not remove the item from your wishlist.",
            }));
        } finally {
            wishlistRemovalPendingRef.current = false;
            setWishlistRemovalPending(false);
        }
    };

    const handleWishlistToggle = async () => {
        if (!product || authLoading) return;
        if (!customerSession) {
            if (isAuthenticated && user?.role === "admin") {
                navigate("/admin/dashboard");
            } else if (!isAuthenticated) {
                navigate("/login", { state: { from: location } });
            }
            return;
        }
        if (wishlistLoading || wishlistMutating || wishlistPendingRef.current) return;

        wishlistPendingRef.current = true;
        setWishlistPending(true);
        setWishlistMessage("");
        setWishlistError("");
        try {
            const response = savedItem
                ? await removeWishlistItem(savedItem.id)
                : await addWishlistItem(product.id);
            if (response) {
                setWishlistMessage(response.message || (savedItem ? "Removed from wishlist." : "Added to wishlist."));
            }
        } catch (error) {
            const data = error.response?.data;
            const fieldErrors = data?.errors
                ? Object.values(data.errors).flat().filter(Boolean).join(" ")
                : "";
            setWishlistError(fieldErrors || data?.message || data?.detail || error.message || "Could not update your wishlist.");
        } finally {
            wishlistPendingRef.current = false;
            setWishlistPending(false);
        }
    };

    useEffect(() => {
        const controller = new AbortController();
        getCustomerProduct(slug, { signal: controller.signal })
            .then((response) => {
                if (!response?.success || !response.product || response.product.slug !== slug) {
                    throw new Error(response?.message || "The product response was invalid.");
                }
                setDetailState({ slug, product: response.product, relatedProducts: response.related_products || [] });
                setErrorState(null);
            })
            .catch((error) => {
                if (!controller.signal.aborted) setErrorState({ slug, error });
            })
            .finally(() => {
                if (!controller.signal.aborted) setSettledRequestKey(requestKey);
            });

        return () => controller.abort();
    }, [slug, retryVersion, requestKey]);

    useEffect(() => {
        if (!zoomOpen) return undefined;
        const openerElement = zoomOpenerRef.current;
        zoomCloseRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape") setZoomOpen(false);
            if (event.key === "ArrowLeft" && images.length > 1) {
                const nextIndex = (selectedIndex - 1 + images.length) % images.length;
                setSelectedImage({ slug, id: images[nextIndex].id });
            }
            if (event.key === "ArrowRight" && images.length > 1) {
                const nextIndex = (selectedIndex + 1) % images.length;
                setSelectedImage({ slug, id: images[nextIndex].id });
            }
            if (event.key === "Tab") {
                const focusable = zoomDialogRef.current?.querySelectorAll("button:not([disabled])") || [];
                const first = focusable[0];
                const last = focusable[focusable.length - 1];
                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last?.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first?.focus();
                }
            }
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            openerElement?.focus();
        };
    }, [zoomOpen, images, selectedIndex, slug]);

    const selectImage = (index) => {
        if (images[index]) setSelectedImage({ slug, id: images[index].id });
    };

    const moveImage = (direction) => {
        if (images.length < 2) return;
        selectImage((selectedIndex + direction + images.length) % images.length);
    };

    const handleImageError = (imageId) => {
        setFailedImages((current) => new Set(current).add(`${slug}:${imageId}`));
    };

    if (loading) {
        return (
            <MainLayout>
                <main className="product-detail-page" aria-busy="true">
                    <p className="product-detail-breadcrumb"><Link to="/shop">Shop</Link> / Loading product</p>
                    <div className="product-detail-loading" role="status">Loading product details...</div>
                </main>
            </MainLayout>
        );
    }

    if (requestError) {
        const isNotFound = requestError.response?.status === 404;
        return (
            <MainLayout>
                <main className="product-detail-page">
                    <section className="product-detail-state" role={isNotFound ? "status" : "alert"}>
                        <h1>{isNotFound ? "Product not found" : "Product details unavailable"}</h1>
                        <p>{isNotFound ? "This product may no longer be available." : getErrorMessage(requestError)}</p>
                        {!isNotFound && (
                            <button type="button" onClick={() => setRetryVersion((version) => version + 1)}>
                                <RotateCcw aria-hidden="true" /> Retry
                            </button>
                        )}
                        <Link className="product-detail-button-link" to="/shop">Back to shop</Link>
                    </section>
                </main>
            </MainLayout>
        );
    }

    const relatedProducts = detailState?.slug === slug ? detailState.relatedProducts : [];

    return (
        <MainLayout>
            <main className="product-detail-page">
                <nav className="product-detail-breadcrumb" aria-label="Breadcrumb">
                    <Link to="/shop">Shop</Link>
                    <span aria-hidden="true">/</span>
                    {product.category?.name && <span>{product.category.name}</span>}
                    <span aria-hidden="true">/</span>
                    <span aria-current="page">{product.name}</span>
                </nav>

                <section className="product-detail-layout">
                    <div className="product-detail-gallery">
                        <div className="product-detail-main-image">
                            {activeImageUrl && !activeImageFailed ? (
                                <img
                                    src={activeImageUrl}
                                    alt={activeImage?.alt_text || product.name}
                                    onError={() => handleImageError(activeImage.id)}
                                />
                            ) : <ProductImageFallback />}
                            {activeImageUrl && !activeImageFailed && (
                                <button
                                    ref={zoomOpenerRef}
                                    className="product-detail-zoom-button"
                                    type="button"
                                    onClick={() => setZoomOpen(true)}
                                    aria-label="Zoom product image"
                                >
                                    Inspect image
                                </button>
                            )}
                            {images.length > 1 && (
                                <>
                                    <button className="product-detail-gallery-arrow previous" type="button" onClick={() => moveImage(-1)} aria-label="Previous image">
                                        <ChevronLeft aria-hidden="true" />
                                    </button>
                                    <button className="product-detail-gallery-arrow next" type="button" onClick={() => moveImage(1)} aria-label="Next image">
                                        <ChevronRight aria-hidden="true" />
                                    </button>
                                </>
                            )}
                        </div>
                        {images.length > 1 && (
                            <div className="product-detail-thumbnails" aria-label="Product image thumbnails">
                                {images.map((image, index) => {
                                    const imageUrl = getImageUrl(image.image);
                                    const isSelected = image.id === activeImage?.id;
                                    const imageFailed = failedImages.has(`${slug}:${image.id}`);
                                    return (
                                        <button
                                            key={image.id}
                                            type="button"
                                            className={isSelected ? "selected" : ""}
                                            onClick={() => selectImage(index)}
                                            aria-label={`Show image ${index + 1}${image.is_primary ? ", primary image" : ""}`}
                                            aria-pressed={isSelected}
                                        >
                                            {imageUrl && !imageFailed
                                                ? <img src={imageUrl} alt="" loading="lazy" onError={() => handleImageError(image.id)} />
                                                : <ProductImageFallback />}
                                        </button>
                                    );
                                })}
                            </div>
                        )}
                    </div>

                    <div className="product-detail-information">
                        {product.category?.name && <p className="product-detail-category">{product.category.name}</p>}
                        <h1>{product.name}</h1>
                        <p className="product-detail-price">{formatPrice(product.price)}</p>
                        <p className={`product-detail-availability ${product.availability === "out_of_stock" ? "unavailable" : ""}`}>
                            {product.availability === "out_of_stock" ? "Currently unavailable" : "In stock"}
                        </p>
                        <button
                            className="product-detail-add-button"
                            type="button"
                            onClick={handleAddToCart}
                            disabled={product.availability !== "in_stock" || addPending || mutating || (customerSession && (wishlistLoading || wishlistMutating)) || wishlistRemovalFailure?.itemId === savedItem?.id}
                            aria-label={`Add ${product.name} to cart`}
                        >
                            {addPending ? "Adding…" : product.availability === "in_stock" ? "Add to cart" : "Out of stock"}
                        </button>
                        {addMessage && <p className="product-detail-cart-feedback" role="status">{addMessage}</p>}
                        {addError && <p className="product-detail-cart-error" role="alert">{addError}</p>}
                        {wishlistRemovalFailure && wishlistRemovalFailure.itemId === savedItem?.id && (
                            <div className="product-detail-wishlist-error" role="alert">
                                <p>{wishlistRemovalFailure.message}</p>
                                <button
                                    className="product-detail-wishlist-retry"
                                    type="button"
                                    onClick={handleRetryWishlistRemoval}
                                    disabled={wishlistRemovalPending || wishlistMutating}
                                >
                                    {wishlistRemovalPending ? "Removing…" : "Retry wishlist removal"}
                                </button>
                            </div>
                        )}
                        {(!isAuthenticated || user?.role === "customer") && (
                            <button
                                className="product-detail-wishlist-button"
                                type="button"
                                onClick={handleWishlistToggle}
                                disabled={authLoading || wishlistLoading || wishlistMutating || wishlistPending || addPending || mutating}
                                aria-label={savedItem ? `Remove ${product.name} from wishlist` : `Add ${product.name} to wishlist`}
                                aria-pressed={Boolean(savedItem)}
                                aria-busy={wishlistPending}
                            >
                                <Heart aria-hidden="true" fill={savedItem ? "currentColor" : "none"} />
                                {authLoading || (customerSession && wishlistLoading)
                                    ? "Loading wishlist…"
                                    : wishlistPending
                                        ? (savedItem ? "Removing…" : "Saving…")
                                        : savedItem ? "Saved" : "Save to wishlist"}
                            </button>
                        )}
                        {wishlistMessage && <p className="product-detail-wishlist-feedback" role="status">{wishlistMessage}</p>}
                        {wishlistError && <p className="product-detail-wishlist-error" role="alert">{wishlistError}</p>}
                        {product.description && <p className="product-detail-description">{product.description}</p>}
                    </div>
                </section>

                <section className="product-detail-related" aria-labelledby="related-products-heading">
                    <h2 id="related-products-heading">You may also like</h2>
                    {relatedProducts.length ? (
                        <div className="product-detail-related-grid">
                            {relatedProducts.map((relatedProduct) => (
                                <RelatedProductCard key={relatedProduct.id} product={relatedProduct} />
                            ))}
                        </div>
                    ) : <p className="product-detail-no-related">No related products are available right now.</p>}
                </section>
            </main>

            {zoomOpen && activeImageUrl && !activeImageFailed && (
                <div
                    className="product-detail-zoom-backdrop"
                    onMouseDown={(event) => { if (event.target === event.currentTarget) setZoomOpen(false); }}
                >
                    <section ref={zoomDialogRef} className="product-detail-zoom-dialog" role="dialog" aria-modal="true" aria-label={`Image of ${product.name}`}>
                        <button ref={zoomCloseRef} className="product-detail-zoom-close" type="button" onClick={() => setZoomOpen(false)} aria-label="Close image zoom">
                            <X aria-hidden="true" />
                        </button>
                        {images.length > 1 && (
                            <button className="product-detail-zoom-arrow previous" type="button" onClick={() => moveImage(-1)} aria-label="Previous image">
                                <ChevronLeft aria-hidden="true" />
                            </button>
                        )}
                        <img src={activeImageUrl} alt={activeImage?.alt_text || product.name} />
                        {images.length > 1 && (
                            <button className="product-detail-zoom-arrow next" type="button" onClick={() => moveImage(1)} aria-label="Next image">
                                <ChevronRight aria-hidden="true" />
                            </button>
                        )}
                    </section>
                </div>
            )}
        </MainLayout>
    );
}

export default ProductDetails;
