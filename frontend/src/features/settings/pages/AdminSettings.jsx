import { useEffect, useState } from "react";
import { Save, Trash2 } from "lucide-react";
import {
    getAdminShippingConfiguration,
    updateAdminShippingConfiguration,
} from "../../../services/adminShippingConfigurationService.js";
import {
    getAdminStoreConfiguration,
    updateAdminStoreConfiguration,
} from "../../../services/adminStoreConfigurationService.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import { getIndianStateCode, INDIAN_STATES, isKnownIndianState } from "../../../utils/indianStates.js";
import "./AdminSettings.css";

function getApiError(error, fallback) {
    const fieldErrors = error.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const firstError = Object.values(fieldErrors).flat().find(Boolean);
        if (firstError) return firstError;
    }

    return error.response?.data?.message || error.message || fallback;
}

const EMPTY_STORE_FORM = {
    store_name: "",
    address_line_1: "",
    address_line_2: "",
    city: "",
    state: "",
    postal_code: "",
    country: "India",
    phone: "",
    email: "",
    gstin: "",
    invoice_prefix: "INV",
};

const STORE_FIELD_LABELS = {
    store_name: "Store name",
    address_line_1: "Address line 1",
    city: "City",
    state: "State",
    postal_code: "Postal code",
    country: "Country",
    phone: "Phone",
    email: "Email",
    gstin: "GSTIN",
};

