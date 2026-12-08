import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
    ChevronLeft,
    ChevronRight,
    Heart,
    ImageOff,
    RotateCcw,
    Search,
    SlidersHorizontal,
    X,
} from "lucide-react";

import MainLayout from "../../components/layout/MainLayout";
import { useAuth } from "../../context/AuthContext";
import { useCart } from "../../context/CartContext.js";
import { useWishlist } from "../../context/WishlistContext.js";
import { getCustomerCategories } from "../../services/customerCategoryService";
import { getCustomerProducts } from "../../services/customerProductService";
import { getAuthSessionVersion } from "../../services/authSession.js";
import { addToCartAndSyncWishlist } from "../../utils/cartWishlistSync.js";

import "./ProductListing.css";

const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 450;
const SORT_OPTIONS = [
    { value: "price_asc", label: "Price: Low to High" },
    { value: "price_desc", label: "Price: High to Low" },
    { value: "name_asc", label: "Name: A to Z" },
    { value: "name_desc", label: "Name: Z to A" },
];

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatPrice = (price) => {
    const numericPrice = Number(price);
    return Number.isFinite(numericPrice) ? currencyFormatter.format(numericPrice) : "—";
};

const getImageUrl = (image) => {
    if (!image) return "";
    try {
        if (/^https?:\/\//i.test(image)) return new URL(image).href;
        const apiBaseUrl = import.meta.env.VITE_API_BASE_URL;
        if (!apiBaseUrl) return image;
        return new URL(image, `${new URL(apiBaseUrl).origin}/`).href;
    } catch {
        return image;
    }
};

const getErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldMessages = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldMessages || data?.message || data?.detail || error.message || "Products could not be loaded.";
};

const getWishlistErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldMessages = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldMessages || data?.message || data?.detail || error.message || "Could not update your wishlist.";
};

const validatePriceRange = (minimum, maximum) => {
    const errors = {};
    const isValidPrice = (value) => /^(?:\d+|\d*\.\d{1,2})$/.test(value);

    if (minimum && (!isValidPrice(minimum) || Number(minimum) < 0)) {
        errors.min = "Enter a valid non-negative minimum price with up to two decimal places.";
    }
    if (maximum && (!isValidPrice(maximum) || Number(maximum) < 0)) {
        errors.max = "Enter a valid non-negative maximum price with up to two decimal places.";
    }
    if (!errors.min && !errors.max && minimum && maximum && Number(minimum) > Number(maximum)) {
        errors.range = "Minimum price cannot be greater than maximum price.";
    }

    return errors;
};

