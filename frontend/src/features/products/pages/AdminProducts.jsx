import { useEffect, useRef, useState } from "react";
import {
    ChevronLeft,
    ChevronRight,
    Eye,
    Image as ImageIcon,
    Pencil,
    Plus,
    RotateCcw,
    Search,
    Trash2,
    X,
} from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import { getAdminCategories } from "../../../services/adminCategoryService";
import { deleteAdminProduct, getAdminProducts } from "../../../services/adminProductService";
import AdminProductStockSummary from "./AdminProductStockSummary.jsx";
import {
    notifyProductCreationOutcome,
    notifyProductDeletionOutcome,
} from "./adminProductNotifications.js";
import "./AdminProducts.css";

function getApiError(error, fallback) {
    const fieldErrors = error.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const firstError = Object.values(fieldErrors).flat().find(Boolean);
        if (firstError) return firstError;
    }

    return error.response?.data?.message
        || error.response?.data?.detail
        || error.message
        || fallback;
}

function formatPrice(value) {
    const amount = Number(value);
    if (!Number.isFinite(amount)) return "—";

    return new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    }).format(amount);
}

function ProductThumbnail({ product }) {
    const images = Array.isArray(product.images) ? product.images : [];
    const image = images.find((item) => item.is_primary) || images[0];
    const [imageFailed, setImageFailed] = useState(false);

    if (!image?.image || imageFailed) {
        return (
            <span className="admin-product-thumbnail-fallback" aria-label="No product image available">
                <ImageIcon size={19} aria-hidden="true" />
            </span>
        );
    }

    return (
        <img
            className="admin-product-thumbnail"
            src={image.image}
            alt={image.alt_text || `${product.name} thumbnail`}
            loading="lazy"
            onError={() => setImageFailed(true)}
        />
    );
}

