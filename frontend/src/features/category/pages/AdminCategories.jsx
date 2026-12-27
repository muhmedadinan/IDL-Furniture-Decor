import { useCallback, useEffect, useRef, useState } from "react";
import { Pencil, Plus, Search, ToggleLeft, ToggleRight, Trash2, X } from "lucide-react";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import {
    createAdminCategory,
    deleteAdminCategory,
    getAdminCategories,
    getAdminCategory,
    setAdminCategoryActive,
    updateAdminCategory,
} from "../../../services/adminCategoryService";
import "./AdminCategories.css";

function formatCreatedDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";

    return new Intl.DateTimeFormat(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
    }).format(date);
}

function getApiError(error) {
    const fieldErrors = error.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const firstError = Object.values(fieldErrors).flat().find(Boolean);
        if (firstError) return firstError;
    }

    return error.response?.data?.message
        || error.response?.data?.detail
        || error.message
        || "Unable to load categories. Please try again.";
}

export default function AdminCategories() {
    const [categoryDialogMode, setCategoryDialogMode] = useState(null);
    const [editCategoryId, setEditCategoryId] = useState(null);
    const [deleteTarget, setDeleteTarget] = useState(null);
    const [statusTarget, setStatusTarget] = useState(null);
    const [statusPending, setStatusPending] = useState(false);
    const [deleteError, setDeleteError] = useState("");
    const [editLoading, setEditLoading] = useState(false);
    const [editLoadError, setEditLoadError] = useState("");
    const [formData, setFormData] = useState({ name: "", description: "" });
    const [fieldErrors, setFieldErrors] = useState({});
    const [formError, setFormError] = useState("");
    const [formSubmitting, setFormSubmitting] = useState(false);
    const [successMessage, setSuccessMessage] = useState("");
    const addCategoryButtonRef = useRef(null);
    const categoryNameInputRef = useRef(null);
    const dialogCloseButtonRef = useRef(null);
    const createDialogRef = useRef(null);
    const closeDialogRef = useRef(() => {});
    const submittingRef = useRef(false);
    const editRequestIdRef = useRef(0);
    const [categories, setCategories] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [searchInput, setSearchInput] = useState("");
    const [searchTerm, setSearchTerm] = useState("");
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(10);
    const [pagination, setPagination] = useState(null);
    const [reloadKey, setReloadKey] = useState(0);

    const isEditing = categoryDialogMode === "edit";
    const isDeleting = categoryDialogMode === "delete";
    const isChangingStatus = categoryDialogMode === "status";
    const isDialogOpen = categoryDialogMode !== null;

    const closeCategoryDialog = useCallback(() => {
        if (submittingRef.current || statusPending) return;
        editRequestIdRef.current += 1;
        setCategoryDialogMode(null);
        setEditCategoryId(null);
        setEditLoading(false);
        setEditLoadError("");
        setDeleteTarget(null);
        setStatusTarget(null);
        setDeleteError("");
        setFieldErrors({});
        setFormError("");
    }, [statusPending]);

    useEffect(() => {
        closeDialogRef.current = closeCategoryDialog;
        if (!statusPending) submittingRef.current = formSubmitting;
    }, [closeCategoryDialog, formSubmitting, statusPending]);

    useEffect(() => {
        if (!isDialogOpen) return undefined;

        const previouslyFocused = document.activeElement;
        (categoryNameInputRef.current || dialogCloseButtonRef.current)?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !submittingRef.current) {
                closeDialogRef.current();
            }
        };
        document.addEventListener("keydown", handleKeyDown);

        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            previouslyFocused?.focus?.();
        };
    }, [isDialogOpen]);

    useEffect(() => {
        if (isDialogOpen && !editLoading) categoryNameInputRef.current?.focus();
    }, [isDialogOpen, editLoading, editCategoryId]);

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
        const controller = new AbortController();

        const loadCategories = async () => {
            setLoading(true);
            setError("");

            try {
                const response = await getAdminCategories({
                    page,
                    pageSize,
                    search: searchTerm,
                    signal: controller.signal,
                });
                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.categories)) {
                    throw new Error(response?.message || "The category list could not be loaded.");
                }
                if (
                    !Number.isInteger(response.count) || response.count < 0
                    || !Number.isInteger(response.page) || response.page < 1
                    || !Number.isInteger(response.page_size) || response.page_size < 1
                    || !Number.isInteger(response.total_pages) || response.total_pages < 1
                ) {
                    throw new Error("The category list returned invalid pagination data.");
                }

                setCategories(response.categories);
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
                if (!controller.signal.aborted) setError(getApiError(requestError));
            } finally {
                if (!controller.signal.aborted) setLoading(false);
            }
        };

        loadCategories();
        return () => controller.abort();
    }, [page, pageSize, reloadKey, searchTerm]);

    const handleSearchSubmit = (event) => {
        event.preventDefault();
        setPage(1);
        setSearchTerm(searchInput.trim());
    };

    const clearSearch = () => {
        setSearchInput("");
        setSearchTerm("");
        setPage(1);
    };

    const handlePageSizeChange = (event) => {
        setPageSize(Number(event.target.value));
        setPage(1);
    };

    const handleFormChange = (event) => {
        const { name, value } = event.target;
        setFormData((current) => ({ ...current, [name]: value }));
        setFieldErrors((current) => ({ ...current, [name]: "" }));
        setFormError("");
        setSuccessMessage("");
    };

    const loadCategoryForEdit = async (categoryId) => {
        const requestId = editRequestIdRef.current + 1;
        editRequestIdRef.current = requestId;
        setEditCategoryId(categoryId);
        setEditLoading(true);
        setEditLoadError("");
        setFormData({ name: "", description: "" });
        setFieldErrors({});
        setFormError("");

        try {
            const response = await getAdminCategory(categoryId);
            if (requestId !== editRequestIdRef.current) return;
            if (
                !response?.success
                || !response.category
                || String(response.category.id) !== String(categoryId)
            ) {
                throw new Error(response?.message || "The category could not be loaded.");
            }

            setFormData({
                name: response.category.name || "",
                description: response.category.description || "",
            });
        } catch (requestError) {
            if (requestId === editRequestIdRef.current) {
                setEditLoadError(getApiError(requestError));
            }
        } finally {
            if (requestId === editRequestIdRef.current) setEditLoading(false);
        }
    };

    const openCreateDialog = () => {
        setEditCategoryId(null);
        setEditLoadError("");
        setEditLoading(false);
        setFormData({ name: "", description: "" });
        setFieldErrors({});
        setFormError("");
        setCategoryDialogMode("create");
    };

    const openEditDialog = (categoryId) => {
        setCategoryDialogMode("edit");
        loadCategoryForEdit(categoryId);
    };

    const openDeleteDialog = (category) => {
        setDeleteTarget(category);
        setDeleteError("");
        setCategoryDialogMode("delete");
    };

    const openStatusDialog = (category) => {
        setStatusTarget(category);
        setCategoryDialogMode("status");
    };

    const handleCategoryStatusChange = async () => {
        if (!statusTarget || statusPending || submittingRef.current) return;

        const nextIsActive = !statusTarget.is_active;
        submittingRef.current = true;
        setStatusPending(true);
        try {
            const response = await setAdminCategoryActive(statusTarget.id, nextIsActive);
            if (
                !response?.success
                || response.category?.id !== statusTarget.id
                || response.category?.is_active !== nextIsActive
            ) {
                throw new Error(response?.message || "The category status could not be updated.");
            }

            setCategories((current) => current.map((category) => (
                category.id === response.category.id
                    ? { ...category, is_active: response.category.is_active }
                    : category
            )));
            setCategoryDialogMode(null);
            setStatusTarget(null);
            notifySuccess(`Category ${nextIsActive ? "activated" : "deactivated"} successfully.`);
        } catch (requestError) {
            notifyError(getApiError(requestError));
        } finally {
            submittingRef.current = false;
            setStatusPending(false);
        }
    };

    const handleSaveCategory = async (event) => {
        event.preventDefault();
        if (submittingRef.current) return;

        const name = formData.name.trim();
        if (!name) {
            setFieldErrors({ name: "Category name is required." });
            categoryNameInputRef.current?.focus();
            return;
        }

        setFieldErrors({});
        setFormError("");
        setFormSubmitting(true);
        submittingRef.current = true;

        try {
            const requestData = { name, description: formData.description };
            const response = isEditing
                ? await updateAdminCategory(editCategoryId, requestData)
                : await createAdminCategory(requestData);
            if (!response?.success || !response.category) {
                throw new Error(response?.message || `The category could not be ${isEditing ? "updated" : "created"}.`);
            }

            setCategoryDialogMode(null);
            setEditCategoryId(null);
            setFormData({ name: "", description: "" });
            if (!isEditing) {
                setSearchInput("");
                setSearchTerm("");
                setPage(1);
            }
            setSuccessMessage(response.message || `Category ${isEditing ? "updated" : "created"} successfully.`);
            setReloadKey((key) => key + 1);
        } catch (requestError) {
            const backendErrors = requestError.response?.data?.errors;
            if (backendErrors && typeof backendErrors === "object") {
                const nextFieldErrors = {};
                for (const field of ["name", "description"]) {
                    const message = backendErrors[field];
                    if (Array.isArray(message) && message.length) {
                        nextFieldErrors[field] = message[0];
                    } else if (typeof message === "string") {
                        nextFieldErrors[field] = message;
                    }
                }
                setFieldErrors(nextFieldErrors);
                const generalError = Object.entries(backendErrors)
                    .filter(([field]) => !["name", "description"].includes(field))
                    .map(([, messages]) => Array.isArray(messages) ? messages[0] : messages)
                    .find(Boolean);
                if (Object.keys(nextFieldErrors).length) setFormError("");
                else {
                    setFormError("");
                    notifyError(generalError || requestError.response?.data?.message || `The category could not be ${isEditing ? "updated" : "created"}.`);
                }
            } else {
                setFormError("");
                notifyError(
                    requestError.response?.data?.message
                    || requestError.response?.data?.detail
                    || requestError.message
                    || `The category could not be ${isEditing ? "updated" : "created"}. Please try again.`,
                );
            }
        } finally {
            setFormSubmitting(false);
            submittingRef.current = false;
        }
    };

    const handleDeleteCategory = async () => {
        if (!deleteTarget || submittingRef.current) return;

        setDeleteError("");
        setFormSubmitting(true);
        submittingRef.current = true;

        try {
            const response = await deleteAdminCategory(deleteTarget.id);
            if (!response?.success) {
                throw new Error(response?.message || "The category could not be deleted.");
            }

            setSuccessMessage(response.message || "Category deleted successfully.");
            setCategoryDialogMode(null);
            setDeleteTarget(null);

            if (categories.length === 1 && page > 1) {
                setPage((currentPage) => Math.max(1, currentPage - 1));
            } else {
                setReloadKey((key) => key + 1);
            }
        } catch (requestError) {
            setDeleteError("");
            notifyError(
                requestError.response?.data?.message
                || requestError.response?.data?.detail
                || requestError.message
                || "The category could not be deleted. Please try again.",
            );
        } finally {
            setFormSubmitting(false);
            submittingRef.current = false;
        }
    };

    const handleDialogKeyDown = (event) => {
        if (event.key !== "Tab") return;
        const controls = createDialogRef.current?.querySelectorAll(
            "input:not(:disabled), textarea:not(:disabled), button:not(:disabled)",
        );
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
        <section className="admin-categories-page" aria-labelledby="admin-categories-heading">
            <FeedbackMessage type="success" message={successMessage} className="admin-categories-success" onDismiss={() => setSuccessMessage("")} />
            <div className="admin-categories-heading">
                <div>
                    <p className="admin-categories-eyebrow">CATALOG MANAGEMENT</p>
                    <h2 id="admin-categories-heading">Categories</h2>
                    <p>Browse and search the store categories.</p>
                </div>
                {!loading && !error && pagination && (
                    <span className="admin-categories-count">
                        {pagination.count} {pagination.count === 1 ? "category" : "categories"} total
                    </span>
                )}
                <button
                    ref={addCategoryButtonRef}
                    type="button"
                    className="admin-categories-add-button"
                    onClick={openCreateDialog}
                >
                    <Plus size={16} aria-hidden="true" />
                    <span>Add Category</span>
                </button>
            </div>

            <form className="admin-categories-search" role="search" onSubmit={handleSearchSubmit}>
                <label htmlFor="admin-categories-search-input">Search categories</label>
                <div className="admin-categories-search-controls">
                    <div className="admin-categories-search-field">
                        <Search size={18} aria-hidden="true" />
                        <input
                            id="admin-categories-search-input"
                            type="search"
                            value={searchInput}
                            onChange={(event) => setSearchInput(event.target.value)}
                            placeholder="Search by category name"
                            autoComplete="off"
                        />
                        {searchInput && (
                            <button
                                type="button"
                                className="admin-categories-search-clear"
                                onClick={clearSearch}
                                aria-label="Clear category search"
                            >
                                <X size={16} aria-hidden="true" />
                            </button>
                        )}
                    </div>
                    <button type="submit" className="admin-categories-search-submit" disabled={loading}>
                        Search
                    </button>
                </div>
            </form>

            <div className="admin-categories-table-card" aria-busy={loading}>
                {loading ? (
                    <div className="admin-categories-state" role="status" aria-live="polite">
                        <span className="admin-categories-spinner" aria-hidden="true" />
                        <p>Loading categories…</p>
                    </div>
                ) : error ? (
                    <div className="admin-categories-state" role="alert">
                        <strong>Couldn’t load categories</strong>
                        <p>{error}</p>
                        <button
                            type="button"
                            className="admin-categories-retry"
                            onClick={() => setReloadKey((key) => key + 1)}
                        >
                            Try again
                        </button>
                    </div>
                ) : categories.length === 0 ? (
                    <div className="admin-categories-state" role="status">
                        <strong>{searchTerm ? "No matching categories" : "No categories yet"}</strong>
                        <p>
                            {searchTerm
                                ? `No categories match “${searchTerm}”. Try another search.`
                                : "Categories will appear here after they are created."}
                        </p>
                    </div>
                ) : (
                    <div className="admin-categories-table-scroll" role="region" aria-label="Category list" tabIndex={0}>
                        <table className="admin-categories-table">
                            <thead>
                                <tr>
                                    <th scope="col">ID</th>
                                    <th scope="col">Category name</th>
                                    <th scope="col">Slug</th>
                                    <th scope="col">Description</th>
                                    <th scope="col">Status</th>
                                    <th scope="col">Created</th>
                                    <th scope="col">Actions</th>
                                </tr>
                            </thead>
                            <tbody>
                                {categories.map((category) => (
                                    <tr key={category.id}>
                                        <td className="admin-category-id">{category.id}</td>
                                        <td className="admin-category-name" title={category.name}>{category.name || "—"}</td>
                                        <td className="admin-category-slug" title={category.slug}>{category.slug || "—"}</td>
                                        <td className="admin-category-description" title={category.description || ""}>
                                            {category.description || "—"}
                                        </td>
                                        <td>
                                            <span className={`admin-category-status ${category.is_active ? "admin-category-status-active" : "admin-category-status-inactive"}`}>
                                                {category.is_active ? "Active" : "Inactive"}
                                            </span>
                                        </td>
                                        <td className="admin-category-date">
                                            {category.created_at
                                                ? <time dateTime={category.created_at}>{formatCreatedDate(category.created_at)}</time>
                                                : "—"}
                                        </td>
                                        <td className="admin-category-actions">
                                            <div className="admin-category-action-group">
                                                <button
                                                    type="button"
                                                    className="admin-category-status-action"
                                                    onClick={() => openStatusDialog(category)}
                                                    disabled={loading || statusPending}
                                                    aria-label={`${category.is_active ? "Deactivate" : "Activate"} ${category.name || "category"}`}
                                                >
                                                    {category.is_active
                                                        ? <><ToggleLeft size={14} aria-hidden="true" /><span>Deactivate</span></>
                                                        : <><ToggleRight size={14} aria-hidden="true" /><span>Activate</span></>}
                                                </button>
                                                <button
                                                    type="button"
                                                    className="admin-category-edit-button"
                                                    onClick={() => openEditDialog(category.id)}
                                                    aria-label={`Edit ${category.name || "category"}`}
                                                >
                                                    <Pencil size={14} aria-hidden="true" />
                                                    <span>Edit</span>
                                                </button>
                                                <button
                                                    type="button"
                                                    className="admin-category-delete-button"
                                                    onClick={() => openDeleteDialog(category)}
                                                    aria-label={`Delete ${category.name || "category"}`}
                                                >
                                                    <Trash2 size={14} aria-hidden="true" />
                                                    <span>Delete</span>
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>

            {!loading && !error && pagination && pagination.count > 0 && (
                <div className="admin-category-pagination">
                    <div className="admin-category-pagination-info">
                        <span>Page {pagination.page} of {pagination.totalPages}</span>
                        <label htmlFor="admin-category-page-size">Rows per page</label>
                        <select id="admin-category-page-size" value={pageSize} onChange={handlePageSizeChange}>
                            <option value={10}>10</option>
                            <option value={20}>20</option>
                            <option value={50}>50</option>
                        </select>
                    </div>
                    <div className="admin-category-pagination-buttons">
                        <button
                            type="button"
                            className="admin-category-page-button"
                            onClick={() => setPage(pagination.page - 1)}
                            disabled={!pagination.hasPrevious || loading}
                        >
                            Previous
                        </button>
                        <button
                            type="button"
                            className="admin-category-page-button"
                            onClick={() => setPage(pagination.page + 1)}
                            disabled={!pagination.hasNext || loading}
                        >
                            Next
                        </button>
                    </div>
                </div>
            )}

            {isDialogOpen && (
                <div className="admin-category-dialog-backdrop">
                    <section
                        ref={createDialogRef}
                        className="admin-category-create-dialog"
                        role={isDeleting || isChangingStatus ? "alertdialog" : "dialog"}
                        aria-modal="true"
                        aria-labelledby="admin-category-dialog-title"
                        aria-describedby="admin-category-dialog-description"
                        onKeyDown={handleDialogKeyDown}
                    >
                        <button
                            ref={dialogCloseButtonRef}
                            type="button"
                            className="admin-category-dialog-close"
                            onClick={closeCategoryDialog}
                            disabled={formSubmitting || statusPending}
                            aria-label={`Close ${isDeleting ? "delete confirmation" : isChangingStatus ? "status confirmation" : isEditing ? "edit" : "create"} category dialog`}
                        >
                            <X size={18} aria-hidden="true" />
                        </button>
                        <h2 id="admin-category-dialog-title">
                            {isDeleting
                                ? "Delete Category?"
                                : isChangingStatus
                                    ? `${statusTarget?.is_active ? "Deactivate" : "Activate"} Category?`
                                    : isEditing ? "Edit Category" : "Add Category"}
                        </h2>
                        <p id="admin-category-dialog-description">
                            {isChangingStatus
                                ? statusTarget?.is_active
                                    ? `Deactivate “${statusTarget?.name || "this category"}”? Products will remain unchanged and will not be visible to customers while the category is inactive.`
                                    : `Activate “${statusTarget?.name || "this category"}”? Its eligible published products can become visible to customers again.`
                                : isDeleting
                                ? `Delete “${deleteTarget?.name || "this category"}”? It will be removed from the category list. This action can’t be undone from this page.`
                                : isEditing
                                    ? "Update the name or description for this store category."
                                    : "Enter a name and optional description for this store category."}
                        </p>
                        {isChangingStatus ? (
                            <>
                                {statusPending && <p className="admin-category-form-state" role="status">Updating category status…</p>}
                                <div className="admin-category-form-actions">
                                    <button
                                        type="button"
                                        className="admin-category-form-cancel"
                                        onClick={closeCategoryDialog}
                                        disabled={statusPending}
                                    >
                                        Cancel
                                    </button>
                                    <button
                                        type="button"
                                        className="admin-category-form-submit"
                                        onClick={handleCategoryStatusChange}
                                        disabled={statusPending}
                                    >
                                        {statusPending ? "Updating…" : statusTarget?.is_active ? "Deactivate category" : "Activate category"}
                                    </button>
                                </div>
                            </>
                        ) : isDeleting ? (
                            <>
                                {deleteError && <p className="admin-category-form-error" role="alert">{deleteError}</p>}
                                <div className="admin-category-form-actions">
                                    <button
                                        type="button"
                                        className="admin-category-form-cancel"
                                        onClick={closeCategoryDialog}
                                        disabled={formSubmitting}
                                    >
                                        Cancel
                                    </button>
                                    <button
                                        type="button"
                                        className="admin-category-form-delete"
                                        onClick={handleDeleteCategory}
                                        disabled={formSubmitting}
                                    >
                                        {formSubmitting ? "Deleting…" : "Delete category"}
                                    </button>
                                </div>
                            </>
                        ) : editLoading ? (
                            <div className="admin-category-form-state" role="status" aria-live="polite">
                                <span className="admin-categories-spinner" aria-hidden="true" />
                                <p>Loading category…</p>
                            </div>
                        ) : editLoadError ? (
                            <div className="admin-category-form-load-error" role="alert">
                                <p>{editLoadError}</p>
                                <button
                                    type="button"
                                    className="admin-category-form-retry"
                                    onClick={() => loadCategoryForEdit(editCategoryId)}
                                    disabled={formSubmitting}
                                >
                                    Try again
                                </button>
                            </div>
                        ) : (
                            <>
                                {formError && <p className="admin-category-form-error" role="alert">{formError}</p>}
                                <form onSubmit={handleSaveCategory} noValidate>
                                    <div className="admin-category-form-field">
                                        <label htmlFor="admin-category-name">Category name <span aria-hidden="true">*</span></label>
                                        <input
                                            ref={categoryNameInputRef}
                                            id="admin-category-name"
                                            name="name"
                                            type="text"
                                            value={formData.name}
                                            onChange={handleFormChange}
                                            maxLength={120}
                                            required
                                            disabled={formSubmitting}
                                            aria-invalid={Boolean(fieldErrors.name)}
                                            aria-describedby={fieldErrors.name ? "admin-category-name-error" : undefined}
                                        />
                                        {fieldErrors.name && (
                                            <span className="admin-category-field-error" id="admin-category-name-error" role="alert">
                                                {fieldErrors.name}
                                            </span>
                                        )}
                                    </div>
                                    <div className="admin-category-form-field">
                                        <label htmlFor="admin-category-description">Description <span>(optional)</span></label>
                                        <textarea
                                            id="admin-category-description"
                                            name="description"
                                            value={formData.description}
                                            onChange={handleFormChange}
                                            rows={4}
                                            disabled={formSubmitting}
                                            aria-invalid={Boolean(fieldErrors.description)}
                                            aria-describedby={fieldErrors.description ? "admin-category-description-error" : undefined}
                                        />
                                        {fieldErrors.description && (
                                            <span className="admin-category-field-error" id="admin-category-description-error" role="alert">
                                                {fieldErrors.description}
                                            </span>
                                        )}
                                    </div>
                                    <div className="admin-category-form-actions">
                                        <button
                                            type="button"
                                            className="admin-category-form-cancel"
                                            onClick={closeCategoryDialog}
                                            disabled={formSubmitting}
                                        >
                                            Cancel
                                        </button>
                                        <button
                                            type="submit"
                                            className="admin-category-form-submit"
                                            disabled={formSubmitting}
                                        >
                                            {formSubmitting
                                                ? isEditing ? "Saving…" : "Creating…"
                                                : isEditing ? "Save Changes" : "Create category"}
                                        </button>
                                    </div>
                                </form>
                            </>
                        )}
                    </section>
                </div>
            )}
        </section>
    );
}