export default function AdminSettings() {
    const [shippingAmount, setShippingAmount] = useState("");
    const [storeForm, setStoreForm] = useState(EMPTY_STORE_FORM);
    const [storeLogoUrl, setStoreLogoUrl] = useState("");
    const [logoFile, setLogoFile] = useState(null);
    const [clearLogo, setClearLogo] = useState(false);
    const [missingInvoiceFields, setMissingInvoiceFields] = useState([]);
    const [invoiceReady, setInvoiceReady] = useState(false);
    const [storeSaving, setStoreSaving] = useState(false);
    const [storeError, setStoreError] = useState("");
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [loadError, setLoadError] = useState("");
    const [fieldError, setFieldError] = useState("");

    const applyStoreConfiguration = (configuration) => {
        if (!configuration) return;
        setStoreForm({
            store_name: configuration.store_name || "",
            address_line_1: configuration.address_line_1 || "",
            address_line_2: configuration.address_line_2 || "",
            city: configuration.city || "",
            state: configuration.state || "",
            postal_code: configuration.postal_code || "",
            country: configuration.country ?? "India",
            phone: configuration.phone || "",
            email: configuration.email || "",
            gstin: configuration.gstin || "",
            invoice_prefix: configuration.invoice_prefix || "INV",
        });
        setStoreLogoUrl(configuration.store_logo_url || "");
        setLogoFile(null);
        setClearLogo(false);
        setMissingInvoiceFields(Array.isArray(configuration.missing_invoice_fields) ? configuration.missing_invoice_fields : []);
        setInvoiceReady(Boolean(configuration.invoice_ready));
    };

    useEffect(() => {
        let active = true;
        Promise.all([
            getAdminShippingConfiguration(),
            getAdminStoreConfiguration(),
        ])
            .then(([shippingRes, storeRes]) => {
                if (!active) return;
                setShippingAmount(shippingRes.configuration.shipping_amount_inclusive);
                applyStoreConfiguration(storeRes.configuration);
            })
            .catch((error) => {
                if (active) {
                    setLoadError(getApiError(error, "Unable to load store settings."));
                }
            })
            .finally(() => {
                if (active) setLoading(false);
            });

        return () => {
            active = false;
        };
    }, []);

    const handleSave = async (event) => {
        event.preventDefault();
        if (saving) return;

        const amount = Number(shippingAmount);
        if (!Number.isFinite(amount) || amount < 0 || !/^\d+(\.\d{1,2})?$/.test(shippingAmount.trim())) {
            setFieldError("Enter a nonnegative amount with no more than two decimal places.");
            return;
        }

        setSaving(true);
        setFieldError("");
        try {
            const response = await updateAdminShippingConfiguration(shippingAmount.trim());
            setShippingAmount(response.configuration.shipping_amount_inclusive);
            notifySuccess("Shipping amount updated.");
        } catch (error) {
            const message = getApiError(error, "Unable to update the shipping amount.");
            setFieldError(message);
            notifyError(message);
        } finally {
            setSaving(false);
        }
    };

    const handleStoreFieldChange = (event) => {
        const { name, value } = event.target;
        setStoreForm((current) => ({ ...current, [name]: value }));
        setStoreError("");
    };

    const handleStoreSave = async (event) => {
        event.preventDefault();
        if (storeSaving) return;
        setStoreSaving(true);
        setStoreError("");
        try {
            const payload = new FormData();
            Object.entries(storeForm).forEach(([key, value]) => {
                payload.append(key, typeof value === "string" ? value.trim() : value);
            });
            if (logoFile) {
                payload.append("store_logo", logoFile);
            } else if (clearLogo) {
                payload.append("clear_logo", "true");
            }
            const response = await updateAdminStoreConfiguration(payload);
            applyStoreConfiguration(response.configuration);
            notifySuccess("Store & invoice details updated.");
        } catch (error) {
            const message = getApiError(error, "Unable to update store details.");
            setStoreError(message);
            notifyError(message);
        } finally {
            setStoreSaving(false);
        }
    };

    const retryLoad = () => {
        setLoadError("");
        setLoading(true);
        Promise.all([
            getAdminShippingConfiguration(),
            getAdminStoreConfiguration(),
        ])
            .then(([shippingRes, storeRes]) => {
                setShippingAmount(shippingRes.configuration.shipping_amount_inclusive);
                applyStoreConfiguration(storeRes.configuration);
            })
            .catch((error) => setLoadError(getApiError(error, "Unable to load store settings.")))
            .finally(() => setLoading(false));
    };

    return (
        <section className="admin-settings-page" aria-labelledby="admin-settings-title">
            <div className="admin-settings-heading">
                <div>
                    <p className="admin-settings-eyebrow">STORE CONFIGURATION</p>
                    <h2 id="admin-settings-title">Settings</h2>
                    <p>Manage the fixed shipping charge applied to new customer orders.</p>
                </div>
            </div>

            {loading ? (
                <div className="admin-settings-state" aria-live="polite">Loading shipping settings…</div>
            ) : loadError ? (
                <div className="admin-settings-state admin-settings-error" role="alert">
                    <p>{loadError}</p>
                    <button type="button" onClick={retryLoad}>Try again</button>
                </div>
            ) : (
                <div className="admin-settings-stack">
                    <form className="admin-settings-card" onSubmit={handleSave}>
                        <div className="admin-settings-card-heading">
                            <div>
                                <h3>Shipping charge</h3>
                                <p>One GST-inclusive amount per order. No location rules or free-shipping threshold.</p>
                            </div>
                            <span className="admin-settings-current-value">
                                ₹{Number(shippingAmount).toFixed(2)}
                            </span>
                        </div>

                        <label className="admin-settings-field" htmlFor="shipping-amount">
                            <span>Shipping amount (INR, GST-inclusive)</span>
                            <div className="admin-settings-input-wrap">
                                <span aria-hidden="true">₹</span>
                                <input
                                    id="shipping-amount"
                                    name="shipping_amount_inclusive"
                                    type="number"
                                    min="0"
                                    step="0.01"
                                    inputMode="decimal"
                                    value={shippingAmount}
                                    onChange={(event) => {
                                        setShippingAmount(event.target.value);
                                        setFieldError("");
                                    }}
                                    disabled={saving}
                                    required
                                />
                            </div>
                        </label>
                        {fieldError && <p className="admin-settings-field-error" role="alert">{fieldError}</p>}

                        <p className="admin-settings-note">
                            This amount is saved to each new order. Updating it does not change existing orders.
                        </p>

                        <div className="admin-settings-actions">
                            <button type="submit" disabled={saving}>
                                <Save size={16} aria-hidden="true" />
                                <span>{saving ? "Saving…" : "Save shipping amount"}</span>
                            </button>
                        </div>
                    </form>

                    <form className="admin-settings-card" onSubmit={handleStoreSave}>
                        <div className="admin-settings-card-heading">
                            <div>
                                <h3>Store &amp; invoice details</h3>
                                <p>Used on newly issued customer GST tax invoices. Previously issued invoices stay unchanged.</p>
                            </div>
                            <span className={`admin-settings-status-pill${invoiceReady ? " is-ready" : ""}`}>
                                {invoiceReady ? "Invoice ready" : "Incomplete"}
                            </span>
                        </div>

                        {!invoiceReady && missingInvoiceFields.length > 0 && (
                            <p className="admin-settings-missing-note" role="status">
                                Required before issuing invoices: {missingInvoiceFields.map((field) => STORE_FIELD_LABELS[field] || field).join(", ")}.
                            </p>
                        )}

                        <div className="admin-settings-grid">
                            <label className="admin-settings-field admin-settings-span-2" htmlFor="store-name">
                                <span>Store legal name</span>
                                <input
                                    id="store-name"
                                    name="store_name"
                                    className="admin-settings-text-input"
                                    value={storeForm.store_name}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                    placeholder="Registered business name"
                                />
                            </label>

                            <label className="admin-settings-field admin-settings-span-2" htmlFor="store-address-1">
                                <span>Address line 1</span>
                                <input
                                    id="store-address-1"
                                    name="address_line_1"
                                    className="admin-settings-text-input"
                                    value={storeForm.address_line_1}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field admin-settings-span-2" htmlFor="store-address-2">
                                <span>Address line 2 (optional)</span>
                                <input
                                    id="store-address-2"
                                    name="address_line_2"
                                    className="admin-settings-text-input"
                                    value={storeForm.address_line_2}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-city">
                                <span>City</span>
                                <input
                                    id="store-city"
                                    name="city"
                                    className="admin-settings-text-input"
                                    value={storeForm.city}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-state">
                                <span>
                                    State (determines CGST+SGST vs IGST)
                                    {getIndianStateCode(storeForm.state) ? ` · GST code ${getIndianStateCode(storeForm.state)}` : ""}
                                </span>
                                <select
                                    id="store-state"
                                    name="state"
                                    className="admin-settings-text-input"
                                    value={isKnownIndianState(storeForm.state) ? storeForm.state : ""}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                >
                                    <option value="">Select state or union territory…</option>
                                    {INDIAN_STATES.map((item) => (
                                        <option key={item.code} value={item.name}>
                                            {item.name} ({item.code})
                                        </option>
                                    ))}
                                </select>
                                {storeForm.state && !isKnownIndianState(storeForm.state) && (
                                    <span className="admin-settings-field-error">
                                        Current saved value &ldquo;{storeForm.state}&rdquo; is invalid. Please select a valid state.
                                    </span>
                                )}
                            </label>

                            <label className="admin-settings-field" htmlFor="store-postal">
                                <span>Postal code</span>
                                <input
                                    id="store-postal"
                                    name="postal_code"
                                    className="admin-settings-text-input"
                                    value={storeForm.postal_code}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-country">
                                <span>Country</span>
                                <input
                                    id="store-country"
                                    name="country"
                                    className="admin-settings-text-input"
                                    value={storeForm.country}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-phone">
                                <span>Phone</span>
                                <input
                                    id="store-phone"
                                    name="phone"
                                    className="admin-settings-text-input"
                                    value={storeForm.phone}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-email">
                                <span>Email</span>
                                <input
                                    id="store-email"
                                    name="email"
                                    type="email"
                                    className="admin-settings-text-input"
                                    value={storeForm.email}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-gstin">
                                <span>GSTIN (15 characters)</span>
                                <input
                                    id="store-gstin"
                                    name="gstin"
                                    className="admin-settings-text-input"
                                    value={storeForm.gstin}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                    maxLength={15}
                                    autoCapitalize="characters"
                                />
                            </label>

                            <label className="admin-settings-field" htmlFor="store-invoice-prefix">
                                <span>Invoice prefix</span>
                                <input
                                    id="store-invoice-prefix"
                                    name="invoice_prefix"
                                    className="admin-settings-text-input"
                                    value={storeForm.invoice_prefix}
                                    onChange={handleStoreFieldChange}
                                    disabled={storeSaving}
                                    maxLength={16}
                                    autoCapitalize="characters"
                                />
                            </label>

                            <div className="admin-settings-field admin-settings-span-2">
                                <span>Store logo (optional, JPG/PNG/WEBP, max 2 MB)</span>
                                <div className="admin-settings-logo-row">
                                    {storeLogoUrl && !clearLogo && (
                                        <img className="admin-settings-logo-preview" src={storeLogoUrl} alt="Current store logo" />
                                    )}
                                    <input
                                        type="file"
                                        accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                                        disabled={storeSaving}
                                        onChange={(event) => {
                                            const file = event.target.files?.[0] || null;
                                            setLogoFile(file);
                                            if (file) setClearLogo(false);
                                        }}
                                    />
                                    {storeLogoUrl && !clearLogo && (
                                        <button
                                            type="button"
                                            className="admin-settings-logo-remove"
                                            disabled={storeSaving}
                                            onClick={() => {
                                                setLogoFile(null);
                                                setClearLogo(true);
                                            }}
                                        >
                                            <Trash2 size={14} aria-hidden="true" />
                                            <span>Remove logo</span>
                                        </button>
                                    )}
                                </div>
                            </div>
                        </div>

                        {storeError && <p className="admin-settings-field-error" role="alert">{storeError}</p>}

                        <div className="admin-settings-actions admin-settings-actions-spaced">
                            <button type="submit" disabled={storeSaving}>
                                <Save size={16} aria-hidden="true" />
                                <span>{storeSaving ? "Saving…" : "Save store details"}</span>
                            </button>
                        </div>
                    </form>
                </div>
            )}
        </section>
    );
}