function ProductCard({ product, failedImages, onImageError }) {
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
    const savedItem = wishlistItems.find((item) => item.product_id === product.id);
    const customerSession = isAuthenticated && user?.role === "customer";
    const canShowWishlistAction = !isAuthenticated || user?.role === "customer";
    const images = Array.isArray(product.images) ? product.images : [];
    const image = images.find((item) => item.is_primary) || images[0];
    const imageUrl = getImageUrl(image?.image);
    const imageKey = `${product.id}:${imageUrl}`;
    const showImage = imageUrl && !failedImages.has(imageKey);

    const handleAddToCart = async (event) => {
        event.preventDefault();
        event.stopPropagation();

        if (!isAuthenticated || user?.role !== "customer") {
            navigate("/login");
            return;
        }
        if (
            addPendingRef.current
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
        setWishlistError("");
        const sessionVersion = getAuthSessionVersion();
        try {
            const response = await removeWishlistItem(wishlistRemovalFailure.itemId);
            if (sessionVersion !== getAuthSessionVersion()) return;
            if (!response?.success) throw new Error(response?.message || "Wishlist removal was not confirmed.");
            setWishlistRemovalFailure(null);
            setWishlistMessage("Removed from your wishlist.");
        } catch (error) {
            if (sessionVersion !== getAuthSessionVersion()) return;
            setWishlistRemovalFailure((current) => current && ({
                ...current,
                message: getWishlistErrorMessage(error),
            }));
        } finally {
            wishlistRemovalPendingRef.current = false;
            setWishlistRemovalPending(false);
        }
    };

    const handleWishlistToggle = async (event) => {
        event.preventDefault();
        event.stopPropagation();

        if (authLoading) return;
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
            setWishlistError(getWishlistErrorMessage(error));
        } finally {
            wishlistPendingRef.current = false;
            setWishlistPending(false);
        }
    };

    return (
        <article className="customer-product-card">
            <Link
                className="customer-product-image-link"
                to={`/product/${encodeURIComponent(product.slug)}`}
                aria-label={`View ${product.name} details`}
            >
                <div className="customer-product-image-frame">
                    {showImage ? (
                        <img
                            src={imageUrl}
                            alt={image?.alt_text || product.name}
                            loading="lazy"
                            onError={() => onImageError(imageKey)}
                        />
                    ) : (
                        <span className="customer-product-image-fallback" aria-label="Product image unavailable">
                            <ImageOff aria-hidden="true" />
                            <span>Image unavailable</span>
                        </span>
                    )}
                </div>
            </Link>

            <div className="customer-product-card-content">
                {product.category?.name && (
                    <p className="customer-product-category">{product.category.name}</p>
                )}
                <h2>
                    <Link to={`/product/${encodeURIComponent(product.slug)}`}>
                        {product.name}
                    </Link>
                </h2>
                <p className="customer-product-price">{formatPrice(product.price)}</p>
                {product.availability && (
                    <p className="customer-product-availability">
                        {product.availability === "in_stock" ? "In stock" : "Out of stock"}
                    </p>
                )}
                {canShowWishlistAction && (
                    <button
                        className="customer-product-wishlist-button"
                        type="button"
                        onClick={handleWishlistToggle}
                        disabled={authLoading || wishlistPending || wishlistMutating || wishlistLoading || addPending || mutating}
                        aria-label={savedItem ? `Remove ${product.name} from wishlist` : `Add ${product.name} to wishlist`}
                        aria-pressed={Boolean(savedItem)}
                        aria-busy={wishlistPending}
                    >
                        <Heart aria-hidden="true" fill={savedItem ? "currentColor" : "none"} />
                        {authLoading || (wishlistLoading && customerSession)
                            ? "Loading wishlist…"
                            : wishlistPending
                                ? (savedItem ? "Removing…" : "Saving…")
                                : savedItem ? "Saved" : "Save to wishlist"}
                    </button>
                )}
                {wishlistMessage && <p className="customer-product-wishlist-feedback" role="status">{wishlistMessage}</p>}
                {wishlistError && <p className="customer-product-wishlist-error" role="alert">{wishlistError}</p>}
                {wishlistRemovalFailure && wishlistRemovalFailure.itemId === savedItem?.id && (
                    <div className="customer-product-wishlist-error" role="alert">
                        <p>{wishlistRemovalFailure.message}</p>
                        <button type="button" onClick={handleRetryWishlistRemoval} disabled={wishlistRemovalPending || wishlistMutating}>
                            {wishlistRemovalPending ? "Removing…" : "Retry wishlist removal"}
                        </button>
                    </div>
                )}
                <button
                    className="customer-product-add-button"
                    type="button"
                    onClick={handleAddToCart}
                    disabled={product.availability !== "in_stock" || addPending || mutating || (customerSession && (wishlistLoading || wishlistMutating)) || wishlistRemovalFailure?.itemId === savedItem?.id}
                    aria-label={`Add ${product.name} to cart`}
                >
                    {addPending ? "Adding…" : product.availability === "in_stock" ? "Add to cart" : "Out of stock"}
                </button>
                {addMessage && <p className="customer-product-cart-feedback" role="status">{addMessage}</p>}
                {addError && <p className="customer-product-cart-error" role="alert">{addError}</p>}
                <Link
                    className="customer-product-details-link"
                    to={`/product/${encodeURIComponent(product.slug)}`}
                >
                    View details <span aria-hidden="true">→</span>
                </Link>
            </div>
        </article>
    );
}