export default function AdminProducts() {
    const location = useLocation();
    const navigate = useNavigate();
    const [products, setProducts] = useState([]);
    const [categories, setCategories] = useState([]);
    const [categoryError, setCategoryError] = useState("");
    const [loadingCategories, setLoadingCategories] = useState(true);
    const [categoryReloadKey, setCategoryReloadKey] = useState(0);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [totalStock, setTotalStock] = useState(null);
    const [searchInput, setSearchInput] = useState("");
    const [searchTerm, setSearchTerm] = useState("");
    const [category, setCategory] = useState("");
    const [publication, setPublication] = useState("");
    const [stockStatus, setStockStatus] = useState("");
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(10);
    const [pagination, setPagination] = useState(null);
    const [reloadKey, setReloadKey] = useState(0);
    const [deleteTarget, setDeleteTarget] = useState(null);
    const [deleteError, setDeleteError] = useState("");
    const [deleting, setDeleting] = useState(false);
    const deleteDialogRef = useRef(null);
    const deleteCancelRef = useRef(null);
    const deleteInProgressRef = useRef(false);
    const productsHeadingRef = useRef(null);
    const focusHeadingAfterCloseRef = useRef(false);
    const successNotificationHandledRef = useRef(false);

    useEffect(() => {
        const message = location.state?.successMessage;
        if (!message) return;
        notifyProductCreationOutcome({
            success: true,
            message,
            successHandledRef: successNotificationHandledRef,
            notify: notifySuccess,
        });
        navigate(location.pathname, { replace: true, state: null });
    }, [location.pathname, location.state, navigate]);

    useEffect(() => {
        if (!deleteTarget) return undefined;

        const previouslyFocused = document.activeElement;
        const productsHeading = productsHeadingRef.current;
        deleteCancelRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !deleteInProgressRef.current) {
                setDeleteTarget(null);
                setDeleteError("");
            }
        };
        document.addEventListener("keydown", handleKeyDown);

        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            if (focusHeadingAfterCloseRef.current) {
                focusHeadingAfterCloseRef.current = false;
                productsHeading?.focus();
            } else if (previouslyFocused?.isConnected) {
                previouslyFocused.focus?.();
            }
        };
    }, [deleteTarget]);

    useEffect(() => {
        deleteInProgressRef.current = deleting;
    }, [deleting]);

    useEffect(() => {
        const normalizedSearch = searchInput.trim();
        if (normalizedSearch === searchTerm) return undefined;

        const debounceTimer = window.setTimeout(() => {
            setPage(1);
            setSearchTerm(normalizedSearch);
        }, 300);

        return () => window.clearTimeout(debounceTimer);
    }, [searchInput, searchTerm]);

    useEffect(() => {
        let active = true;

        const loadCategories = async () => {
            setLoadingCategories(true);
            setCategoryError("");

            try {
                const allCategories = [];
                let totalPages = 1;

                for (let categoryPage = 1; categoryPage <= totalPages; categoryPage += 1) {
                    const response = await getAdminCategories({ page: categoryPage, pageSize: 100 });
                    if (!response?.success || !Array.isArray(response.categories)) {
                        throw new Error(response?.message || "Category filters could not be loaded.");
                    }
                    if (!Number.isInteger(response.total_pages) || response.total_pages < 1) {
                        throw new Error("Category filters returned invalid pagination data.");
                    }
                    totalPages = response.total_pages;
                    allCategories.push(...response.categories);
                }
                if (active) setCategories(allCategories);
            } catch (requestError) {
                if (active) setCategoryError(getApiError(requestError, "Category filters could not be loaded."));
            } finally {
                if (active) setLoadingCategories(false);
            }
        };

        loadCategories();
        return () => { active = false; };
    }, [categoryReloadKey]);

    useEffect(() => {
        const controller = new AbortController();

        const loadProducts = async () => {
            setLoading(true);
            setError("");

            try {
                const response = await getAdminProducts({
                    page,
                    pageSize,
                    search: searchTerm,
                    category,
                    isPublished: publication,
                    stockStatus,
                    signal: controller.signal,
                });

                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.products)) {
                    throw new Error(response?.message || "The product list could not be loaded.");
                }
                if (
                    !Number.isInteger(response.count) || response.count < 0
                    || !Number.isInteger(response.page) || response.page < 1
                    || !Number.isInteger(response.page_size) || response.page_size < 1
                    || !Number.isInteger(response.total_pages) || response.total_pages < 1
                    || !Number.isSafeInteger(response.total_stock) || response.total_stock < 0
                ) {
                    throw new Error("The product list returned invalid pagination data.");
                }

                setProducts(response.products);
                setTotalStock(response.total_stock);
                setPagination({
                    count: response.count,
                    page: response.page,
                    pageSize: response.page_size,
                    totalPages: response.total_pages,
                    hasPrevious: Boolean(response.previous),
                    hasNext: Boolean(response.next),
                });
                if (response.page !== page) setPage(response.page);
                if (response.page_size !== pageSize) setPageSize(response.page_size);
            } catch (requestError) {
                if (!controller.signal.aborted) {
                    setError(getApiError(requestError, "Unable to load products. Please try again."));
                }
            } finally {
                if (!controller.signal.aborted) setLoading(false);
            }
        };

        loadProducts();
        return () => controller.abort();
    }, [page, pageSize, searchTerm, category, publication, stockStatus, reloadKey]);

    const hasActiveFilters = Boolean(searchInput.trim() || searchTerm || category || publication || stockStatus);

    const clearFilters = () => {
        setSearchInput("");
        setSearchTerm("");
        setCategory("");
        setPublication("");
        setStockStatus("");
        setPage(1);
    };

    const handlePageSizeChange = (event) => {
        setPageSize(Number(event.target.value));
        setPage(1);
    };

    const openDeleteDialog = (product) => {
        setDeleteError("");
        setDeleteTarget(product);
    };

    const closeDeleteDialog = () => {
        if (deleteInProgressRef.current) return;
        setDeleteTarget(null);
        setDeleteError("");
    };

    const handleDeleteProduct = async () => {
        if (!deleteTarget || deleteInProgressRef.current) return;

        setDeleting(true);
        deleteInProgressRef.current = true;
        setDeleteError("");

        try {
            const response = await deleteAdminProduct(deleteTarget.id);
            if (!response?.success) {
                throw new Error(response?.message || "The product could not be deleted.");
            }

            const deletedName = deleteTarget.name;
            setDeleteTarget(null);
            setDeleteError("");
            notifyProductDeletionOutcome({
                success: true,
                message: response.message || `“${deletedName}” was deleted.`,
                notifySuccess,
                notifyError,
            });
            focusHeadingAfterCloseRef.current = true;

            if (products.length === 1 && page > 1) {
                setPage((currentPage) => Math.max(1, currentPage - 1));
            } else {
                setReloadKey((currentKey) => currentKey + 1);
            }
        } catch (requestError) {
            if (requestError.response?.status === 404) {
                setDeleteTarget(null);
                setDeleteError("");
                notifyProductDeletionOutcome({
                    success: true,
                    message: "This product no longer exists. The product list has been refreshed.",
                    notifySuccess,
                    notifyError,
                });
                focusHeadingAfterCloseRef.current = true;
                if (products.length === 1 && page > 1) {
                    setPage((currentPage) => Math.max(1, currentPage - 1));
                } else {
                    setReloadKey((currentKey) => currentKey + 1);
                }
            } else {
                setDeleteError("");
                notifyProductDeletionOutcome({
                    success: false,
                    message: getApiError(requestError, "The product could not be deleted. Please try again."),
                    notifySuccess,
                    notifyError,
                });
            }
        } finally {
            setDeleting(false);
            deleteInProgressRef.current = false;
        }
    };

    const handleDeleteDialogKeyDown = (event) => {
        if (event.key !== "Tab") return;
        const controls = deleteDialogRef.current?.querySelectorAll("button:not(:disabled)");
        const first = controls?.[0];
        const last = controls?.[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first?.focus();
        }
    };

    return (
        <section className="admin-products-page" aria-labelledby="admin-products-title">
            <div className="admin-products-heading">
                <div>
                    <p className="admin-products-eyebrow">CATALOG</p>
                    <h2 id="admin-products-title" ref={productsHeadingRef} tabIndex={-1}>Products</h2>
                    <p>Review products, inventory, and publication status.</p>
                </div>
                <Link
                    to="/admin/products/new"
                    className="admin-products-add-button"
                    aria-label="Add product"
                >
                    <Plus size={16} aria-hidden="true" />
                    <span>Add Product</span>
                </Link>
            </div>

            <div className="admin-products-toolbar" role="search">
                <div className="admin-products-filter-field admin-products-search-group">
                    <label htmlFor="admin-products-search">Search products</label>
                    <div className="admin-products-search-field">
                        <Search size={17} aria-hidden="true" />
                        <input
                            id="admin-products-search"
                            type="text"
                            value={searchInput}
                            onChange={(event) => setSearchInput(event.target.value)}
                            placeholder="Search by product name"
                            aria-label="Search products by name"
                        />
                        {searchInput && (
                            <button
                                type="button"
                                className="admin-products-clear-search"
                                onClick={() => {
                                    setSearchInput("");
                                    setSearchTerm("");
                                    setPage(1);
                                }}
                                aria-label="Clear product search"
                            >
                                <X size={15} aria-hidden="true" />
                            </button>
                        )}
                    </div>
                </div>

                <div className="admin-products-filter-field">
                    <label htmlFor="admin-products-category">Category</label>
                    <select
                        id="admin-products-category"
                        value={category}
                        onChange={(event) => { setCategory(event.target.value); setPage(1); }}
                        disabled={loadingCategories || Boolean(categoryError)}
                    >
                        <option value="">All categories</option>
                        {categories.map((item) => (
                            <option key={item.id} value={item.id}>
                                {item.name}{item.is_active ? "" : " (Inactive)"}
                            </option>
                        ))}
                    </select>
                </div>

                <div className="admin-products-filter-field">
                    <label htmlFor="admin-products-publication">Publication</label>
                    <select
                        id="admin-products-publication"
                        value={publication}
                        onChange={(event) => { setPublication(event.target.value); setPage(1); }}
                    >
                        <option value="">All statuses</option>
                        <option value="true">Published</option>
                        <option value="false">Unpublished</option>
                    </select>
                </div>

                <div className="admin-products-filter-field">
                    <label htmlFor="admin-products-stock">Stock</label>
                    <select
                        id="admin-products-stock"
                        value={stockStatus}
                        onChange={(event) => { setStockStatus(event.target.value); setPage(1); }}
                    >
                        <option value="">All stock</option>
                        <option value="in_stock">In stock</option>
                        <option value="out_of_stock">Out of stock</option>
                    </select>
                </div>

                <button
                    type="button"
                    className="admin-products-clear-filters"
                    onClick={clearFilters}
                    disabled={!hasActiveFilters}
                >
                    <RotateCcw size={14} aria-hidden="true" />
                    <span>Clear filters</span>
                </button>
            </div>

            {categoryError && (
                <div className="admin-products-category-error" role="alert">
                    <span>{categoryError}</span>
                    <button type="button" onClick={() => setCategoryReloadKey((current) => current + 1)} disabled={loadingCategories}>
                        Retry categories
                    </button>
                </div>
            )}

            <AdminProductStockSummary totalStock={totalStock} loading={loading} error={error} />

            <div className="admin-products-count" aria-live="polite">
                {pagination ? `${pagination.count} ${pagination.count === 1 ? "product" : "products"}` : ""}
            </div>

            {loading ? (
                <div className="admin-products-state" role="status" aria-live="polite">
                    <span className="admin-products-spinner" aria-hidden="true" />
                    <p>Loading products…</p>
                </div>
            ) : error ? (
                <div className="admin-products-state admin-products-state-error" role="alert">
                    <h3>Products could not be loaded</h3>
                    <p>{error}</p>
                    <button type="button" onClick={() => setReloadKey((current) => current + 1)}>
                        <RotateCcw size={15} aria-hidden="true" /> Try again
                    </button>
                </div>
            ) : products.length === 0 ? (
                <div className="admin-products-state">
                    <span className="admin-products-empty-icon" aria-hidden="true"><Search size={20} /></span>
                    <h3>{hasActiveFilters ? "No matching products" : "No products yet"}</h3>
                    <p>{hasActiveFilters
                        ? "Try changing or clearing your search and filters."
                        : "Products will appear here when they are added to the catalog."}</p>
                    {hasActiveFilters && (
                        <button type="button" className="admin-products-empty-clear" onClick={clearFilters}>Clear search and filters</button>
                    )}
                </div>
            ) : (
                <div className="admin-products-table-wrap">
                    <table className="admin-products-table">
                        <caption className="admin-products-visually-hidden">Admin product catalog</caption>
                        <thead>
                            <tr>
                                <th scope="col">ID</th>
                                <th scope="col">Product</th>
                                <th scope="col">Category</th>
                                <th scope="col">Price</th>
                                <th scope="col">Quantity</th>
                                <th scope="col">Publication</th>
                                <th scope="col">Stock status</th>
                                <th scope="col">Actions</th>
                            </tr>
                        </thead>
                        <tbody>
                            {products.map((product) => (
                                <tr key={product.id}>
                                    <td className="admin-products-id">{product.id}</td>
                                    <td>
                                        <div className="admin-products-product-cell">
                                            <ProductThumbnail product={product} />
                                            <div className="admin-products-product-copy">
                                                <strong title={product.name}>{product.name}</strong>
                                                <small>{product.slug}</small>
                                            </div>
                                        </div>
                                    </td>
                                    <td>
                                        <span className="admin-products-category-name" title={product.category?.name || "Category unavailable"}>
                                            {product.category?.name || "—"}
                                        </span>
                                    </td>
                                    <td className="admin-products-price">{formatPrice(product.price)}</td>
                                    <td>{product.stock_quantity ?? "—"}</td>
                                    <td>
                                        <span className={`admin-products-status ${product.is_published ? "is-published" : "is-unpublished"}`}>
                                            {product.is_published ? "Published" : "Unpublished"}
                                        </span>
                                    </td>
                                    <td>
                                        <span className={`admin-products-status ${product.stock_quantity > 0 ? "is-in-stock" : "is-out-of-stock"}`}>
                                            {product.stock_quantity > 0 ? "In stock" : "Out of stock"}
                                        </span>
                                    </td>
                                    <td>
                                        <div className="admin-products-actions" aria-label={`Actions for ${product.name}`}>
                                            <button type="button" disabled title="Product viewing will be available in a later step" aria-label={`View ${product.name} (coming soon)`}>
                                                <Eye size={15} aria-hidden="true" />
                                            </button>
                                            <Link
                                                to={`/admin/products/${encodeURIComponent(product.id)}/edit`}
                                                aria-label={`Edit ${product.name}`}
                                                title={`Edit ${product.name}`}
                                            >
                                                <Pencil size={15} aria-hidden="true" />
                                            </Link>
                                            <button
                                                type="button"
                                                onClick={() => openDeleteDialog(product)}
                                                title={`Delete ${product.name}`}
                                                aria-label={`Delete ${product.name}`}
                                            >
                                                <Trash2 size={15} aria-hidden="true" />
                                            </button>
                                        </div>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {!loading && !error && pagination?.count > 0 && (
                <div className="admin-products-pagination">
                    <div className="admin-products-pagination-info">
                        <span>Page {pagination.page} of {pagination.totalPages}</span>
                        <label htmlFor="admin-products-page-size">Rows per page</label>
                        <select id="admin-products-page-size" value={pageSize} onChange={handlePageSizeChange}>
                            <option value={10}>10</option>
                            <option value={20}>20</option>
                            <option value={50}>50</option>
                        </select>
                    </div>
                    <div className="admin-products-pagination-buttons">
                        <button
                            type="button"
                            onClick={() => setPage(pagination.page - 1)}
                            disabled={!pagination.hasPrevious || loading}
                            aria-label="Previous page"
                        >
                            <ChevronLeft size={16} aria-hidden="true" /> Previous
                        </button>
                        <button
                            type="button"
                            onClick={() => setPage(pagination.page + 1)}
                            disabled={!pagination.hasNext || loading}
                            aria-label="Next page"
                        >
                            Next <ChevronRight size={16} aria-hidden="true" />
                        </button>
                    </div>
                </div>
            )}

            {deleteTarget && (
                <div className="admin-product-delete-backdrop">
                    <section
                        ref={deleteDialogRef}
                        className="admin-product-delete-dialog"
                        role="alertdialog"
                        aria-modal="true"
                        aria-labelledby="admin-product-delete-title"
                        aria-describedby="admin-product-delete-description"
                        onKeyDown={handleDeleteDialogKeyDown}
                    >
                        <button
                            type="button"
                            className="admin-product-delete-close"
                            onClick={closeDeleteDialog}
                            disabled={deleting}
                            aria-label="Close delete confirmation"
                        >
                            <X size={18} aria-hidden="true" />
                        </button>
                        <h2 id="admin-product-delete-title">Delete product?</h2>
                        <p id="admin-product-delete-description">
                            Delete <strong>“{deleteTarget.name}”</strong>? This is a soft delete: the product record and its images are retained, and it will no longer appear in the active product catalog.
                        </p>
                        {deleteError && <p className="admin-product-delete-error" role="alert">{deleteError}</p>}
                        <div className="admin-product-delete-actions">
                            <button
                                ref={deleteCancelRef}
                                type="button"
                                className="admin-product-delete-cancel"
                                onClick={closeDeleteDialog}
                                disabled={deleting}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="admin-product-delete-confirm"
                                onClick={handleDeleteProduct}
                                disabled={deleting}
                            >
                                {deleting ? "Deleting…" : "Delete product"}
                            </button>
                        </div>
                    </section>
                </div>
            )}
        </section>
    );
}
