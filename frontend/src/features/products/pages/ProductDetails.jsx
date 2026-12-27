import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ChevronLeft, ChevronRight, ImageOff, RotateCcw, X } from "lucide-react";

import MainLayout from "../../../layouts/storefront/MainLayout";
import WishlistIconButton from "../../../components/common/WishlistIconButton";
import ProductPurchaseControls from "./ProductPurchaseControls.jsx";
import { useAuth } from "../../../context/AuthContext";
import { useCart } from "../../../context/CartContext.js";
import { useWishlist } from "../../../context/WishlistContext.js";
import { getCustomerProduct } from "../../../services/customerProductService";
import { addAvailableProductToCart } from "../../../utils/cartWishlistSync.js";
import { getProductReturnDestination, getProductReturnLabel } from "../../../utils/productNavigation.js";
import {
    clearProductImageMagnifier,
    isProductImageMagnifierVisible,
    updateProductImageMagnifierFromPointer,
} from "../../../utils/productImageMagnifier.js";
import {
    getContainedImageBounds,
    getContainedImageSize,
    getNormalizedImagePoint,
    getZoomCanvasLayout,
    toggleProductImageViewerZoom,
} from "../../../utils/productImageViewer.js";
import { toggleWishlistItem } from "../../../utils/wishlistToggle.js";
import { getCustomerStockMessage, getLowStockWarning } from "../../../utils/customerStockMessage.js";
import {
    getBuyNowQuantityLimit,
    getBuyNowReturnLocation,
    isValidBuyNowQuantity,
    startBuyNowCheckout,
} from "../../../utils/buyNow.js";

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

const getCartActionErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error.message || "The cart could not be updated. Please try again.";
};

const readViewerViewport = () => (typeof window === "undefined"
    ? { width: 1024, height: 768 }
    : { width: window.innerWidth, height: window.innerHeight });

const getQuantityFromSearch = (search) => {
    const value = new URLSearchParams(search).get("quantity");
    return /^\d+$/.test(value || "") && Number(value) >= 1 && Number(value) <= 99 ? value : "1";
};

function ProductImageFallback() {
    return (
        <span className="product-detail-image-fallback">
            <ImageOff aria-hidden="true" />
            <span>Image unavailable</span>
        </span>
    );
}

function RelatedProductCard({ product, returnTo }) {
    const images = Array.isArray(product.images) ? product.images : [];
    const image = images.find((item) => item.is_primary) || images[0];
    const imageUrl = getImageUrl(image?.image);
    const [imageFailed, setImageFailed] = useState(false);
    const finalPrice = product.final_price ?? product.selling_price ?? product.price;
    const totalSavings = Number(product.total_savings ?? product.savings_per_unit ?? 0);
    const hasOfferDiscount = Number.isFinite(totalSavings) && totalSavings > 0;
    const displayPercent = Number(product.display_discount_percentage ?? product.discount_percentage ?? 0);

    return (
        <article className="product-detail-related-card">
            <Link to={`/product/${encodeURIComponent(product.slug)}`} state={{ returnTo }} aria-label={`View ${product.name}`}>
                <div className="product-detail-related-image">
                    {imageUrl && !imageFailed ? (
                        <img src={imageUrl} alt={image?.alt_text || product.name} loading="lazy" onError={() => setImageFailed(true)} />
                    ) : <ProductImageFallback />}
                </div>
                <h3>{product.name}</h3>
                {hasOfferDiscount ? (
                    <p className="product-detail-related-price-group">
                        <s>{formatPrice(product.price)}</s>
                        <strong>{formatPrice(finalPrice)}</strong>
                        <span className="product-detail-offer-badge">
                            {Number.isFinite(displayPercent) && Math.round(displayPercent) > 0
                                ? `${Math.round(displayPercent)}% OFF`
                                : `Save ${formatPrice(totalSavings)}`}
                        </span>
                    </p>
                ) : (
                    <p>{formatPrice(finalPrice)}</p>
                )}
            </Link>
        </article>
    );
}