function ProductListing() {
    const [searchInput, setSearchInput] = useState("");
    const [appliedSearch, setAppliedSearch] = useState("");
    const appliedSearchRef = useRef("");
    const [category, setCategory] = useState("");
    const [categoryOptions, setCategoryOptions] = useState([]);
    const [categoryLoadAttempt, setCategoryLoadAttempt] = useState(0);
    const [settledCategoryLoadAttempt, setSettledCategoryLoadAttempt] = useState(-1);
    const [categoryError, setCategoryError] = useState("");
    const categoryLoading = categoryLoadAttempt !== settledCategoryLoadAttempt;
    const [sort, setSort] = useState("");
    const [minimumDraft, setMinimumDraft] = useState("");
    const [maximumDraft, setMaximumDraft] = useState("");
    const [minimumPrice, setMinimumPrice] = useState("");
    const [maximumPrice, setMaximumPrice] = useState("");
    const [priceErrors, setPriceErrors] = useState({});
    const [page, setPage] = useState(1);
    const [result, setResult] = useState(null);
    const [settledRequestKey, setSettledRequestKey] = useState("");
    const [error, setError] = useState("");
    const [retryVersion, setRetryVersion] = useState(0);
    const [failedImages, setFailedImages] = useState(() => new Set());
    const requestId = useRef(0);
    const requestKey = JSON.stringify([
        page, appliedSearch, category, minimumPrice, maximumPrice, sort, retryVersion,
    ]);
    const loading = settledRequestKey !== requestKey;

    useEffect(() => {
        const controller = new AbortController();

        getCustomerCategories({ signal: controller.signal })
            .then((response) => {
                if (!response?.success || !Array.isArray(response.categories)) {
                    throw new Error(response?.message || "The category response was invalid.");
                }
                setCategoryOptions(response.categories);
                setCategoryError("");
            })
            .catch((requestError) => {
                if (!controller.signal.aborted) setCategoryError(getErrorMessage(requestError));
            })
            .finally(() => {
                if (!controller.signal.aborted) setSettledCategoryLoadAttempt(categoryLoadAttempt);
            });

        return () => controller.abort();
    }, [categoryLoadAttempt]);

    useEffect(() => {
        const normalizedSearch = searchInput.trim();
        const timer = window.setTimeout(() => {
            if (normalizedSearch !== appliedSearchRef.current) {
                appliedSearchRef.current = normalizedSearch;
                setAppliedSearch(normalizedSearch);
                setPage(1);
            }
        }, SEARCH_DEBOUNCE_MS);

        return () => window.clearTimeout(timer);
    }, [searchInput]);

    useEffect(() => {
        const controller = new AbortController();
        const currentRequestId = ++requestId.current;

        getCustomerProducts({
            page,
            pageSize: PAGE_SIZE,
            search: appliedSearch,
            category,
            minPrice: minimumPrice,
            maxPrice: maximumPrice,
            sort,
            signal: controller.signal,
        })
            .then((response) => {
                if (currentRequestId !== requestId.current) return;
                if (!response?.success || !Array.isArray(response.products)) {
                    throw new Error(response?.message || "The product response was invalid.");
                }

                setError("");
                setResult(response);
            })
            .catch((requestError) => {
                if (currentRequestId !== requestId.current || controller.signal.aborted) return;
                const backendCategoryError = requestError.response?.data?.errors?.category;
                if (backendCategoryError) {
                    setCategory("");
                    setPage(1);
                }
                setError(getErrorMessage(requestError));
            })
            .finally(() => {
                if (currentRequestId === requestId.current && !controller.signal.aborted) {
                    setSettledRequestKey(requestKey);
                }
            });

        return () => controller.abort();
    }, [page, appliedSearch, category, minimumPrice, maximumPrice, sort, retryVersion, requestKey]);

    const activeFilters = useMemo(() => Boolean(
        appliedSearch || category || sort || minimumPrice || maximumPrice,
    ), [appliedSearch, category, sort, minimumPrice, maximumPrice]);

    const handleSearchClear = useCallback(() => {
        setSearchInput("");
        appliedSearchRef.current = "";
        setAppliedSearch("");
        setPage(1);
    }, []);

    const handlePriceApply = (event) => {
        event.preventDefault();
        const validationErrors = validatePriceRange(minimumDraft.trim(), maximumDraft.trim());
        setPriceErrors(validationErrors);
        if (Object.keys(validationErrors).length) return;

        setMinimumPrice(minimumDraft.trim());
        setMaximumPrice(maximumDraft.trim());
        setPage(1);
    };

    const handleClearFilters = () => {
        setSearchInput("");
        appliedSearchRef.current = "";
        setAppliedSearch("");
        setCategory("");
        setSort("");
        setMinimumDraft("");
        setMaximumDraft("");
        setMinimumPrice("");
        setMaximumPrice("");
        setPriceErrors({});
        setPage(1);
    };

    const handleImageError = useCallback((key) => {
        setFailedImages((current) => new Set(current).add(key));
    }, []);

    const products = result?.products || [];
    const currentPage = Number(result?.page) || page;
    const totalPages = Number(result?.total_pages) || 0;
    const totalCount = Number(result?.count) || 0;
    const hasPrevious = Boolean(result?.previous) && currentPage > 1;
    const hasNext = Boolean(result?.next) && currentPage < totalPages;

    return (
        <MainLayout>
            <main className="customer-shop-page" aria-busy={loading}>
                <section className="customer-shop-heading">
                    <p className="customer-shop-eyebrow">IDL FURNITURE & DECOR</p>
                    <h1>Shop furniture</h1>
                    <p>Explore furniture for a more considered home.</p>
                </section>

                <section className="customer-shop-toolbar" aria-label="Search and sort products">
                    <label className="customer-shop-search">
                        <Search aria-hidden="true" />
                        <span className="sr-only">Search products</span>
                        <input
                            type="search"
                            value={searchInput}
                            onChange={(event) => setSearchInput(event.target.value)}
                            placeholder="Search furniture"
                            autoComplete="off"
                        />
                        {searchInput && (
                            <button type="button" onClick={handleSearchClear} aria-label="Clear search">
                                <X aria-hidden="true" />
                            </button>
                        )}
                    </label>

                    <label className="customer-shop-sort">
                        <span>Sort by</span>
                        <select
                            value={sort}
                            onChange={(event) => { setSort(event.target.value); setPage(1); }}
                        >
                            <option value="">Recommended</option>
                            {SORT_OPTIONS.map((option) => (
                                <option key={option.value} value={option.value}>{option.label}</option>
                            ))}
                        </select>
                    </label>
                </section>

                <section className="customer-shop-filter-panel" aria-label="Product filters">
                    <div className="customer-shop-filter-title">
                        <SlidersHorizontal aria-hidden="true" />
                        <h2>Filter products</h2>
                        {activeFilters && (
                            <button type="button" className="customer-shop-clear-button" onClick={handleClearFilters}>
                                Clear filters
                            </button>
                        )}
                    </div>

                    <div className="customer-shop-filters">
                        <label>
                            <span>Category</span>
                            <select
                                value={category}
                                disabled={categoryLoading}
                                onChange={(event) => { setCategory(event.target.value); setPage(1); }}
                            >
                                <option value="">
                                    {categoryLoading ? "Loading categories..." : "All available categories"}
                                </option>
                                {categoryOptions.map((option) => (
                                    <option key={option.id} value={option.id}>{option.name}</option>
                                ))}
                            </select>
                            {categoryError && (
                                <span className="customer-shop-category-error" role="status">
                                    Categories could not be loaded. {categoryError}
                                    <button
                                        type="button"
                                        className="customer-shop-category-retry"
                                        onClick={() => setCategoryLoadAttempt((attempt) => attempt + 1)}
                                    >
                                        Retry
                                    </button>
                                </span>
                            )}
                        </label>

                        <form className="customer-shop-price-filter" onSubmit={handlePriceApply}>
                            <span className="customer-shop-field-label">Price range (₹)</span>
                            <div className="customer-shop-price-inputs">
                                <label>
                                    <span className="sr-only">Minimum price</span>
                                    <input
                                        type="number"
                                        min="0"
                                        step="0.01"
                                        inputMode="decimal"
                                        value={minimumDraft}
                                        onChange={(event) => { setMinimumDraft(event.target.value); setPriceErrors({}); }}
                                        placeholder="Min"
                                    />
                                </label>
                                <span aria-hidden="true">to</span>
                                <label>
                                    <span className="sr-only">Maximum price</span>
                                    <input
                                        type="number"
                                        min="0"
                                        step="0.01"
                                        inputMode="decimal"
                                        value={maximumDraft}
                                        onChange={(event) => { setMaximumDraft(event.target.value); setPriceErrors({}); }}
                                        placeholder="Max"
                                    />
                                </label>
                                <button type="submit">Apply</button>
                            </div>
                            {(priceErrors.min || priceErrors.max || priceErrors.range) && (
                                <p className="customer-shop-field-error" role="alert">
                                    {priceErrors.min || priceErrors.max || priceErrors.range}
                                </p>
                            )}
                        </form>
                    </div>
                </section>

                <div className="customer-shop-results-heading" aria-live="polite">
                    <p>{loading ? "Loading products…" : `${totalCount} ${totalCount === 1 ? "product" : "products"}`}</p>
                    {appliedSearch && <p>Search results for “{appliedSearch}”</p>}
                </div>

                {loading ? (
                    <div className="customer-product-grid customer-product-grid-skeleton" aria-label="Loading products">
                        {Array.from({ length: 8 }, (_, index) => (
                            <div className="customer-product-skeleton" key={index} />
                        ))}
                        <span className="sr-only">Loading products</span>
                    </div>
                ) : error ? (
                    <div className="customer-shop-state" role="alert">
                        <h2>Products are unavailable</h2>
                        <p>{error}</p>
                        <button type="button" onClick={() => setRetryVersion((current) => current + 1)}>
                            <RotateCcw aria-hidden="true" /> Try again
                        </button>
                    </div>
                ) : products.length ? (
                    <div className="customer-product-grid">
                        {products.map((product) => (
                            <ProductCard
                                key={product.id}
                                product={product}
                                failedImages={failedImages}
                                onImageError={handleImageError}
                            />
                        ))}
                    </div>
                ) : (
                    <div className="customer-shop-state" role="status">
                        <h2>{activeFilters ? "No matching products" : "No products available"}</h2>
                        <p>{activeFilters
                            ? "Try changing your search or filters."
                            : "There are no products to display right now."}</p>
                        {activeFilters && (
                            <button type="button" onClick={handleClearFilters}>Clear search and filters</button>
                        )}
                    </div>
                )}

                {!loading && !error && totalPages > 0 && (
                    <nav className="customer-shop-pagination" aria-label="Product pages">
                        <button
                            type="button"
                            disabled={!hasPrevious}
                            onClick={() => setPage((current) => Math.max(1, current - 1))}
                        >
                            <ChevronLeft aria-hidden="true" /> Previous
                        </button>
                        <span>Page {currentPage} of {totalPages}</span>
                        <button
                            type="button"
                            disabled={!hasNext}
                            onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                        >
                            Next <ChevronRight aria-hidden="true" />
                        </button>
                    </nav>
                )}
            </main>
        </MainLayout>
    );
}

export default ProductListing;
