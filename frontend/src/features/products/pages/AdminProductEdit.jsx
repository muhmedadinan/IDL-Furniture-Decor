import { useEffect, useRef, useState } from "react";
import {
    ArrowLeft,
    ImagePlus,
    LoaderCircle,
    RotateCcw,
    Save,
    Star,
    Trash2,
    Upload,
    X,
} from "lucide-react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import ProductImageCropDialog from "../../../components/admin/ProductImageCropDialog";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { getAdminCategories } from "../../../services/adminCategoryService";
import {
    deleteAdminProductImage,
    getAdminProduct,
    getAdminProductImages,
    updateAdminProduct,
    updateAdminProductImage,
    uploadAdminProductImages,
} from "../../../services/adminProductService";
import { isValidProductQuantityLimit, MAX_CART_ITEM_QUANTITY } from "../../../utils/productQuantityLimit.js";
import "./AdminProductEdit.css";

const MAX_PRODUCT_IMAGES = 8;
const MAX_IMAGE_SIZE = 5 * 1024 * 1024;
const MIN_IMAGE_DIMENSION = 100;
const MAX_IMAGE_DIMENSION = 4000;
const MAX_IMAGE_SORT_ORDER = 32767;
const MAX_PRODUCT_PRICE = 9999999999.99;
const MAX_STOCK_QUANTITY = 2147483647;

function firstMessage(value) {
    if (typeof value === "string") return value;
    if (Array.isArray(value)) {
        for (const item of value) {
            const message = firstMessage(item);
            if (message) return message;
        }
    }
    if (value && typeof value === "object") {
        for (const item of Object.values(value)) {
            const message = firstMessage(item);
            if (message) return message;
        }
    }
    return "";
}

function getApiError(error, fallback) {
    return firstMessage(error.response?.data?.errors)
        || error.response?.data?.message
        || error.response?.data?.detail
        || error.message
        || fallback;
}

function getFieldErrors(errors) {
    if (!errors || typeof errors !== "object") return {};
    return Object.fromEntries(
        ["name", "description", "price", "category", "stock_quantity", "maximum_quantity_per_customer", "is_published"]
            .filter((field) => errors[field])
            .map((field) => [
                field === "stock_quantity" ? "stockQuantity"
                    : field === "maximum_quantity_per_customer" ? "maxQuantityPerCustomer"
                        : field === "is_published" ? "isPublished" : field,
                firstMessage(errors[field]),
            ]),
    );
}

function getFormFromProduct(product) {
    return {
        name: product.name || "",
        description: product.description || "",
        price: String(product.price ?? ""),
        category: String(product.category?.id ?? ""),
        stockQuantity: String(product.stock_quantity ?? 0),
        maxQuantityPerCustomer: String(product.maximum_quantity_per_customer ?? MAX_CART_ITEM_QUANTITY),
        isPublished: product.is_published ? "true" : "false",
    };
}

function mapServerImage(image) {
    return {
        id: image.id,
        imageUrl: image.image || "",
        altText: image.alt_text || "",
        sortOrder: String(image.sort_order ?? 0),
        isPrimary: Boolean(image.is_primary),
        savedAltText: image.alt_text || "",
        savedSortOrder: String(image.sort_order ?? 0),
        savedIsPrimary: Boolean(image.is_primary),
    };
}

function getProductPatch(form, original) {
    if (!original) return {};
    const patch = {};
    const originalForm = getFormFromProduct(original);

    if (form.name.trim() !== originalForm.name) patch.name = form.name.trim();
    if (form.description.trim() !== originalForm.description) patch.description = form.description.trim();
    if (form.price.trim() !== originalForm.price) patch.price = form.price.trim();
    if (form.category !== originalForm.category) patch.category = Number(form.category);
    if (form.stockQuantity !== originalForm.stockQuantity) patch.stock_quantity = Number(form.stockQuantity);
    if (form.maxQuantityPerCustomer !== originalForm.maxQuantityPerCustomer) {
        patch.maximum_quantity_per_customer = Number(form.maxQuantityPerCustomer);
    }
    if (form.isPublished !== originalForm.isPublished) patch.is_published = form.isPublished === "true";

    return patch;
}

function validateProductForm(form, categories, original) {
    const errors = {};
    const name = form.name.trim();
    const description = form.description.trim();
    const price = form.price.trim();
    const stock = form.stockQuantity.trim();
    const maxQuantity = form.maxQuantityPerCustomer.trim();
    const currentCategoryId = String(original?.category?.id ?? "");
    const retainsInactiveCategory = form.category === currentCategoryId
        && original?.category?.is_active === false;

    if (!name) errors.name = "Product name is required.";
    else if (name.length > 200) errors.name = "Product name cannot exceed 200 characters.";
    else if (!/\p{L}/u.test(name)) errors.name = "Product name must contain at least one letter.";

    if (!description) errors.description = "Description is required.";
    if (!/^(?:\d{1,10})(?:\.\d{1,2})?$/.test(price) || Number(price) <= 0) {
        errors.price = "Enter a positive price with no more than two decimal places.";
    } else if (Number(price) > MAX_PRODUCT_PRICE) {
        errors.price = "Price exceeds the maximum supported value.";
    }

    if (!form.category) errors.category = "Choose a category.";
    else if (
        !categories.some((category) => String(category.id) === form.category)
        && !retainsInactiveCategory
    ) {
        errors.category = "Choose an active, non-deleted category.";
    }

    if (!/^\d+$/.test(stock) || !Number.isSafeInteger(Number(stock)) || Number(stock) > MAX_STOCK_QUANTITY) {
        errors.stockQuantity = "Enter a whole stock quantity of zero or more.";
    }

    if (!isValidProductQuantityLimit(maxQuantity)) {
        errors.maxQuantityPerCustomer = `Enter a whole number from 1 to ${MAX_CART_ITEM_QUANTITY}.`;
    }

    return errors;
}

async function readImageDimensions(file) {
    if (typeof createImageBitmap === "function") {
        const bitmap = await createImageBitmap(file);
        const dimensions = { width: bitmap.width, height: bitmap.height };
        bitmap.close();
        return dimensions;
    }

    const previewUrl = URL.createObjectURL(file);
    try {
        return await new Promise((resolve, reject) => {
            const image = new Image();
            image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight });
            image.onerror = () => reject(new Error("This file is not a readable image."));
            image.src = previewUrl;
        });
    } finally {
        URL.revokeObjectURL(previewUrl);
    }
}

function validateImageType(file) {
    const allowedExtensions = {
        "image/jpeg": [".jpg", ".jpeg"],
        "image/png": [".png"],
        "image/webp": [".webp"],
    };
    const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
    return Boolean(allowedExtensions[file.type]?.includes(extension));
}