function ProductDetails() {
    const { slug = "" } = useParams();
    const navigate = useNavigate();
    const location = useLocation();
    const returnDestination = getProductReturnDestination(location.state?.returnTo);
    const returnLabel = getProductReturnLabel(returnDestination);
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
    const [magnifier, setMagnifier] = useState(null);
    const [zoomOpen, setZoomOpen] = useState(false);
    const [viewerZoomed, setViewerZoomed] = useState(false);
    const [viewerZoomLayout, setViewerZoomLayout] = useState(null);
    const [viewerNaturalSize, setViewerNaturalSize] = useState(null);
    const [viewerViewportSize, setViewerViewportSize] = useState(readViewerViewport);
    const [addPending, setAddPending] = useState(false);
    const [cartAction, setCartAction] = useState("");
    const [cartActionError, setCartActionError] = useState("");
    const quantityRouteKey = `${slug}${location.search}`;
    const [quantitySelection, setQuantitySelection] = useState(() => ({
        routeKey: quantityRouteKey,
        value: getQuantityFromSearch(location.search),
    }));
    const selectedQuantity = quantitySelection.routeKey === quantityRouteKey
        ? quantitySelection.value
        : getQuantityFromSearch(location.search);
    const addPendingRef = useRef(false);
    const [wishlistPending, setWishlistPending] = useState(false);
    const wishlistPendingRef = useRef(false);
    const zoomDialogRef = useRef(null);
    const zoomCloseRef = useRef(null);
    const zoomOpenerRef = useRef(null);
    const mainImageFrameRef = useRef(null);
    const mainImageRef = useRef(null);
    const viewerImageRef = useRef(null);
    const viewerViewportRef = useRef(null);
    const requestKey = JSON.stringify([slug, retryVersion]);
    const loading = settledRequestKey !== requestKey;
    const product = detailState?.slug === slug ? detailState.product : null;
    const requestError = errorState?.slug === slug ? errorState.error : null;
    const images = useMemo(() => (Array.isArray(product?.images) ? product.images : []), [product]);
    const selectedImageId = selectedImage?.slug === slug ? selectedImage.id : null;
    const selectedIndex = selectedImageId
        ? Math.max(0, images.findIndex((image) => image.id === selectedImageId))
        : Math.max(0, images.findIndex((image) => image.is_primary));
    const viewerNavigationRef = useRef({ images, selectedIndex, slug });
    const activeImage = images[selectedIndex] || images.find((image) => image.is_primary) || images[0] || null;
    const activeImageUrl = getImageUrl(activeImage?.image);
    const activeImageFailed = activeImage && failedImages.has(`${slug}:${activeImage.id}`);
    const viewerFitSize = getContainedImageSize(viewerNaturalSize, {
        width: Math.max(1, viewerViewportSize.width - 48),
        height: Math.max(1, viewerViewportSize.height - 48),
    });
    const viewerImageSize = viewerZoomed && viewerZoomLayout
        ? { width: viewerZoomLayout.imageWidth, height: viewerZoomLayout.imageHeight }
        : viewerFitSize;
    const magnifierVisible = isProductImageMagnifierVisible({
        activeImageId: activeImage?.id,
        activeImageUrl,
        magnifier,
    });
    const savedItem = product
        ? wishlistItems.find((item) => item.product_id === product.id)
        : null;
    const customerSession = isAuthenticated && user?.role === "customer";
    const purchaseQuantityLimit = getBuyNowQuantityLimit(product);
    const validSelectedQuantity = isValidBuyNowQuantity(product, selectedQuantity);

    useEffect(() => {
        viewerNavigationRef.current = { images, selectedIndex, slug };
    }, [images, selectedIndex, slug]);

    const handleAddToCart = async () => {
        if (authLoading) return;
        if (isAuthenticated && user?.role === "admin") {
            navigate("/admin/dashboard");
            return;
        }
        if (!customerSession) {
            navigate("/login", { state: { from: location } });
            return;
        }
        if (
            !product
            || addPendingRef.current
            || mutating
            || product.availability !== "in_stock"
            || !validSelectedQuantity
        ) return;

        addPendingRef.current = true;
        setAddPending(true);
        setCartAction("add");
        setCartActionError("");
        try {
            await addAvailableProductToCart({
                productId: product.id,
                availability: product.availability,
                quantity: Number(selectedQuantity),
                addToCart: addItem,
            });
        } catch (error) {
            setCartActionError(getCartActionErrorMessage(error));
        } finally {
            addPendingRef.current = false;
            setAddPending(false);
            setCartAction("");
        }
    };

    const handleBuyNow = async () => {
        if (authLoading) return;
        if (!product || !validSelectedQuantity) return;
        if (isAuthenticated && user?.role === "admin") {
            navigate("/admin/dashboard");
            return;
        }
        if (!customerSession) {
            navigate("/login", {
                state: { from: getBuyNowReturnLocation(location, selectedQuantity) },
            });
            return;
        }
        if (mutating || addPendingRef.current) return;

        setCartActionError("");
        setAddPending(true);
        setCartAction("buy");
        try {
            await startBuyNowCheckout(addPendingRef, {
                product,
                quantity: selectedQuantity,
                navigate,
            });
        } catch (error) {
            setCartActionError(getCartActionErrorMessage(error));
        } finally {
            setAddPending(false);
            setCartAction("");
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
        try {
            await toggleWishlistItem({
                savedItem,
                productId: product.id,
                addItem: addWishlistItem,
                removeItem: removeWishlistItem,
            });
        } catch {
            // WishlistContext displays operation errors through the shared toast system.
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
        const previousBodyOverflow = document.body.style.overflow;
        const previousRootOverflow = document.documentElement.style.overflow;
        document.body.style.overflow = "hidden";
        document.documentElement.style.overflow = "hidden";
        zoomCloseRef.current?.focus();
        const handleResize = () => setViewerViewportSize(readViewerViewport());
        window.addEventListener("resize", handleResize);
        const handleKeyDown = (event) => {
            if (event.key === "Escape") {
                setZoomOpen(false);
                setViewerZoomed(false);
                setViewerZoomLayout(null);
            }
            if (event.key === "ArrowLeft" && viewerNavigationRef.current.images.length > 1) {
                event.preventDefault();
                const current = viewerNavigationRef.current;
                const nextIndex = (current.selectedIndex - 1 + current.images.length) % current.images.length;
                setSelectedImage({ slug: current.slug, id: current.images[nextIndex].id });
                setViewerZoomed(false);
                setViewerNaturalSize(null);
                setViewerZoomLayout(null);
            }
            if (event.key === "ArrowRight" && viewerNavigationRef.current.images.length > 1) {
                event.preventDefault();
                const current = viewerNavigationRef.current;
                const nextIndex = (current.selectedIndex + 1) % current.images.length;
                setSelectedImage({ slug: current.slug, id: current.images[nextIndex].id });
                setViewerZoomed(false);
                setViewerNaturalSize(null);
                setViewerZoomLayout(null);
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
            window.removeEventListener("resize", handleResize);
            document.body.style.overflow = previousBodyOverflow;
            document.documentElement.style.overflow = previousRootOverflow;
            openerElement?.focus();
        };
    }, [zoomOpen]);

    const closeImageViewer = () => {
        setZoomOpen(false);
        setViewerZoomed(false);
        setViewerZoomLayout(null);
    };

    const handleViewerImageClick = (event) => {
        event.stopPropagation();
        if (viewerZoomed) {
            setViewerZoomLayout(null);
            setViewerZoomed(false);
            return;
        }

        const image = viewerImageRef.current;
        const viewport = viewerViewportRef.current;
        if (!image || !viewport) return;
        const normalizedPoint = getNormalizedImagePoint({
            clientX: event.clientX,
            clientY: event.clientY,
            imageRect: image.getBoundingClientRect(),
            naturalWidth: image.naturalWidth,
            naturalHeight: image.naturalHeight,
        });
        if (!normalizedPoint) return;
        const fittedBounds = getContainedImageBounds(image.getBoundingClientRect(), image.naturalWidth, image.naturalHeight);
        if (!fittedBounds) return;

        const style = window.getComputedStyle(viewport);
        const paddingLeft = Number.parseFloat(style.paddingLeft) || 0;
        const paddingRight = Number.parseFloat(style.paddingRight) || 0;
        const paddingTop = Number.parseFloat(style.paddingTop) || 0;
        const paddingBottom = Number.parseFloat(style.paddingBottom) || 0;
        const viewportSize = {
            width: viewport.clientWidth - viewport.clientLeft - paddingLeft - paddingRight,
            height: viewport.clientHeight - viewport.clientTop - paddingTop - paddingBottom,
        };
        const viewportRect = viewport.getBoundingClientRect();
        const zoomScale = 1.75;
        const zoomLayout = getZoomCanvasLayout({
            imageSize: { width: fittedBounds.width * zoomScale, height: fittedBounds.height * zoomScale },
            viewportSize,
            normalizedPoint,
            screenPoint: {
                x: event.clientX - viewportRect.left - viewport.clientLeft - paddingLeft,
                y: event.clientY - viewportRect.top - viewport.clientTop - paddingTop,
            },
        });
        if (!zoomLayout) return;
        setViewerZoomLayout(zoomLayout);
        setViewerZoomed(toggleProductImageViewerZoom);
    };

    const selectImage = (index) => {
        if (images[index]) {
            setSelectedImage({ slug, id: images[index].id });
            setViewerZoomed(false);
            setViewerNaturalSize(null);
            setViewerZoomLayout(null);
            clearProductImageMagnifier(setMagnifier);
        }
    };

    const moveImage = (direction) => {
        if (images.length < 2) return;
        selectImage((selectedIndex + direction + images.length) % images.length);
    };

    const handleImageError = (imageId) => {
        setZoomOpen(false);
        setViewerZoomed(false);
        setViewerNaturalSize(null);
        setViewerZoomLayout(null);
        clearProductImageMagnifier(setMagnifier);
        setFailedImages((current) => new Set(current).add(`${slug}:${imageId}`));
    };

    const updateMagnifier = (event) => {
        if (!activeImageUrl || activeImageFailed) {
            clearProductImageMagnifier(setMagnifier);
            return;
        }
        updateProductImageMagnifierFromPointer({
            event,
            frameElement: mainImageFrameRef.current,
            imageElement: mainImageRef.current,
            imageUrl: activeImageUrl,
            imageId: activeImage?.id,
            setMagnifier,
        });
    };

    useLayoutEffect(() => {
        const viewport = viewerViewportRef.current;
        if (!viewport) return;
        if (!zoomOpen || !viewerZoomed || !viewerZoomLayout) {
            viewport.scrollLeft = 0;
            viewport.scrollTop = 0;
            return;
        }
        viewport.scrollLeft = Math.min(viewerZoomLayout.scrollLeft, Math.max(0, viewport.scrollWidth - viewport.clientWidth));
        viewport.scrollTop = Math.min(viewerZoomLayout.scrollTop, Math.max(0, viewport.scrollHeight - viewport.clientHeight));
    }, [activeImage?.id, viewerZoomLayout, viewerZoomed, zoomOpen]);

    if (loading) {
        return (
            <MainLayout>
                <main className="product-detail-page" aria-busy="true">
                    <Link className="product-detail-back-link" to={returnDestination}>
                        <ChevronLeft aria-hidden="true" /> {returnLabel}
                    </Link>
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
                        <Link className="product-detail-button-link" to={returnDestination}>{returnLabel}</Link>
                    </section>
                </main>
            </MainLayout>
        );
    }

    const relatedProducts = detailState?.slug === slug ? detailState.relatedProducts : [];

    return (
        <MainLayout>
            <main className="product-detail-page">
                <Link className="product-detail-back-link" to={returnDestination}>
                    <ChevronLeft aria-hidden="true" /> {returnLabel}
                </Link>
                <nav className="product-detail-breadcrumb" aria-label="Breadcrumb">
                    <Link to="/shop">Shop</Link>
                    <span aria-hidden="true">/</span>
                    {product.category?.name && <span>{product.category.name}</span>}
                    <span aria-hidden="true">/</span>
                    <span aria-current="page">{product.name}</span>
                </nav>

                <section className="product-detail-layout">
                    <div className="product-detail-gallery">
                        <div
                            ref={mainImageFrameRef}
                            className="product-detail-main-image"
                            onMouseEnter={updateMagnifier}
                            onMouseMove={updateMagnifier}
                            onMouseLeave={() => clearProductImageMagnifier(setMagnifier)}
                        >
                            {activeImageUrl && !activeImageFailed ? (
                                <button
                                    ref={zoomOpenerRef}
                                    className="product-detail-image-trigger"
                                    type="button"
                                    onClick={() => {
                                        setViewerZoomed(false);
                                        setViewerNaturalSize(null);
                                        setViewerZoomLayout(null);
                                        setZoomOpen(true);
                                    }}
                                    aria-label={`Open full-screen image viewer for ${activeImage?.alt_text || product.name}`}
                                >
                                    <img
                                        ref={mainImageRef}
                                        src={activeImageUrl}
                                        alt={activeImage?.alt_text || product.name}
                                        onError={() => handleImageError(activeImage.id)}
                                    />
                                </button>
                            ) : <ProductImageFallback />}
                            {magnifierVisible && (
                                <span
                                    className="product-detail-magnifier-lens"
                                    aria-hidden="true"
                                    style={{
                                        left: magnifier.lens.left,
                                        top: magnifier.lens.top,
                                        width: magnifier.lens.width,
                                        height: magnifier.lens.height,
                                    }}
                                />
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
                        {magnifierVisible && (
                            <div className="product-detail-magnifier-panel" aria-hidden="true">
                                <img
                                    key={magnifier.imageId}
                                    src={magnifier.imageUrl}
                                    alt=""
                                    draggable="false"
                                    style={{
                                        width: magnifier.panelImage.width,
                                        height: magnifier.panelImage.height,
                                        left: magnifier.panelImage.left,
                                        top: magnifier.panelImage.top,
                                    }}
                                />
                            </div>
                        )}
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

                    <div className={`product-detail-information${magnifierVisible ? " is-magnifier-active" : ""}`}>
                        {product.category?.name && <p className="product-detail-category">{product.category.name}</p>}
                        <h1>{product.name}</h1>
                        {(() => {
                            const finalPrice = product.final_price ?? product.selling_price ?? product.price;
                            const totalSavings = Number(product.total_savings ?? product.savings_per_unit ?? 0);
                            const productSavings = Number(product.savings_per_unit ?? 0);
                            const offerSavings = Number(
                                product.offer_discount_amount ?? product.active_offer?.discount_amount ?? 0,
                            );
                            const hasProductSavings = Number.isFinite(productSavings) && productSavings > 0;
                            const hasActiveOfferSavings = (
                                Boolean(product.active_offer?.name)
                                && Number.isFinite(offerSavings)
                                && offerSavings > 0
                            );
                            const hasDiscount = Number.isFinite(totalSavings) && totalSavings > 0;
                            const displayPct = Number(product.display_discount_percentage ?? product.discount_percentage ?? 0);
                            if (!hasDiscount) {
                                return <p className="product-detail-price">{formatPrice(finalPrice)}</p>;
                            }
                            const savingsNote = hasProductSavings && hasActiveOfferSavings
                                ? `You save ${formatPrice(totalSavings)} total (${formatPrice(productSavings)} product discount + ${formatPrice(offerSavings)} with ${product.active_offer.name})`
                                : hasActiveOfferSavings
                                    ? `You save ${formatPrice(offerSavings)} with ${product.active_offer.name}`
                                    : `You save ${formatPrice(hasProductSavings ? productSavings : totalSavings)}`;
                            return (
                                <div className="product-detail-price-block">
                                    <div className="product-detail-price-row">
                                        <span className="product-detail-price">{formatPrice(finalPrice)}</span>
                                        <s className="product-detail-original-price">{formatPrice(product.price)}</s>
                                        <span className="product-detail-offer-badge">
                                            {Number.isFinite(displayPct) && Math.round(displayPct) > 0
                                                ? `${Math.round(displayPct)}% OFF`
                                                : `Save ${formatPrice(totalSavings)}`}
                                        </span>
                                    </div>
                                    <p className="product-detail-savings-note">{savingsNote}</p>
                                    {product.active_offer?.description && (
                                        <p className="product-detail-offer-description">{product.active_offer.description}</p>
                                    )}
                                </div>
                            );
                        })()}
                        <p className={`product-detail-availability ${product.availability === "out_of_stock" ? "unavailable" : getLowStockWarning(product.stock_quantity) ? "low-stock" : ""}`}>
                            {product.availability === "out_of_stock"
                                ? "Currently unavailable"
                                : getCustomerStockMessage(product.stock_quantity)}
                        </p>
                        <ProductPurchaseControls
                            productName={product.name}
                            availability={product.availability}
                            quantity={selectedQuantity}
                            quantityLimit={purchaseQuantityLimit}
                            quantityIsValid={validSelectedQuantity}
                            busy={authLoading || addPending || mutating}
                            pendingAction={cartAction}
                            error={cartActionError}
                            onQuantityChange={(value) => setQuantitySelection({ routeKey: quantityRouteKey, value })}
                            onAddToCart={handleAddToCart}
                            onBuyNow={handleBuyNow}
                        />
                        {(!isAuthenticated || user?.role === "customer") && (
                            <WishlistIconButton
                                className="product-detail-wishlist-button"
                                isSaved={Boolean(savedItem)}
                                onClick={handleWishlistToggle}
                                disabled={authLoading || wishlistLoading || wishlistMutating || wishlistPending || addPending || mutating}
                                busy={wishlistPending}
                            />
                        )}
                        {product.description && <p className="product-detail-description">{product.description}</p>}
                    </div>
                </section>

                <section className="product-detail-related" aria-labelledby="related-products-heading">
                    <h2 id="related-products-heading">You may also like</h2>
                    {relatedProducts.length ? (
                        <div className="product-detail-related-grid">
                            {relatedProducts.map((relatedProduct) => (
                                <RelatedProductCard key={relatedProduct.id} product={relatedProduct} returnTo={returnDestination} />
                            ))}
                        </div>
                    ) : <p className="product-detail-no-related">No related products are available right now.</p>}
                </section>
            </main>

            {zoomOpen && activeImageUrl && !activeImageFailed && (
                <div
                    className="product-detail-zoom-backdrop"
                    onClick={(event) => { if (event.target === event.currentTarget) closeImageViewer(); }}
                >
                    <section ref={zoomDialogRef} className="product-detail-zoom-dialog" role="dialog" aria-modal="true" aria-label={`Product image viewer: ${product.name}`}>
                        <button ref={zoomCloseRef} className="product-detail-zoom-close" type="button" onClick={closeImageViewer} aria-label="Close image viewer">
                            <X aria-hidden="true" />
                        </button>
                        {images.length > 1 && (
                            <button className="product-detail-zoom-arrow previous" type="button" onClick={() => moveImage(-1)} aria-label="Previous image">
                                <ChevronLeft aria-hidden="true" />
                            </button>
                        )}
                        <div ref={viewerViewportRef} className="product-detail-zoom-viewport">
                            <div className={`product-detail-zoom-canvas${viewerZoomed ? " is-zoomed" : ""}`} style={viewerZoomed && viewerZoomLayout ? { width: viewerZoomLayout.width, height: viewerZoomLayout.height } : undefined}>
                                <button
                                    className={`product-detail-zoom-image${viewerZoomed ? " is-zoomed" : ""}`}
                                    type="button"
                                    style={viewerZoomed && viewerZoomLayout && viewerImageSize
                                        ? { width: viewerImageSize.width, height: viewerImageSize.height, left: viewerZoomLayout.imageLeft, top: viewerZoomLayout.imageTop }
                                        : viewerImageSize ? { width: viewerImageSize.width, height: viewerImageSize.height } : undefined}
                                    onClick={handleViewerImageClick}
                                    aria-label={viewerZoomed ? "Zoom out on product image" : "Zoom in on product image"}
                                    aria-pressed={viewerZoomed}
                                >
                                    <img
                                        ref={viewerImageRef}
                                        src={activeImageUrl}
                                        alt={activeImage?.alt_text || product.name}
                                        onLoad={(event) => setViewerNaturalSize({
                                            width: event.currentTarget.naturalWidth,
                                            height: event.currentTarget.naturalHeight,
                                        })}
                                        onError={() => handleImageError(activeImage.id)}
                                    />
                                </button>
                            </div>
                        </div>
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
