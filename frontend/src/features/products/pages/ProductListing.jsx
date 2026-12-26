import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
    ChevronLeft,
    ChevronRight,
    ImageOff,
    RotateCcw,
    Search,
    SlidersHorizontal,
    X,
} from "lucide-react";

import MainLayout from "../../../layouts/storefront/MainLayout";
import WishlistIconButton from "../../../components/common/WishlistIconButton";
import { useAuth } from "../../../context/AuthContext";
import { useCart } from "../../../context/CartContext.js";
import { useWishlist } from "../../../context/WishlistContext.js";
import { getCustomerCategories } from "../../../services/customerCategoryService";
import { getCustomerProducts } from "../../../services/customerProductService";
import { addAvailableProductToCart } from "../../../utils/cartWishlistSync.js";
import { getProductDetailsNavigationState } from "../../../utils/productNavigation.js";
import { toggleWishlistItem } from "../../../utils/wishlistToggle.js";
import { getLowStockWarning } from "../../../utils/customerStockMessage.js";
import {
    getCategoryIdFromSearchParams,
    updateCategorySearchParams,
} from "../../../utils/customerCategoryNavigation.js";

import "./ProductListing.css";

const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;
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
    const addPendingRef = useRef(false);
    const [wishlistPending, setWishlistPending] = useState(false);
    const wishlistPendingRef = useRef(false);
    const savedItem = wishlistItems.find((item) => item.product_id === product.id);
    const customerSession = isAuthenticated && user?.role === "customer";
    const canShowWishlistAction = !isAuthenticated || user?.role === "customer";
    const images = Array.isArray(product.images) ? product.images : [];
    const image = images.find((item) => item.is_primary) || images[0];
    const imageUrl = getImageUrl(image?.image);
    const imageKey = `${product.id}:${imageUrl}`;
    const showImage = imageUrl && !failedImages.has(imageKey);
    const lowStockWarning = getLowStockWarning(product.stock_quantity);

    const handleAddToCart = async (event) => {
        event.preventDefault();
        event.stopPropagation();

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
            addPendingRef.current
            || mutating
            || product.availability !== "in_stock"
        ) return;

        addPendingRef.current = true;
        setAddPending(true);
        try {
            await addAvailableProductToCart({
                productId: product.id,
                availability: product.availability,
                addToCart: addItem,
            });
        } catch {
            // CartContext displays operation errors through the shared toast system.
        } finally {
            addPendingRef.current = false;
            setAddPending(false);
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

    const finalPrice = product.final_price ?? product.selling_price ?? product.price;
    const totalSavings = Number(product.total_savings ?? product.savings_per_unit ?? 0);
    const hasOfferDiscount = Number.isFinite(totalSavings) && totalSavings > 0;
    const displayPercent = Number(product.display_discount_percentage ?? product.discount_percentage ?? 0);
    const roundedPercent = Math.round(displayPercent);
    const discountBadgeLabel = Number.isFinite(displayPercent) && roundedPercent > 0
        ? `${roundedPercent}% OFF`
        : hasOfferDiscount
            ? `Save ${formatPrice(totalSavings)}`
            : "";

    return (
        <article className="customer-product-card">
            <Link
                className="customer-product-image-link"
                to={`/product/${encodeURIComponent(product.slug)}`}
                state={getProductDetailsNavigationState(location)}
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
            {canShowWishlistAction && (
                <WishlistIconButton
                    className="customer-product-wishlist-button"
                    isSaved={Boolean(savedItem)}
                    onClick={handleWishlistToggle}
                    disabled={authLoading || wishlistPending || wishlistMutating || wishlistLoading || addPending || mutating}
                    busy={wishlistPending}
                />
            )}

            <div className="customer-product-card-content">
                {product.category?.name && (
                    <p className="customer-product-category">{product.category.name}</p>
                )}
                <h2>
                    <Link to={`/product/${encodeURIComponent(product.slug)}`} state={getProductDetailsNavigationState(location)}>
                        {product.name}
                    </Link>
                </h2>
                {hasOfferDiscount ? (
                    <div className="customer-product-price-group">
                        <span className="customer-product-original-price">
                            <s>{formatPrice(product.price)}</s>
                        </span>
                        <span className="customer-product-price">{formatPrice(finalPrice)}</span>
                        {discountBadgeLabel && (
                            <span className="customer-product-offer-badge">{discountBadgeLabel}</span>
                        )}
                    </div>
                ) : (
                    <p className="customer-product-price">{formatPrice(finalPrice)}</p>
                )}
                {product.availability && (
                    <p className="customer-product-availability">
                        {product.availability === "in_stock" ? "In stock" : "Out of stock"}
                        {product.availability === "in_stock" && lowStockWarning && (
                            <span className="customer-product-low-stock"> · {lowStockWarning}</span>
                        )}
                    </p>
                )}
                <button
                    className="customer-product-add-button"
                    type="button"
                    onClick={handleAddToCart}
                    disabled={authLoading || product.availability !== "in_stock" || addPending || mutating}
                    aria-label={`Add ${product.name} to cart`}
                >
                    {addPending ? "Adding…" : product.availability === "in_stock" ? "Add to cart" : "Out of stock"}
                </button>
            </div>
        </article>
    );
}