function mapNewImages(pendingImages, serverImages) {
    const orderedPending = pendingImages
        .map((image, index) => ({ image, index }))
        .sort((a, b) => Number(a.image.sortOrder) - Number(b.image.sortOrder) || a.index - b.index);
    return orderedPending.map(({ image }, index) => ({ localId: image.id, serverImage: serverImages[index] }));
}

function doesBatchMatch(attempt, addedImages) {
    if (attempt.metadata.length !== addedImages.length) return false;
    const expected = attempt.metadata
        .map((metadata, index) => ({ ...metadata, index }))
        .sort((a, b) => a.sort_order - b.sort_order || a.index - b.index);

    return addedImages.every((image, index) => (
        image.alt_text === expected[index].alt_text
        && image.sort_order === expected[index].sort_order
        && image.is_primary === expected[index].is_primary
    ));
}

function ProductImagePreview({ imageUrl, altText, fallbackLabel }) {
    const [failed, setFailed] = useState(false);
    if (!imageUrl || failed) {
        return <span className="admin-product-edit-image-fallback" aria-label={`${fallbackLabel}: image unavailable`}>IMG</span>;
    }
    return (
        <img
            className="admin-product-edit-image-preview"
            src={imageUrl}
            alt={altText || fallbackLabel}
            onError={() => setFailed(true)}
        />
    );
}

function ProductEditConfirmDialog({ open, title, message, confirmLabel, pending, onCancel, onConfirm }) {
    const dialogRef = useRef(null);
    const cancelRef = useRef(null);
    const onCancelRef = useRef(onCancel);
    const pendingRef = useRef(pending);

    useEffect(() => {
        onCancelRef.current = onCancel;
        pendingRef.current = pending;
    }, [onCancel, pending]);

    useEffect(() => {
        if (!open) return undefined;
        const previousFocus = document.activeElement;
        cancelRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !pendingRef.current) onCancelRef.current();
            if (event.key === "Tab") {
                const controls = dialogRef.current?.querySelectorAll("button:not(:disabled)");
                const first = controls?.[0];
                const last = controls?.[controls.length - 1];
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
            previousFocus?.focus?.();
        };
    }, [open]);

    if (!open) return null;

    return (
        <div className="admin-product-edit-dialog-backdrop">
            <section
                ref={dialogRef}
                className="admin-product-edit-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="admin-product-edit-dialog-title"
                aria-describedby="admin-product-edit-dialog-message"
            >
                <button type="button" className="admin-product-edit-dialog-close" onClick={onCancel} disabled={pending} aria-label="Close confirmation">
                    <X size={18} aria-hidden="true" />
                </button>
                <h2 id="admin-product-edit-dialog-title">{title}</h2>
                <p id="admin-product-edit-dialog-message">{message}</p>
                <div className="admin-product-edit-dialog-actions">
                    <button ref={cancelRef} type="button" onClick={onCancel} disabled={pending}>Cancel</button>
                    <button type="button" className="is-confirm" onClick={onConfirm} disabled={pending}>
                        {pending ? "Working…" : confirmLabel}
                    </button>
                </div>
            </section>
        </div>
    );
}

