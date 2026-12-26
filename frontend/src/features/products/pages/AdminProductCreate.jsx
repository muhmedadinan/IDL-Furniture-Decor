import { useEffect, useRef, useState } from "react";
import {
    ArrowLeft,
    ImagePlus,
    LoaderCircle,
    Plus,
    Trash2,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import ProductImageCropDialog from "../../../components/admin/ProductImageCropDialog";
import { getAdminCategories } from "../../../services/adminCategoryService";
import { createAdminProduct } from "../../../services/adminProductService";
import { notifyError } from "../../../utils/notifications.js";
import { isValidProductQuantityLimit, MAX_CART_ITEM_QUANTITY } from "../../../utils/productQuantityLimit.js";
import { notifyProductCreationOutcome } from "./adminProductNotifications.js";
import "./AdminProductCreate.css";

const MAX_PRODUCT_IMAGES = 8;
const MAX_IMAGE_SIZE = 5 * 1024 * 1024;
const MIN_IMAGE_DIMENSION = 100;
const MAX_IMAGE_DIMENSION = 4000;
const MAX_IMAGE_ALT_TEXT = 255;
const MAX_IMAGE_SORT_ORDER = 32767;
const MAX_PRODUCT_PRICE = 9999999999.99;
const MAX_STOCK_QUANTITY = 2147483647;

const blankProduct = {
    name: "",
    description: "",
    price: "",
    category: "",
    stockQuantity: "0",
    maxQuantityPerCustomer: String(MAX_CART_ITEM_QUANTITY),
    isPublished: "false",
};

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
        ["name", "description", "price", "category", "stock_quantity", "maximum_quantity_per_customer", "is_published", "images"]
            .filter((field) => errors[field])
            .map((field) => [
                field === "stock_quantity" ? "stockQuantity"
                    : field === "maximum_quantity_per_customer" ? "maxQuantityPerCustomer"
                        : field === "is_published" ? "isPublished" : field,
                firstMessage(errors[field]),
            ]),
    );
}

async function readImageDimensions(file) {
    if (typeof createImageBitmap === "function") {
        const bitmap = await createImageBitmap(file);
        const dimensions = { width: bitmap.width, height: bitmap.height };
        bitmap.close();
        return dimensions;
    }

    const objectUrl = URL.createObjectURL(file);
    try {
        return await new Promise((resolve, reject) => {
            const image = new Image();
            image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight });
            image.onerror = () => reject(new Error("This file is not a readable image."));
            image.src = objectUrl;
        });
    } finally {
        URL.revokeObjectURL(objectUrl);
    }
}

function validateImageType(file) {
    const extensions = {
        "image/jpeg": [".jpg", ".jpeg"],
        "image/png": [".png"],
        "image/webp": [".webp"],
    };
    const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
    return Boolean(extensions[file.type]?.includes(extension));
}