function ProductListing() {
    const [searchParams, setSearchParams] = useSearchParams();
    const location = useLocation();
    const locationKey = location.key;
    const [searchInput, setSearchInput] = useState("");
    const [appliedSearch, setAppliedSearch] = useState("");
    const appliedSearchRef = useRef("");
    const category = getCategoryIdFromSearchParams(searchParams);
    const [categoryOptions, setCategoryOptions] = useState([]);
    const [categoryLoadAttempt, setCategoryLoadAttempt] = useState(0);
    const [settledCategoryLoadAttempt, setSettledCategoryLoadAttempt] = useState(-1);
    const [categoryError, setCategoryError] = useState("");
    const categoryLoading = categoryLoadAttempt !== settledCategoryLoadAttempt;
    const [sort, setSort] = useState("");
    const [filtersOpen, setFiltersOpen] = useState(false);
    const [minimumDraft, setMinimumDraft] = useState("");
    const [maximumDraft, setMaximumDraft] = useState("");
    const [minimumPrice, setMinimumPrice] = useState("");
    const [maximumPrice, setMaximumPrice] = useState("");
    const [priceErrors, setPriceErrors] = useState({});
    const [pageState, setPageState] = useState(() => ({ locationKey, page: 1 }));
    const page = pageState.locationKey === locationKey ? pageState.page : 1;
    const setPage = useCallback((nextPage) => {
        setPageState((current) => {
            const currentPage = current.locationKey === locationKey ? current.page : 1;
            return {
                locationKey,
                page: typeof nextPage === "function" ? nextPage(currentPage) : nextPage,
            };
        });
    }, [locationKey]);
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

    const changeCategory = useCallback((categoryId) => {
        const normalizedCategoryId = String(categoryId || "");
        setPage(1);
        setSearchParams((current) => updateCategorySearchParams(current, normalizedCategoryId));
    }, [setPage, setSearchParams]);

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
    }, [searchInput, setPage]);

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
                    changeCategory("");
                }
                setError(getErrorMessage(requestError));
            })
            .finally(() => {
                if (currentRequestId === requestId.current && !controller.signal.aborted) {
                    setSettledRequestKey(requestKey);
                }
            });

        return () => controller.abort();
    }, [page, appliedSearch, category, minimumPrice, maximumPrice, sort, retryVersion, requestKey, changeCategory]);

    const activeFilters = useMemo(() => Boolean(
        appliedSearch || category || sort || minimumPrice || maximumPrice,
    ), [appliedSearch, category, sort, minimumPrice, maximumPrice]);

    const handleSearchClear = useCallback(() => {
        setSearchInput("");
        appliedSearchRef.current = "";
        setAppliedSearch("");
        setPage(1);
    }, [setPage]);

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
        changeCategory("");
        setSort("");
        setMinimumDraft("");
        setMaximumDraft("");
        setMinimumPrice("");
        setMaximumPrice("");
        setPriceErrors({});
        setPage(1);
    };

    const selectedCategory = categoryOptions.find((option) => String(option.id) === category);

    const handleImageError = useCallback((key) => {
        setFailedImages((current) => new Set(current).add(key));
    }, [setFailedImages]);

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
                    {selectedCategory && (
                        <p className="customer-shop-selected-category">
                            Category: <strong>{selectedCategory.name}</strong>
                        </p>
                    )}
                </section>

                <section className="customer-shop-toolbar" aria-label="Product search, filters and sorting">
                    <label className="customer-shop-search">
                        <Search aria-hidden="true" />
                        <span className="sr-only">Search products</span>
                        <input
                            type="search"
                            value={searchInput}
                            onChange={(event) => setSearchInput(event.target.value)}
                            placeholder="Search products"
                            autoComplete="off"
                        />
                        {searchInput && (
                            <button type="button" onClick={handleSearchClear} aria-label="Clear search">
                                <X aria-hidden="true" />
                            </button>
                        )}
                    </label>

                    <button
                        type="button"
                        className="customer-shop-filter-toggle"
                        aria-expanded={filtersOpen}
                        aria-controls="customer-shop-filter-panel"
                        onClick={() => setFiltersOpen((open) => !open)}
                    >
                        <SlidersHorizontal aria-hidden="true" />
                        <span>Filter</span>
                        {activeFilters && <span className="customer-shop-filter-count" aria-label="Filters active">•</span>}
                    </button>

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

                <section
                    id="customer-shop-filter-panel"
                    className="customer-shop-filter-panel"
                    aria-label="Product filters"
                    hidden={!filtersOpen}
                >
                    <div className="customer-shop-filter-title">
                        <SlidersHorizontal aria-hidden="true" />
                        <h2>Filter products</h2>
                        {activeFilters && (
                            <button type="button" className="customer-shop-clear-button" onClick={handleClearFilters}>
                                Clear filters
                            </button>
                        )}
                        <button
                            type="button"
                            className="customer-shop-filter-close"
                            onClick={() => setFiltersOpen(false)}
                            aria-label="Close filters"
                        >
                            <X aria-hidden="true" />
                            <span>Close</span>
                        </button>
                    </div>

                    <label className="customer-shop-sort customer-shop-sort-mobile">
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

                    <div className="customer-shop-filters">
                        <label>
                            <span>Category</span>
                            <select
                                value={category}
                                disabled={categoryLoading}
                                onChange={(event) => changeCategory(event.target.value)}
                            >
                                <option value="">
                                    {categoryLoading ? "Loading categories..." : "All available categories"}
                                </option>
                                {categoryOptions.map((option) => (
                                    <option key={option.id} value={option.id}>{option.name}</option>
                                ))}
                            </select>
                            {categoryError && (
                                <span className="customer-shop-category-error" role="alert">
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