export default function AdminProductEdit() {
    const { productId } = useParams();
    const location = useLocation();
    const navigate = useNavigate();
    const [reloadKey, setReloadKey] = useState(0);
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState("");
    const [loadedProductId, setLoadedProductId] = useState(null);
    const [originalProduct, setOriginalProduct] = useState(null);
    const [form, setForm] = useState({ name: "", description: "", price: "", category: "", stockQuantity: "0", maxQuantityPerCustomer: String(MAX_CART_ITEM_QUANTITY), isPublished: "false" });
    const [categories, setCategories] = useState([]);
    const [images, setImages] = useState([]);
    const [imageRefreshError, setImageRefreshError] = useState("");
    const [imageRefreshing, setImageRefreshing] = useState(false);
    const [pendingImages, setPendingImages] = useState([]);
    const [cropQueue, setCropQueue] = useState([]);
    const [imageSelectionError, setImageSelectionError] = useState("");
    const [imageErrors, setImageErrors] = useState({});
    const [uploadError, setUploadError] = useState("");
    const [uploadAttempt, setUploadAttempt] = useState(null);
    const [uploadRetryBlocked, setUploadRetryBlocked] = useState(false);
    const [uploading, setUploading] = useState(false);
    const [validatingImages, setValidatingImages] = useState(false);
    const [primaryRetryImageId, setPrimaryRetryImageId] = useState(null);
    const [primaryRetryError, setPrimaryRetryError] = useState("");
    const [fieldErrors, setFieldErrors] = useState({});
    const [productError, setProductError] = useState("");
    const [productNotice, setProductNotice] = useState("");
    const [savingProduct, setSavingProduct] = useState(false);
    const [imageOperationId, setImageOperationId] = useState(null);
    const [imageOperationError, setImageOperationError] = useState("");
    const [notice, setNotice] = useState("");
    const [confirmDialog, setConfirmDialog] = useState(null);
    const [deletePending, setDeletePending] = useState(false);
    const productSaveLockRef = useRef(false);
    const imageOperationLockRef = useRef(false);
    const uploadLockRef = useRef(false);
    const imageFileInputRef = useRef(null);
    const nextPendingImageIdRef = useRef(0);
    const pendingImagesRef = useRef([]);
    const dirtyRef = useRef(false);

    useEffect(() => {
        pendingImagesRef.current = pendingImages;
    }, [pendingImages]);

    useEffect(() => () => {
        pendingImagesRef.current.forEach((image) => URL.revokeObjectURL(image.previewUrl));
    }, []);

    useEffect(() => {
        let active = true;

        const loadPageData = async () => {
            setLoading(true);
            setLoadError("");

            try {
                const [productResponse, imageResponse, categoryPages] = await Promise.all([
                    getAdminProduct(productId),
                    getAdminProductImages(productId),
                    (async () => {
                        const allCategories = [];
                        let totalPages = 1;
                        for (let page = 1; page <= totalPages; page += 1) {
                            const response = await getAdminCategories({ page, pageSize: 100 });
                            if (!response?.success || !Array.isArray(response.categories)) {
                                throw new Error(response?.message || "Categories could not be loaded.");
                            }
                            if (!Number.isInteger(response.total_pages) || response.total_pages < 1) {
                                throw new Error("Category list returned invalid pagination data.");
                            }
                            totalPages = response.total_pages;
                            allCategories.push(...response.categories);
                        }
                        return allCategories.filter((category) => category.is_active && !category.is_deleted);
                    })(),
                ]);

                if (!productResponse?.success || !productResponse.product) {
                    throw new Error(productResponse?.message || "Product could not be loaded.");
                }
                if (String(productResponse.product.id) !== String(productId)) {
                    throw new Error("The product response did not match the requested product.");
                }
                if (!imageResponse?.success || !Array.isArray(imageResponse.images)) {
                    throw new Error(imageResponse?.message || "Product images could not be loaded.");
                }

                if (active) {
                    setOriginalProduct(productResponse.product);
                    setForm(getFormFromProduct(productResponse.product));
                    setCategories(categoryPages);
                    setImages(imageResponse.images.map(mapServerImage));
                    setPendingImages([]);
                    setLoadedProductId(String(productId));
                    setImageRefreshError("");
                }
            } catch (error) {
                if (active) setLoadError(getApiError(error, "Unable to load product details. Please try again."));
            } finally {
                if (active) setLoading(false);
            }
        };

        loadPageData();
        return () => { active = false; };
    }, [productId, reloadKey]);

    const fetchImageRows = async () => {
        const response = await getAdminProductImages(productId);
        if (!response?.success || !Array.isArray(response.images)) {
            throw new Error(response?.message || "Product images could not be refreshed.");
        }
        return response.images.map(mapServerImage);
    };

    const refreshImages = async () => {
        setImageRefreshing(true);
        setImageRefreshError("");
        try {
            const refreshed = await fetchImageRows();
            setImages(refreshed);
            return refreshed;
        } catch (error) {
            setImageRefreshError(getApiError(error, "Image changes were saved, but the list could not be refreshed."));
            return null;
        } finally {
            setImageRefreshing(false);
        }
    };

    const productPatch = getProductPatch(form, originalProduct);
    const productDirty = Object.keys(productPatch).length > 0;
    const imageDraftDirty = images.some((image) => (
        image.altText !== image.savedAltText
        || image.sortOrder !== image.savedSortOrder
        || image.isPrimary !== image.savedIsPrimary
    ));
    const hasUnsavedChanges = productDirty
        || imageDraftDirty
        || pendingImages.length > 0
        || Boolean(uploadAttempt)
        || Boolean(primaryRetryImageId);

    useEffect(() => {
        dirtyRef.current = hasUnsavedChanges;
    }, [hasUnsavedChanges]);

    useEffect(() => {
        const handleNavigationClick = (event) => {
            if (!dirtyRef.current || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            if (!(event.target instanceof Element)) return;
            const anchor = event.target.closest("a[href]");
            if (!anchor || anchor.target || anchor.hasAttribute("download")) return;

            const destination = new URL(anchor.href, window.location.href);
            if (destination.origin !== window.location.origin) return;
            const next = `${destination.pathname}${destination.search}${destination.hash}`;
            const current = `${location.pathname}${location.search}${location.hash}`;
            if (next === current) return;

            event.preventDefault();
            event.stopImmediatePropagation?.();
            setConfirmDialog({
                kind: "navigate",
                to: next,
                title: "Leave with unsaved changes?",
                message: "Product details or image changes have not been saved. Leave this page and discard those changes?",
                confirmLabel: "Leave page",
            });
        };

        document.addEventListener("click", handleNavigationClick, true);
        return () => document.removeEventListener("click", handleNavigationClick, true);
    }, [location.pathname, location.search, location.hash]);

    useEffect(() => {
        if (!hasUnsavedChanges) return undefined;
        const warnBeforeUnload = (event) => {
            event.preventDefault();
            event.returnValue = "";
        };
        window.addEventListener("beforeunload", warnBeforeUnload);
        return () => window.removeEventListener("beforeunload", warnBeforeUnload);
    }, [hasUnsavedChanges]);

    const updateProductField = (event) => {
        const { name, value } = event.target;
        setForm((current) => ({ ...current, [name]: value }));
        setFieldErrors((current) => ({ ...current, [name]: "" }));
        setProductError("");
        setProductNotice("");
    };

    const validateImageDraft = (image) => {
        const sortOrder = Number(image.sortOrder);
        if (!/^\d+$/.test(String(image.sortOrder)) || !Number.isInteger(sortOrder) || sortOrder > MAX_IMAGE_SORT_ORDER) {
            return `Sort order must be between 0 and ${MAX_IMAGE_SORT_ORDER}.`;
        }
        if (image.altText.length > 255) return "Alt text cannot exceed 255 characters.";
        return "";
    };

    const validatePendingImages = (selected) => {
        const errors = {};
        selected.forEach((image) => {
            const message = validateImageDraft(image);
            if (message) errors[image.id] = message;
        });
        setImageErrors(errors);
        return Object.keys(errors).length === 0;
    };

    const handleSaveProduct = async (event) => {
        event.preventDefault();
        if (productSaveLockRef.current || !originalProduct) return;

        const errors = validateProductForm(form, categories, originalProduct);
        setFieldErrors(errors);
        setProductError("");
        setProductNotice("");
        if (Object.keys(errors).length) return;
        if (!Object.keys(productPatch).length) return;

        productSaveLockRef.current = true;
        setSavingProduct(true);
        try {
            const response = await updateAdminProduct(productId, productPatch);
            if (!response?.success || !response.product) {
                setFieldErrors(getFieldErrors(response?.errors));
                setProductError(response?.message || "Product changes could not be saved.");
                return;
            }
            setOriginalProduct(response.product);
            setForm(getFormFromProduct(response.product));
            setFieldErrors({});
            setProductNotice(response.message || "Product details saved successfully.");
        } catch (error) {
            setFieldErrors(getFieldErrors(error.response?.data?.errors));
            setProductError(getApiError(error, "Unable to save product details. Please try again."));
        } finally {
            productSaveLockRef.current = false;
            setSavingProduct(false);
        }
    };

    const updateImageDraft = (imageId, field, value) => {
        setImages((current) => current.map((image) => (
            image.id === imageId ? { ...image, [field]: value } : image
        )));
        setImageErrors((current) => ({ ...current, [imageId]: "" }));
        setImageOperationError("");
        setNotice("");
    };

    const saveImageMetadata = async (image) => {
        if (imageOperationLockRef.current) return;
        const validationError = validateImageDraft(image);
        if (validationError) {
            setImageErrors((current) => ({ ...current, [image.id]: validationError }));
            return;
        }

        const data = {};
        if (image.altText !== image.savedAltText) data.alt_text = image.altText.trim();
        if (image.sortOrder !== image.savedSortOrder) data.sort_order = Number(image.sortOrder);
        if (image.isPrimary !== image.savedIsPrimary) data.is_primary = image.isPrimary;
        if (!Object.keys(data).length) return;

        imageOperationLockRef.current = true;
        setImageOperationId(image.id);
        setImageOperationError("");
        setNotice("");
        try {
            const response = await updateAdminProductImage(productId, image.id, data);
            if (!response?.success || !response.image) {
                setImageOperationError(response?.message || "Image changes could not be saved.");
                return;
            }
            const saved = mapServerImage(response.image);
            setImages((current) => current.map((currentImage) => currentImage.id === image.id ? saved : currentImage));
            if (primaryRetryImageId === image.id && data.is_primary === true) {
                setPrimaryRetryImageId(null);
                setPrimaryRetryError("");
            }
            const refreshed = await refreshImages();
            if (!refreshed) setImageOperationError("Image changes were saved, but image status could not be refreshed. Retry the image refresh.");
            else setNotice("Image details saved successfully.");
        } catch (error) {
            setImageOperationError(getApiError(error, "Unable to save image details. Your edits are still available to retry."));
        } finally {
            imageOperationLockRef.current = false;
            setImageOperationId(null);
        }
    };

    const handleDeleteImage = async () => {
        if (!confirmDialog || confirmDialog.kind !== "delete" || imageOperationLockRef.current) return;
        imageOperationLockRef.current = true;
        setDeletePending(true);
        setImageOperationError("");
        setNotice("");

        try {
            const response = await deleteAdminProductImage(productId, confirmDialog.imageId);
            if (!response?.success) throw new Error(response?.message || "Image could not be deleted.");

            setImages((current) => {
                const remaining = current.filter((image) => image.id !== confirmDialog.imageId);
                if (response.image?.promoted_primary_image_id) {
                    return remaining.map((image) => ({
                        ...image,
                        isPrimary: image.id === response.image.promoted_primary_image_id
                            || (image.id !== response.image.promoted_primary_image_id && image.isPrimary),
                        savedIsPrimary: image.id === response.image.promoted_primary_image_id
                            || (image.id !== response.image.promoted_primary_image_id && image.savedIsPrimary),
                    }));
                }
                return remaining;
            });
            setConfirmDialog(null);
            setNotice(response.message || "Product image deleted successfully.");
            await refreshImages();
        } catch (error) {
            setImageOperationError(getApiError(error, "Unable to delete this image. You can try again."));
        } finally {
            imageOperationLockRef.current = false;
            setDeletePending(false);
        }
    };

    const refreshImageList = async () => {
        setImageOperationError("");
        setNotice("");
        const refreshed = await refreshImages();
        if (refreshed) setNotice("Product images refreshed.");
    };

    const updatePendingImage = (imageId, field, value) => {
        setPendingImages((current) => current.map((image) => (
            image.id === imageId ? { ...image, [field]: value } : image
        )));
        setImageErrors((current) => ({ ...current, [imageId]: "" }));
        setImageSelectionError("");
    };

    const choosePendingPrimary = (imageId) => {
        setPendingImages((current) => current.map((image) => ({
            ...image,
            isPrimary: image.id === imageId,
        })));
    };

    const removePendingImage = (imageId) => {
        const removed = pendingImages.find((image) => image.id === imageId);
        const remaining = pendingImages.filter((image) => image.id !== imageId);
        if (removed) URL.revokeObjectURL(removed.previewUrl);
        const nextPrimaryId = removed?.isPrimary ? remaining[0]?.id : null;
        setPendingImages(remaining.map((image) => ({
            ...image,
            isPrimary: image.id === nextPrimaryId || (image.isPrimary && !nextPrimaryId),
        })));
        setImageErrors((current) => {
            const next = { ...current };
            delete next[imageId];
            return next;
        });
    };

    const handleNewImageSelection = async (event) => {
        const files = Array.from(event.target.files || []);
        event.target.value = "";
        if (!files.length) return;

        const remainingSlots = MAX_PRODUCT_IMAGES - images.length - pendingImages.length;
        if (remainingSlots <= 0) {
            setImageSelectionError("A product cannot have more than " + MAX_PRODUCT_IMAGES + " images.");
            return;
        }

        setValidatingImages(true);
        setImageSelectionError("");
        const cropCandidates = [];
        const errors = [];
        const fingerprints = new Set(pendingImages.map((image) => image.sourceFingerprint || (
            image.file.name.toLowerCase() + "|" + image.file.size + "|" + image.file.lastModified
        )));

        for (const file of files) {
            const fingerprint = file.name.toLowerCase() + "|" + file.size + "|" + file.lastModified;
            if (fingerprints.has(fingerprint)) {
                errors.push(file.name + ": This file is already selected.");
                continue;
            }
            fingerprints.add(fingerprint);
            if (!validateImageType(file)) {
                errors.push(file.name + ": Choose a JPEG, PNG, or WEBP image.");
                continue;
            }
            if (pendingImages.length + cropCandidates.length >= remainingSlots) {
                errors.push("Only " + remainingSlots + " image slots remain for this product.");
                break;
            }

            try {
                const { width, height } = await readImageDimensions(file);
                if (width < MIN_IMAGE_DIMENSION || height < MIN_IMAGE_DIMENSION) {
                    errors.push(file.name + ": Dimensions must be at least 100 × 100 pixels; source images are not enlarged.");
                    continue;
                }
                cropCandidates.push({
                    id: "crop-" + Date.now() + "-" + nextPendingImageIdRef.current++,
                    file,
                });
            } catch {
                errors.push(file.name + ": This file is not a readable image.");
            }
        }

        if (cropCandidates.length) setCropQueue(cropCandidates);
        setImageSelectionError(errors.join(" "));
        setValidatingImages(false);
    };

    const handleCropApplied = async (croppedFile) => {
        if (croppedFile.size > MAX_IMAGE_SIZE) {
            throw new Error("The cropped image exceeds the 5 MiB upload limit. Choose a smaller crop area.");
        }
        const { width, height } = await readImageDimensions(croppedFile);
        if (width < MIN_IMAGE_DIMENSION || height < MIN_IMAGE_DIMENSION
            || width > MAX_IMAGE_DIMENSION || height > MAX_IMAGE_DIMENSION) {
            throw new Error("The cropped result must be between 100 × 100 and 4000 × 4000 pixels.");
        }
        const nextImage = {
            id: "pending-image-" + Date.now() + "-" + nextPendingImageIdRef.current++,
            file: croppedFile,
            sourceFingerprint: cropQueue[0].file.name.toLowerCase() + "|" + cropQueue[0].file.size + "|" + cropQueue[0].file.lastModified,
            previewUrl: URL.createObjectURL(croppedFile),
            altText: "",
            sortOrder: String(images.length + pendingImages.length),
            isPrimary: pendingImages.length === 0 && !images.some((image) => image.isPrimary),
        };
        setPendingImages((current) => [...current, nextImage]);
        setCropQueue((current) => current.slice(1));
    };

    const skipCurrentCrop = () => setCropQueue((current) => current.slice(1));

    const makeUploadAttempt = (selected) => {
        const baseHadPrimary = images.some((image) => image.isPrimary);
        const chosenPrimary = selected.find((image) => image.isPrimary);
        const deferredPrimaryLocalId = baseHadPrimary ? chosenPrimary?.id || null : null;
        const metadata = selected.map((image) => ({
            alt_text: image.altText.trim(),
            sort_order: Number(image.sortOrder),
            is_primary: baseHadPrimary ? false : image.isPrimary,
        }));

        return {
            baseImageIds: images.map((image) => image.id),
            images: selected.map((image) => ({ ...image })),
            metadata,
            deferredPrimaryLocalId,
        };
    };

    const performImageUpload = async (attempt) => {
        const response = await uploadAdminProductImages(productId, attempt.images);
        if (!response?.success || !Array.isArray(response.images) || response.images.length !== attempt.images.length) {
            throw new Error(response?.message || "Image upload could not be confirmed.");
        }
        if (!doesBatchMatch(attempt, response.images)) {
            throw new Error("The server returned image metadata that did not match the upload batch.");
        }
        await completeImageUpload(attempt, response.images);
    };

    const completeImageUpload = async (attempt, createdImages) => {
        const createdPairs = mapNewImages(attempt.images, createdImages);
        const createdIds = new Set(attempt.images.map((image) => image.id));
        attempt.images.forEach((image) => URL.revokeObjectURL(image.previewUrl));
        setPendingImages((current) => current.filter((image) => !createdIds.has(image.id)));
        setUploadAttempt(null);
        setUploadRetryBlocked(false);
        setUploadError("");

        const refreshed = await refreshImages();
        if (!refreshed) {
            const addedRows = createdImages.map(mapServerImage);
            setImages((current) => {
                const knownIds = new Set(current.map((image) => image.id));
                return [...current, ...addedRows.filter((image) => !knownIds.has(image.id))]
                    .sort((a, b) => Number(a.sortOrder) - Number(b.sortOrder) || a.id - b.id);
            });
        }

        const uploadNotice = `${createdImages.length} product image${createdImages.length === 1 ? "" : "s"} uploaded successfully.`;
        let selectedPrimary = false;
        if (attempt.deferredPrimaryLocalId) {
            const target = createdPairs.find((pair) => pair.localId === attempt.deferredPrimaryLocalId);
            if (target?.serverImage?.id) {
                try {
                    const response = await updateAdminProductImage(productId, target.serverImage.id, { is_primary: true });
                    if (!response?.success) throw new Error(response?.message || "Primary image could not be changed.");
                    setPrimaryRetryImageId(null);
                    setPrimaryRetryError("");
                    selectedPrimary = true;
                    const primaryRefresh = await refreshImages();
                    if (!primaryRefresh) setPrimaryRetryError("Primary image was updated, but the image list could not be refreshed.");
                } catch (error) {
                    setPrimaryRetryImageId(target.serverImage.id);
                    setPrimaryRetryError(getApiError(error, "Images uploaded, but the selected primary image could not be set."));
                }
            }
        }
        setNotice(selectedPrimary ? "Images uploaded and the selected image is now primary." : uploadNotice);
    };

    const handleUploadPendingImages = async () => {
        if (uploadLockRef.current || !pendingImages.length || uploadAttempt || validatingImages || cropQueue.length) return;
        if (images.length + pendingImages.length > MAX_PRODUCT_IMAGES) {
            setImageSelectionError(`A product cannot have more than ${MAX_PRODUCT_IMAGES} images.`);
            return;
        }
        if (!validatePendingImages(pendingImages)) return;

        const attempt = makeUploadAttempt(pendingImages);
        uploadLockRef.current = true;
        setUploading(true);
        setNotice("");
        setUploadError("");
        setUploadRetryBlocked(false);
        setUploadAttempt(attempt);
        try {
            await performImageUpload(attempt);
        } catch (error) {
            setUploadError(getApiError(error, "Unable to upload the selected images. Your files are still available to retry."));
        } finally {
            uploadLockRef.current = false;
            setUploading(false);
        }
    };

    const handleRetryImageUpload = async () => {
        if (!uploadAttempt || uploadLockRef.current || uploadRetryBlocked) return;
        uploadLockRef.current = true;
        setUploading(true);
        setNotice("");
        setUploadError("");

        try {
            const currentImages = await fetchImageRows();
            setImages(currentImages);
            const baseIds = new Set(uploadAttempt.baseImageIds);
            const addedImages = currentImages
                .filter((image) => !baseIds.has(image.id))
                .map((image) => ({
                    id: image.id,
                    alt_text: image.savedAltText,
                    sort_order: Number(image.savedSortOrder),
                    is_primary: image.savedIsPrimary,
                }));

            if (addedImages.length) {
                if (doesBatchMatch(uploadAttempt, addedImages)) {
                    await completeImageUpload(uploadAttempt, addedImages);
                    return;
                }
                setUploadRetryBlocked(true);
                setUploadError("Image records were found for this product, but they do not match the pending batch. The upload was not repeated to avoid duplicates. Review the refreshed image list.");
                return;
            }

            await performImageUpload(uploadAttempt);
        } catch (error) {
            setUploadError(getApiError(error, "Unable to verify or retry the image upload."));
        } finally {
            uploadLockRef.current = false;
            setUploading(false);
        }
    };

    const discardPendingUpload = async () => {
        if (!uploadAttempt || uploadLockRef.current) return;
        uploadLockRef.current = true;
        setUploading(true);
        setNotice("");
        setUploadError("");

        try {
            const currentImages = await fetchImageRows();
            setImages(currentImages);
            const baseIds = new Set(uploadAttempt.baseImageIds);
            const addedImages = currentImages
                .filter((image) => !baseIds.has(image.id))
                .map((image) => ({
                    id: image.id,
                    alt_text: image.savedAltText,
                    sort_order: Number(image.savedSortOrder),
                    is_primary: image.savedIsPrimary,
                }));

            if (addedImages.length) {
                if (doesBatchMatch(uploadAttempt, addedImages)) {
                    await completeImageUpload(uploadAttempt, addedImages);
                    return;
                }
                setUploadRetryBlocked(true);
                setUploadError("Image records exist for this product, so the pending files were not discarded or uploaded again. Review the refreshed image list.");
                return;
            }

            setPendingImages((current) => {
                const ids = new Set(uploadAttempt.images.map((image) => image.id));
                current.filter((image) => ids.has(image.id)).forEach((image) => URL.revokeObjectURL(image.previewUrl));
                return current.filter((image) => !ids.has(image.id));
            });
            setUploadAttempt(null);
            setUploadRetryBlocked(false);
            setUploadError("");
            setNotice("Pending image selection cleared. You can choose different files.");
        } catch (error) {
            setUploadError(getApiError(error, "Could not confirm whether images were uploaded; pending files were retained."));
        } finally {
            uploadLockRef.current = false;
            setUploading(false);
        }
    };

    const retryPrimaryImage = async () => {
        if (!primaryRetryImageId || imageOperationLockRef.current) return;
        imageOperationLockRef.current = true;
        setImageOperationId(primaryRetryImageId);
        setNotice("");
        setPrimaryRetryError("");
        try {
            const response = await updateAdminProductImage(productId, primaryRetryImageId, { is_primary: true });
            if (!response?.success) throw new Error(response?.message || "Primary image could not be changed.");
            setPrimaryRetryImageId(null);
            const refreshed = await refreshImages();
            if (!refreshed) setPrimaryRetryError("Primary image was updated, but the image list could not be refreshed.");
            else setNotice("Primary image updated successfully.");
        } catch (error) {
            setPrimaryRetryError(getApiError(error, "Unable to update the primary image. You can retry."));
        } finally {
            imageOperationLockRef.current = false;
            setImageOperationId(null);
        }
    };

    const cancelConfirmation = () => {
        if (deletePending || uploading) return;
        setConfirmDialog(null);
    };

    const confirmAction = async () => {
        if (!confirmDialog) return;
        if (confirmDialog.kind === "delete") {
            await handleDeleteImage();
        } else if (confirmDialog.kind === "navigate") {
            const destination = confirmDialog.to;
            setConfirmDialog(null);
            navigate(destination);
        } else if (confirmDialog.kind === "discard-upload") {
            setConfirmDialog(null);
            await discardPendingUpload();
        }
    };

    const createDeleteConfirmation = (image) => {
        setConfirmDialog({
            kind: "delete",
            imageId: image.id,
            title: "Delete product image?",
            message: `Delete this image from product #${productId}? The stored image file will also be removed. Unsaved image details for this image will be discarded.`,
            confirmLabel: "Delete image",
        });
    };

    const activeProduct = String(loadedProductId) === String(productId) ? originalProduct : null;
    const currentProductCategory = activeProduct?.category;
    const categoryIsInactive = currentProductCategory && !currentProductCategory.is_active
        && !categories.some((category) => String(category.id) === String(currentProductCategory.id));
    const totalImageCount = images.length + pendingImages.length;
    const showLoadState = loading || !activeProduct;
    const pendingImagesValidForButton = pendingImages.every((image) => !validateImageDraft(image));

    if (showLoadState) {
        return (
            <section className="admin-product-edit-page" aria-live="polite">
                {loadError ? (
                    <div className="admin-product-edit-state is-error" role="alert">
                        <h2>Product could not be loaded</h2>
                        <p>{loadError}</p>
                        <div className="admin-product-edit-state-actions">
                            <button type="button" onClick={() => setReloadKey((current) => current + 1)} disabled={loading}>
                                <RotateCcw size={15} aria-hidden="true" /> Try again
                            </button>
                            <Link to="/admin/products">Back to Products</Link>
                        </div>
                    </div>
                ) : (
                    <div className="admin-product-edit-state" role="status">
                        <LoaderCircle size={22} className="is-spinning" aria-hidden="true" />
                        <p>Loading product details and images…</p>
                    </div>
                )}
            </section>
        );
    }

    return (
        <section className="admin-product-edit-page" aria-labelledby="admin-product-edit-title">
            <div className="admin-product-edit-heading">
                <div>
                    <Link className="admin-product-edit-back" to="/admin/products">
                        <ArrowLeft size={15} aria-hidden="true" /> Back to Products
                    </Link>
                    <p className="admin-product-edit-eyebrow">CATALOG / PRODUCT #{activeProduct.id}</p>
                    <h2 id="admin-product-edit-title">Edit Product</h2>
                    <p>Update product details and manage its images.</p>
                </div>
                <span className={`admin-product-edit-publication ${activeProduct.is_published ? "is-published" : "is-unpublished"}`}>
                    {activeProduct.is_published ? "Published" : "Unpublished"}
                </span>
            </div>

            <FeedbackMessage as="div" type="success" message={productNotice} className="admin-product-edit-notice" onDismiss={() => setProductNotice("")} />
            <FeedbackMessage as="div" type="success" message={notice} className="admin-product-edit-notice" onDismiss={() => setNotice("")} />
            {productError && <div className="admin-product-edit-error" role="alert">{productError}</div>}
            {imageOperationError && <div className="admin-product-edit-error" role="alert">{imageOperationError}</div>}
            {imageRefreshError && (
                <div className="admin-product-edit-error" role="alert">
                    <span>{imageRefreshError}</span>
                    <button type="button" onClick={refreshImageList} disabled={imageRefreshing}>Retry image refresh</button>
                </div>
            )}

            <form className="admin-product-edit-form" onSubmit={handleSaveProduct} noValidate>
                <section className="admin-product-edit-card" aria-labelledby="admin-product-edit-details-heading">
                    <div className="admin-product-edit-card-heading">
                        <div>
                            <h3 id="admin-product-edit-details-heading">Product details</h3>
                            <p>Only changed fields are sent to the product update API.</p>
                        </div>
                        {productDirty && <span className="admin-product-edit-unsaved">Unsaved changes</span>}
                    </div>

                    <div className="admin-product-edit-form-grid">
                        <div className="admin-product-edit-field is-wide">
                            <label htmlFor="admin-product-edit-name">Product name <span aria-hidden="true">*</span></label>
                            <input
                                id="admin-product-edit-name"
                                name="name"
                                value={form.name}
                                maxLength={200}
                                onChange={updateProductField}
                                disabled={savingProduct}
                                aria-invalid={Boolean(fieldErrors.name)}
                                aria-describedby={fieldErrors.name ? "admin-product-edit-name-error" : undefined}
                            />
                            {fieldErrors.name && <span className="admin-product-edit-field-error" id="admin-product-edit-name-error">{fieldErrors.name}</span>}
                        </div>

                        <div className="admin-product-edit-field is-wide">
                            <label htmlFor="admin-product-edit-description">Description <span aria-hidden="true">*</span></label>
                            <textarea
                                id="admin-product-edit-description"
                                name="description"
                                value={form.description}
                                rows={5}
                                onChange={updateProductField}
                                disabled={savingProduct}
                                aria-invalid={Boolean(fieldErrors.description)}
                                aria-describedby={fieldErrors.description ? "admin-product-edit-description-error" : undefined}
                            />
                            {fieldErrors.description && <span className="admin-product-edit-field-error" id="admin-product-edit-description-error">{fieldErrors.description}</span>}
                        </div>

                        <div className="admin-product-edit-field">
                            <label htmlFor="admin-product-edit-price">Price (INR) <span aria-hidden="true">*</span></label>
                            <div className="admin-product-edit-price">
                                <span aria-hidden="true">₹</span>
                                <input
                                    id="admin-product-edit-price"
                                    name="price"
                                    inputMode="decimal"
                                    value={form.price}
                                    onChange={updateProductField}
                                    disabled={savingProduct}
                                    aria-invalid={Boolean(fieldErrors.price)}
                                    aria-describedby={fieldErrors.price ? "admin-product-edit-price-error" : undefined}
                                />
                            </div>
                            {fieldErrors.price && <span className="admin-product-edit-field-error" id="admin-product-edit-price-error">{fieldErrors.price}</span>}
                        </div>

                        <div className="admin-product-edit-field">
                            <label htmlFor="admin-product-edit-category">Category <span aria-hidden="true">*</span></label>
                            <select
                                id="admin-product-edit-category"
                                name="category"
                                value={form.category}
                                onChange={updateProductField}
                                disabled={savingProduct}
                                aria-invalid={Boolean(fieldErrors.category)}
                                aria-describedby={fieldErrors.category ? "admin-product-edit-category-error" : undefined}
                            >
                                {categoryIsInactive && (
                                    <option value={currentProductCategory.id}>
                                        {currentProductCategory.name} (Inactive — current)
                                    </option>
                                )}
                                {categories.map((category) => (
                                    <option key={category.id} value={category.id}>{category.name}</option>
                                ))}
                            </select>
                            {fieldErrors.category && <span className="admin-product-edit-field-error" id="admin-product-edit-category-error">{fieldErrors.category}</span>}
                        </div>

                        <div className="admin-product-edit-field">
                            <label htmlFor="admin-product-edit-stock">Stock quantity</label>
                            <input
                                id="admin-product-edit-stock"
                                name="stockQuantity"
                                type="number"
                                min="0"
                                step="1"
                                value={form.stockQuantity}
                                onChange={updateProductField}
                                disabled={savingProduct}
                                aria-invalid={Boolean(fieldErrors.stockQuantity)}
                                aria-describedby={fieldErrors.stockQuantity ? "admin-product-edit-stock-error" : undefined}
                            />
                            {fieldErrors.stockQuantity && <span className="admin-product-edit-field-error" id="admin-product-edit-stock-error">{fieldErrors.stockQuantity}</span>}
                        </div>

                        <div className="admin-product-edit-field">
                            <label htmlFor="admin-product-edit-max-quantity">Maximum Quantity Per Customer</label>
                            <input
                                id="admin-product-edit-max-quantity"
                                name="maxQuantityPerCustomer"
                                type="number"
                                min="1"
                                max={MAX_CART_ITEM_QUANTITY}
                                step="1"
                                value={form.maxQuantityPerCustomer}
                                onChange={updateProductField}
                                disabled={savingProduct}
                                aria-invalid={Boolean(fieldErrors.maxQuantityPerCustomer)}
                                aria-describedby={fieldErrors.maxQuantityPerCustomer ? "admin-product-edit-max-quantity-error" : undefined}
                            />
                            {fieldErrors.maxQuantityPerCustomer && <span className="admin-product-edit-field-error" id="admin-product-edit-max-quantity-error">{fieldErrors.maxQuantityPerCustomer}</span>}
                        </div>

                        <div className="admin-product-edit-field">
                            <label htmlFor="admin-product-edit-publication">Publication status</label>
                            <select
                                id="admin-product-edit-publication"
                                name="isPublished"
                                value={form.isPublished}
                                onChange={updateProductField}
                                disabled={savingProduct}
                            >
                                <option value="false">Unpublished</option>
                                <option value="true">Published</option>
                            </select>
                        </div>
                    </div>

                    <div className="admin-product-edit-form-actions">
                        <button type="submit" disabled={!productDirty || savingProduct}>
                            {savingProduct ? <LoaderCircle size={15} className="is-spinning" aria-hidden="true" /> : <Save size={15} aria-hidden="true" />}
                            {savingProduct ? "Saving product…" : "Save product changes"}
                        </button>
                    </div>
                </section>
            </form>

            <section className="admin-product-edit-card" aria-labelledby="admin-product-edit-images-heading">
                <div className="admin-product-edit-card-heading admin-product-edit-images-heading">
                    <div>
                        <h3 id="admin-product-edit-images-heading">Product images <span>{totalImageCount}/{MAX_PRODUCT_IMAGES}</span></h3>
                        <p>Update image details independently from product details. Removing an image also removes its stored file.</p>
                    </div>
                    <button type="button" className="admin-product-edit-secondary-button" onClick={refreshImageList} disabled={imageRefreshing || imageOperationId !== null}>
                        <RotateCcw size={14} aria-hidden="true" /> Refresh images
                    </button>
                </div>

                {imageOperationError && <div className="admin-product-edit-error" role="alert">{imageOperationError}</div>}
                {imageRefreshError && (
                    <div className="admin-product-edit-error" role="alert">
                        <span>{imageRefreshError}</span>
                        <button type="button" onClick={refreshImageList} disabled={imageRefreshing}>Retry image refresh</button>
                    </div>
                )}
                {images.length === 0 ? (
                    <div className="admin-product-edit-empty-images">No product images are currently attached.</div>
                ) : (
                    <div className="admin-product-edit-image-list">
                        {images.map((image) => {
                            const changed = image.altText !== image.savedAltText
                                || image.sortOrder !== image.savedSortOrder
                                || image.isPrimary !== image.savedIsPrimary;
                            const validatingError = imageErrors[image.id] || "";

                            return (
                                <article className="admin-product-edit-image-card" key={image.id}>
                                    <ProductImagePreview imageUrl={image.imageUrl} altText={image.altText} fallbackLabel={`Product image ${image.id}`} />
                                    <div className="admin-product-edit-image-fields">
                                        <strong className="admin-product-edit-image-name">Image #{image.id}</strong>
                                        <div className="admin-product-edit-image-inputs">
                                            <label>
                                                Alt text
                                                <input
                                                    type="text"
                                                    maxLength={255}
                                                    value={image.altText}
                                                    onChange={(event) => updateImageDraft(image.id, "altText", event.target.value)}
                                                    disabled={imageOperationId !== null || imageRefreshing}
                                                    aria-label={`Alt text for image ${image.id}`}
                                                />
                                            </label>
                                            <label>
                                                Sort order
                                                <input
                                                    type="number"
                                                    min="0"
                                                    max={MAX_IMAGE_SORT_ORDER}
                                                    step="1"
                                                    value={image.sortOrder}
                                                    onChange={(event) => updateImageDraft(image.id, "sortOrder", event.target.value)}
                                                    disabled={imageOperationId !== null || imageRefreshing}
                                                    aria-label={`Sort order for image ${image.id}`}
                                                />
                                            </label>
                                        </div>
                                        {validatingError && <span className="admin-product-edit-field-error" role="alert">{validatingError}</span>}
                                    </div>
                                    <div className="admin-product-edit-image-status">
                                        <span className={image.isPrimary ? "is-primary" : ""}>
                                            <Star size={13} aria-hidden="true" /> {image.isPrimary ? "Primary" : "Secondary"}
                                        </span>
                                        <label>
                                            <input
                                                type="checkbox"
                                                checked={image.isPrimary}
                                                onChange={(event) => updateImageDraft(image.id, "isPrimary", event.target.checked)}
                                                disabled={imageOperationId !== null || imageRefreshing}
                                                aria-label={`Set image ${image.id} as primary`}
                                            />
                                            Set primary
                                        </label>
                                    </div>
                                    <div className="admin-product-edit-image-actions">
                                        <button
                                            type="button"
                                            onClick={() => saveImageMetadata(image)}
                                            disabled={!changed || imageOperationId !== null || imageRefreshing || Boolean(validatingError)}
                                        >
                                            {imageOperationId === image.id ? <LoaderCircle size={14} className="is-spinning" aria-hidden="true" /> : <Save size={14} aria-hidden="true" />}
                                            Save
                                        </button>
                                        <button
                                            type="button"
                                            className="is-delete"
                                            onClick={() => createDeleteConfirmation(image)}
                                            disabled={imageOperationId !== null || imageRefreshing}
                                            aria-label={`Delete image ${image.id}`}
                                        >
                                            <Trash2 size={14} aria-hidden="true" /> Delete
                                        </button>
                                    </div>
                                    {changed && <span className="admin-product-edit-image-unsaved">Unsaved</span>}
                                </article>
                            );
                        })}
                    </div>
                )}

                {primaryRetryImageId && (
                    <div className="admin-product-edit-error" role="alert">
                        <span>{primaryRetryError || "Images were uploaded, but the requested primary image update still needs to be applied."}</span>
                        <button type="button" onClick={retryPrimaryImage} disabled={imageOperationId !== null}>
                            {imageOperationId === primaryRetryImageId ? "Updating…" : "Retry primary update"}
                        </button>
                    </div>
                )}

                <div className="admin-product-edit-upload-section">
                    <div className="admin-product-edit-upload-heading">
                        <div>
                            <h4>Add images</h4>
                            <p>JPEG, PNG, WEBP · 5 MiB max · 100–4000 px · maximum {MAX_PRODUCT_IMAGES} total images</p>
                        </div>
                        <label className={`admin-product-edit-select-images${uploadAttempt ? " is-disabled" : ""}`}>
                            <ImagePlus size={15} aria-hidden="true" /> Select files
                            <input
                                ref={imageFileInputRef}
                                type="file"
                                accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
                                multiple
                                onChange={handleNewImageSelection}
                                disabled={Boolean(uploadAttempt) || uploading || validatingImages || cropQueue.length > 0 || totalImageCount >= MAX_PRODUCT_IMAGES}
                                aria-label="Select new product images"
                            />
                        </label>
                    </div>

                    {validatingImages && <p className="admin-product-edit-image-progress" role="status">Checking image files…</p>}
                    {imageSelectionError && <p className="admin-product-edit-field-error" role="alert">{imageSelectionError}</p>}
                    {pendingImages.length > 0 && (
                        <div className="admin-product-edit-pending-list">
                            {pendingImages.map((image, index) => (
                                <article className="admin-product-edit-pending-image" key={image.id}>
                                    <img src={image.previewUrl} alt={image.altText || `Preview of ${image.file.name}`} />
                                    <div className="admin-product-edit-pending-fields">
                                        <strong title={image.file.name}>{image.file.name}</strong>
                                        <div className="admin-product-edit-image-inputs">
                                            <label>
                                                Alt text
                                                <input
                                                    value={image.altText}
                                                    maxLength={255}
                                                    onChange={(event) => updatePendingImage(image.id, "altText", event.target.value)}
                                                    disabled={Boolean(uploadAttempt) || uploading}
                                                    aria-label={`Alt text for new image ${index + 1}`}
                                                />
                                            </label>
                                            <label>
                                                Sort order
                                                <input
                                                    type="number"
                                                    min="0"
                                                    max={MAX_IMAGE_SORT_ORDER}
                                                    step="1"
                                                    value={image.sortOrder}
                                                    onChange={(event) => updatePendingImage(image.id, "sortOrder", event.target.value)}
                                                    disabled={Boolean(uploadAttempt) || uploading}
                                                    aria-label={`Sort order for new image ${index + 1}`}
                                                />
                                            </label>
                                        </div>
                                    </div>
                                    <label className="admin-product-edit-pending-primary">
                                        <input
                                            type="radio"
                                            name="admin-product-edit-new-primary"
                                            checked={image.isPrimary}
                                            onChange={() => choosePendingPrimary(image.id)}
                                            disabled={Boolean(uploadAttempt) || uploading}
                                            aria-label={`Choose new image ${index + 1} as primary`}
                                        />
                                        Primary
                                    </label>
                                    <button type="button" onClick={() => removePendingImage(image.id)} disabled={Boolean(uploadAttempt) || uploading} aria-label={`Remove pending image ${image.file.name}`}>
                                        <Trash2 size={14} aria-hidden="true" />
                                    </button>
                                </article>
                            ))}
                        </div>
                    )}

                    {uploadError && (
                        <div className="admin-product-edit-error" role="alert">
                            <span>{uploadError}</span>
                            <div className="admin-product-edit-error-actions">
                                <button type="button" onClick={handleRetryImageUpload} disabled={uploading || uploadRetryBlocked}>
                                    {uploading ? <LoaderCircle size={14} className="is-spinning" aria-hidden="true" /> : <RotateCcw size={14} aria-hidden="true" />}
                                    Retry upload
                                </button>
                                <button type="button" onClick={() => setConfirmDialog({
                                    kind: "discard-upload",
                                    title: "Discard pending images?",
                                    message: "The product image list will be checked first. If this batch was already saved, the pending files will be retained and no duplicate upload will be sent.",
                                    confirmLabel: "Check and discard",
                                })} disabled={uploading}>
                                    Discard pending selection
                                </button>
                            </div>
                        </div>
                    )}

                    {!uploadAttempt && pendingImages.length > 0 && (
                        <button
                            type="button"
                            className="admin-product-edit-upload-button"
                            onClick={handleUploadPendingImages}
                            disabled={uploading || validatingImages || cropQueue.length > 0 || totalImageCount > MAX_PRODUCT_IMAGES || !pendingImagesValidForButton}
                        >
                            {uploading ? <LoaderCircle size={15} className="is-spinning" aria-hidden="true" /> : <Upload size={15} aria-hidden="true" />}
                            {uploading ? "Uploading images…" : `Upload ${pendingImages.length} image${pendingImages.length === 1 ? "" : "s"}`}
                        </button>
                    )}
                    {uploadAttempt && !uploadError && <p className="admin-product-edit-image-progress" role="status">Uploading images…</p>}
                </div>
            </section>

            <ProductEditConfirmDialog
                open={Boolean(confirmDialog)}
                title={confirmDialog?.title || "Confirm action"}
                message={confirmDialog?.message || "Continue with this action?"}
                confirmLabel={confirmDialog?.confirmLabel || "Confirm"}
                pending={deletePending || uploading}
                onCancel={cancelConfirmation}
                onConfirm={confirmAction}
            />
            {cropQueue.length > 0 && (
                <ProductImageCropDialog
                    key={cropQueue[0].id}
                    file={cropQueue[0].file}
                    onApply={handleCropApplied}
                    onCancel={skipCurrentCrop}
                />
            )}
        </section>
    );
}