export default function AdminProductCreate() {
    const navigate = useNavigate();
    const [product, setProduct] = useState(blankProduct);
    const [categories, setCategories] = useState([]);
    const [categoryLoading, setCategoryLoading] = useState(true);
    const [categoryError, setCategoryError] = useState("");
    const [categoryReloadKey, setCategoryReloadKey] = useState(0);
    const [fieldErrors, setFieldErrors] = useState({});
    const [formError, setFormError] = useState("");
    const [imageSelectionError, setImageSelectionError] = useState("");
    const [selectedImages, setSelectedImages] = useState([]);
    const [cropQueue, setCropQueue] = useState([]);
    const [validatingImages, setValidatingImages] = useState(false);
    const [submitting, setSubmitting] = useState(false);
    const [creationUncertain, setCreationUncertain] = useState(false);
    const submitLockRef = useRef(false);
    const nameInputRef = useRef(null);
    const fileInputRef = useRef(null);
    const nextImageIdRef = useRef(0);
    const imagesRef = useRef([]);

    useEffect(() => {
        imagesRef.current = selectedImages;
    }, [selectedImages]);

    useEffect(() => () => {
        imagesRef.current.forEach((image) => URL.revokeObjectURL(image.previewUrl));
    }, []);

    useEffect(() => {
        let active = true;

        const loadCategories = async () => {
            setCategoryLoading(true);
            setCategoryError("");

            try {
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

                if (active) {
                    setCategories(allCategories.filter((category) => category.is_active && !category.is_deleted));
                }
            } catch (error) {
                if (active) setCategoryError(getApiError(error, "Unable to load categories. Please try again."));
            } finally {
                if (active) setCategoryLoading(false);
            }
        };

        loadCategories();
        return () => { active = false; };
    }, [categoryReloadKey]);

    const updateProductField = (event) => {
        const { name, value } = event.target;
        setProduct((current) => ({ ...current, [name]: value }));
        setFieldErrors((current) => ({ ...current, [name]: "" }));
        setFormError("");
    };

    const updateImage = (imageId, field, value) => {
        setSelectedImages((current) => current.map((image) => (
            image.id === imageId ? { ...image, [field]: value } : image
        )));
        setFieldErrors((current) => ({ ...current, images: "" }));
    };

    const choosePrimaryImage = (imageId) => {
        setSelectedImages((current) => current.map((image) => ({
            ...image,
            isPrimary: image.id === imageId,
        })));
        setFieldErrors((current) => ({ ...current, images: "" }));
    };

    const removeImage = (imageId) => {
        const removed = selectedImages.find((image) => image.id === imageId);
        const remaining = selectedImages.filter((image) => image.id !== imageId);
        if (removed) URL.revokeObjectURL(removed.previewUrl);
        const promotedImageId = removed?.isPrimary ? remaining[0]?.id : null;
        setSelectedImages(remaining.map((image) => ({
            ...image,
            isPrimary: image.id === promotedImageId || (image.isPrimary && !promotedImageId),
        })));
        setImageSelectionError("");
        setFieldErrors((current) => ({
            ...current,
            images: remaining.length === 0 ? current.images : "",
        }));
    };

    const handleImageSelection = async (event) => {
        const files = Array.from(event.target.files || []);
        event.target.value = "";
        if (!files.length) return;

        setImageSelectionError("");
        setValidatingImages(true);
        const cropCandidates = [];
        const errors = [];
        const knownFiles = new Set(selectedImages.map((image) => image.sourceFingerprint || (
            image.file.name.toLowerCase() + "|" + image.file.size + "|" + image.file.lastModified
        )));

        for (const file of files) {
            const fingerprint = file.name.toLowerCase() + "|" + file.size + "|" + file.lastModified;
            if (knownFiles.has(fingerprint)) {
                errors.push(file.name + ": This file is already selected.");
                continue;
            }
            knownFiles.add(fingerprint);
            if (!validateImageType(file)) {
                errors.push(file.name + ": Choose a JPEG, PNG, or WEBP image.");
                continue;
            }
            if (selectedImages.length + cropCandidates.length >= MAX_PRODUCT_IMAGES) {
                errors.push("You can select no more than " + MAX_PRODUCT_IMAGES + " images.");
                break;
            }

            try {
                const { width, height } = await readImageDimensions(file);
                if (width < MIN_IMAGE_DIMENSION || height < MIN_IMAGE_DIMENSION) {
                    errors.push(file.name + ": Dimensions must be at least 100 × 100 pixels; source images are not enlarged.");
                    continue;
                }
                cropCandidates.push({
                    id: "crop-" + Date.now() + "-" + nextImageIdRef.current++,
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
            id: "product-image-" + Date.now() + "-" + nextImageIdRef.current++,
            file: croppedFile,
            sourceFingerprint: cropQueue[0].file.name.toLowerCase() + "|" + cropQueue[0].file.size + "|" + cropQueue[0].file.lastModified,
            previewUrl: URL.createObjectURL(croppedFile),
            altText: "",
            sortOrder: String(selectedImages.reduce(
                (highest, image) => Math.max(highest, Number(image.sortOrder) || 0),
                -1,
            ) + 1),
            isPrimary: selectedImages.length === 0,
        };
        setSelectedImages((current) => [...current, nextImage]);
        setCropQueue((current) => current.slice(1));
        setFieldErrors((current) => ({ ...current, images: "" }));
    };

    const skipCurrentCrop = () => setCropQueue((current) => current.slice(1));

    const validateProduct = () => {
        const errors = {};
        const name = product.name.trim();
        const description = product.description.trim();
        const priceText = product.price.trim();
        const stockText = product.stockQuantity.trim();
        const maxQuantityText = product.maxQuantityPerCustomer.trim();

        if (!name) errors.name = "Product name is required.";
        else if (name.length > 200) errors.name = "Product name cannot exceed 200 characters.";
        else if (!/\p{L}/u.test(name)) errors.name = "Product name must contain at least one letter.";

        if (!description) errors.description = "Description is required.";
        if (!/^(?:\d{1,10})(?:\.\d{1,2})?$/.test(priceText) || Number(priceText) <= 0) {
            errors.price = "Enter a positive price with no more than two decimal places.";
        } else if (Number(priceText) > MAX_PRODUCT_PRICE) {
            errors.price = "Price exceeds the maximum supported value.";
        }

        if (!product.category) errors.category = "Choose a category.";
        if (selectedImages.length === 0) errors.images = "Upload at least one product image.";
        if (!/^\d+$/.test(stockText) || !Number.isSafeInteger(Number(stockText)) || Number(stockText) > MAX_STOCK_QUANTITY) {
            errors.stockQuantity = "Enter a whole stock quantity of zero or more.";
        }

        if (!isValidProductQuantityLimit(maxQuantityText)) {
            errors.maxQuantityPerCustomer = `Enter a whole number from 1 to ${MAX_CART_ITEM_QUANTITY}.`;
        }

        selectedImages.forEach((image, index) => {
            const sortOrder = Number(image.sortOrder);
            if (!/^\d+$/.test(String(image.sortOrder)) || !Number.isInteger(sortOrder) || sortOrder > MAX_IMAGE_SORT_ORDER) {
                errors[`image-${image.id}`] = `Image ${index + 1}: Sort order must be between 0 and ${MAX_IMAGE_SORT_ORDER}.`;
            } else if (image.altText.length > MAX_IMAGE_ALT_TEXT) {
                errors[`image-${image.id}`] = `Image ${index + 1}: Alt text cannot exceed ${MAX_IMAGE_ALT_TEXT} characters.`;
            }
        });

        return errors;
    };

    const goToProducts = (productId) => {
        navigate("/admin/products", {
            replace: true,
            state: { successMessage: `Product${productId ? ` #${productId}` : ""} created successfully.` },
        });
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (submitLockRef.current || creationUncertain || validatingImages || cropQueue.length) return;

        const errors = validateProduct();
        setFieldErrors(errors);
        setFormError("");
        if (Object.keys(errors).length) {
            if (errors.images) fileInputRef.current?.focus();
            else nameInputRef.current?.focus();
            return;
        }
        if (categoryLoading || categoryError) {
            setFormError("Load categories successfully before creating the product.");
            return;
        }

        submitLockRef.current = true;
        setSubmitting(true);

        try {
            const response = await createAdminProduct({
                name: product.name.trim(),
                description: product.description.trim(),
                price: product.price.trim(),
                category: Number(product.category),
                stock_quantity: Number(product.stockQuantity),
                maximum_quantity_per_customer: Number(product.maxQuantityPerCustomer),
                is_published: product.isPublished === "true",
            }, selectedImages);

            const productId = response?.product?.id;
            if (!response?.success || productId === undefined || productId === null) {
                const message = response?.success
                    ? "The server accepted the product but did not return its ID. Check the product list before retrying."
                    : response?.message || "Product could not be created.";
                if (response?.success) {
                    setCreationUncertain(true);
                    setFormError(`${message} To avoid creating a duplicate, this form cannot submit again.`);
                    notifyProductCreationOutcome({ success: false, message, notify: notifyError });
                    return;
                }
                setFieldErrors(getFieldErrors(response?.errors));
                setFormError(message);
                notifyProductCreationOutcome({ success: false, message, notify: notifyError });
                return;
            }

            goToProducts(productId);
        } catch (error) {
            if (!error.response) {
                setCreationUncertain(true);
                const message = "The server response was lost, so the product creation result is unknown. Check the product list before retrying.";
                setFormError(`${message} To avoid a duplicate product, this form cannot submit again.`);
                notifyProductCreationOutcome({ success: false, message, notify: notifyError });
            } else {
                setFieldErrors(getFieldErrors(error.response.data?.errors));
                const message = getApiError(error, "Unable to create the product. Please try again.");
                setFormError(message);
                notifyProductCreationOutcome({ success: false, message, notify: notifyError });
            }
        } finally {
            submitLockRef.current = false;
            setSubmitting(false);
        }
    };

    const fieldsDisabled = submitting || creationUncertain;
    const imageFieldsDisabled = submitting || creationUncertain || cropQueue.length > 0;

    return (
        <section className="admin-product-create-page" aria-labelledby="admin-product-create-title">
            <div className="admin-product-create-heading">
                <div>
                    <Link className="admin-product-create-back" to="/admin/products">
                        <ArrowLeft size={15} aria-hidden="true" /> Back to Products
                    </Link>
                    <p className="admin-product-create-eyebrow">CATALOG</p>
                    <h2 id="admin-product-create-title">Add Product</h2>
                    <p>Enter product details and upload at least one product image.</p>
                </div>
            </div>

            {formError && <div className="admin-product-create-error" role="alert">{formError}</div>}

            {creationUncertain && (
                <div className="admin-product-upload-retry-actions admin-product-uncertain-actions">
                    <Link to="/admin/products">Check Products</Link>
                </div>
            )}

            <form className="admin-product-create-form" onSubmit={handleSubmit} noValidate>
                <section className="admin-product-form-card" aria-labelledby="admin-product-details-heading">
                    <div className="admin-product-form-card-heading">
                        <div>
                            <h3 id="admin-product-details-heading">Product details</h3>
                            <p>Fields marked with <span aria-hidden="true">*</span> are required.</p>
                        </div>
                    </div>

                    <div className="admin-product-form-grid">
                        <div className="admin-product-form-field admin-product-field-wide">
                            <label htmlFor="admin-product-name">Product name <span aria-hidden="true">*</span></label>
                            <input
                                ref={nameInputRef}
                                id="admin-product-name"
                                name="name"
                                value={product.name}
                                onChange={updateProductField}
                                maxLength={200}
                                required
                                disabled={fieldsDisabled}
                                aria-invalid={Boolean(fieldErrors.name)}
                                aria-describedby={fieldErrors.name ? "admin-product-name-error" : undefined}
                            />
                            {fieldErrors.name && <span className="admin-product-field-error" id="admin-product-name-error">{fieldErrors.name}</span>}
                        </div>

                        <div className="admin-product-form-field admin-product-field-wide">
                            <label htmlFor="admin-product-description">Description <span aria-hidden="true">*</span></label>
                            <textarea
                                id="admin-product-description"
                                name="description"
                                value={product.description}
                                onChange={updateProductField}
                                rows={5}
                                required
                                disabled={fieldsDisabled}
                                aria-invalid={Boolean(fieldErrors.description)}
                                aria-describedby={fieldErrors.description ? "admin-product-description-error" : undefined}
                            />
                            {fieldErrors.description && <span className="admin-product-field-error" id="admin-product-description-error">{fieldErrors.description}</span>}
                        </div>

                        <div className="admin-product-form-field">
                            <label htmlFor="admin-product-price">Price (INR) <span aria-hidden="true">*</span></label>
                            <div className="admin-product-price-input">
                                <span aria-hidden="true">₹</span>
                                <input
                                    id="admin-product-price"
                                    name="price"
                                    type="text"
                                    inputMode="decimal"
                                    value={product.price}
                                    onChange={updateProductField}
                                    placeholder="0.00"
                                    required
                                    disabled={fieldsDisabled}
                                    aria-invalid={Boolean(fieldErrors.price)}
                                    aria-describedby={fieldErrors.price ? "admin-product-price-error" : undefined}
                                />
                            </div>
                            {fieldErrors.price && <span className="admin-product-field-error" id="admin-product-price-error">{fieldErrors.price}</span>}
                        </div>

                        <div className="admin-product-form-field">
                            <label htmlFor="admin-product-category">Category <span aria-hidden="true">*</span></label>
                            {categoryError ? (
                                <div className="admin-product-category-load-error" role="alert">
                                    <span>{categoryError}</span>
                                    <button type="button" onClick={() => setCategoryReloadKey((current) => current + 1)} disabled={categoryLoading || fieldsDisabled}>
                                        Retry
                                    </button>
                                </div>
                            ) : (
                                <select
                                    id="admin-product-category"
                                    name="category"
                                    value={product.category}
                                    onChange={updateProductField}
                                    required
                                    disabled={categoryLoading || fieldsDisabled}
                                    aria-invalid={Boolean(fieldErrors.category)}
                                    aria-describedby={fieldErrors.category ? "admin-product-category-error" : undefined}
                                >
                                    <option value="">{categoryLoading ? "Loading categories…" : "Select a category"}</option>
                                    {categories.map((category) => <option value={category.id} key={category.id}>{category.name}</option>)}
                                </select>
                            )}
                            {fieldErrors.category && <span className="admin-product-field-error" id="admin-product-category-error">{fieldErrors.category}</span>}
                            {!categoryLoading && !categoryError && categories.length === 0 && (
                                <span className="admin-product-field-hint">No active categories are available. Activate a category before adding products.</span>
                            )}
                        </div>

                        <div className="admin-product-form-field">
                            <label htmlFor="admin-product-stock">Stock quantity</label>
                            <input
                                id="admin-product-stock"
                                name="stockQuantity"
                                type="number"
                                min="0"
                                step="1"
                                value={product.stockQuantity}
                                onChange={updateProductField}
                                disabled={fieldsDisabled}
                                aria-invalid={Boolean(fieldErrors.stockQuantity)}
                                aria-describedby={fieldErrors.stockQuantity ? "admin-product-stock-error" : undefined}
                            />
                            {fieldErrors.stockQuantity && <span className="admin-product-field-error" id="admin-product-stock-error">{fieldErrors.stockQuantity}</span>}
                        </div>

                        <div className="admin-product-form-field">
                            <label htmlFor="admin-product-max-quantity">Maximum Quantity Per Customer</label>
                            <input
                                id="admin-product-max-quantity"
                                name="maxQuantityPerCustomer"
                                type="number"
                                min="1"
                                max={MAX_CART_ITEM_QUANTITY}
                                step="1"
                                value={product.maxQuantityPerCustomer}
                                onChange={updateProductField}
                                disabled={fieldsDisabled}
                                aria-invalid={Boolean(fieldErrors.maxQuantityPerCustomer)}
                                aria-describedby={fieldErrors.maxQuantityPerCustomer ? "admin-product-max-quantity-error" : undefined}
                            />
                            {fieldErrors.maxQuantityPerCustomer && <span className="admin-product-field-error" id="admin-product-max-quantity-error">{fieldErrors.maxQuantityPerCustomer}</span>}
                        </div>

                        <div className="admin-product-form-field">
                            <label htmlFor="admin-product-publication">Publication status</label>
                            <select
                                id="admin-product-publication"
                                name="isPublished"
                                value={product.isPublished}
                                onChange={updateProductField}
                                disabled={fieldsDisabled}
                                aria-invalid={Boolean(fieldErrors.isPublished)}
                                aria-describedby={fieldErrors.isPublished ? "admin-product-publication-error" : undefined}
                            >
                                <option value="false">Unpublished</option>
                                <option value="true">Published</option>
                            </select>
                            {fieldErrors.isPublished && <span className="admin-product-field-error" id="admin-product-publication-error">{fieldErrors.isPublished}</span>}
                        </div>
                    </div>
                </section>

                <section className="admin-product-form-card" aria-labelledby="admin-product-images-heading">
                    <div className="admin-product-form-card-heading admin-product-images-heading">
                        <div>
                            <h3 id="admin-product-images-heading">Product images <span aria-hidden="true">*</span></h3>
                            <p>At least one image is required. Choose up to {MAX_PRODUCT_IMAGES} JPEG, PNG, or WEBP images. Each file must be 5 MiB or smaller and 100–4000 pixels in each dimension.</p>
                        </div>
                        <label className={`admin-product-image-select${fieldsDisabled ? " is-disabled" : ""}`}>
                            <ImagePlus size={16} aria-hidden="true" />
                            <span>Select images</span>
                            <input
                                ref={fileInputRef}
                                type="file"
                                accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
                                multiple
                                required
                                onChange={handleImageSelection}
                                disabled={imageFieldsDisabled || validatingImages || selectedImages.length >= MAX_PRODUCT_IMAGES}
                                aria-label="Select product images"
                                aria-required="true"
                                aria-invalid={Boolean(fieldErrors.images)}
                                aria-describedby={fieldErrors.images ? "admin-product-images-error" : undefined}
                            />
                        </label>
                    </div>

                    {validatingImages && <p className="admin-product-image-validation-status" role="status">Checking image files…</p>}
                    {imageSelectionError && <p className="admin-product-field-error" role="alert">{imageSelectionError}</p>}
                    {fieldErrors.images && <p className="admin-product-field-error" id="admin-product-images-error" role="alert">{fieldErrors.images}</p>}

                    {selectedImages.length === 0 ? (
                        <div className="admin-product-images-empty">
                            <ImagePlus size={20} aria-hidden="true" />
                            <span>At least one image must be selected.</span>
                        </div>
                    ) : (
                        <fieldset className="admin-product-image-list" disabled={imageFieldsDisabled}>
                            <legend>Selected images and image details</legend>
                            {selectedImages.map((image, index) => (
                                <article className="admin-product-image-card" key={image.id}>
                                    <img src={image.previewUrl} alt={image.altText || `Preview of ${image.file.name}`} />
                                    <div className="admin-product-image-file">
                                        <strong title={image.file.name}>{image.file.name}</strong>
                                        <span>{(image.file.size / (1024 * 1024)).toFixed(2)} MiB</span>
                                    </div>
                                    <div className="admin-product-image-fields">
                                        <label>
                                            Alt text
                                            <input
                                                type="text"
                                                value={image.altText}
                                                maxLength={MAX_IMAGE_ALT_TEXT}
                                                onChange={(event) => updateImage(image.id, "altText", event.target.value)}
                                                aria-label={`Alt text for ${image.file.name}`}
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
                                                onChange={(event) => updateImage(image.id, "sortOrder", event.target.value)}
                                                aria-label={`Sort order for ${image.file.name}`}
                                            />
                                        </label>
                                    </div>
                                    <label className="admin-product-primary-choice">
                                        <input
                                            type="radio"
                                            name="admin-product-primary-image"
                                            checked={image.isPrimary}
                                            onChange={() => choosePrimaryImage(image.id)}
                                            aria-label={`Set ${image.file.name} as the primary image`}
                                        />
                                        <span>Primary</span>
                                    </label>
                                    <button
                                        type="button"
                                        className="admin-product-image-remove"
                                        onClick={() => removeImage(image.id)}
                                        aria-label={`Remove ${image.file.name}`}
                                    >
                                        <Trash2 size={15} aria-hidden="true" />
                                    </button>
                                    {fieldErrors[`image-${image.id}`] && <p className="admin-product-field-error admin-product-image-card-error" role="alert">{fieldErrors[`image-${image.id}`]}</p>}
                                    <span className="admin-product-image-index">Image {index + 1}</span>
                                </article>
                            ))}
                        </fieldset>
                    )}
                </section>

                <div className="admin-product-create-actions">
                    <Link to="/admin/products" className="admin-product-cancel-button">Cancel</Link>
                    <button
                        type="submit"
                        className="admin-product-submit-button"
                        disabled={submitting || validatingImages || cropQueue.length > 0 || categoryLoading || Boolean(categoryError) || categories.length === 0 || creationUncertain}
                    >
                        {submitting ? <LoaderCircle size={15} className="is-spinning" aria-hidden="true" /> : <Plus size={15} aria-hidden="true" />}
                        {submitting ? "Creating product…" : "Create Product"}
                    </button>
                </div>
            </form>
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
