import { useEffect, useState } from "react";
import { Save } from "lucide-react";
import {
    getAdminShippingConfiguration,
    updateAdminShippingConfiguration,
} from "../../services/adminShippingConfigurationService.js";
import { notifyError, notifySuccess } from "../../utils/notifications.js";
import "./AdminSettings.css";

function getApiError(error, fallback) {
    const fieldErrors = error.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const firstError = Object.values(fieldErrors).flat().find(Boolean);
        if (firstError) return firstError;
    }

    return error.response?.data?.message || error.message || fallback;
}

export default function AdminSettings() {
    const [shippingAmount, setShippingAmount] = useState("");
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [loadError, setLoadError] = useState("");
    const [fieldError, setFieldError] = useState("");

    useEffect(() => {
        let active = true;
        getAdminShippingConfiguration()
            .then((response) => {
                if (active) {
                    setShippingAmount(response.configuration.shipping_amount_inclusive);
                }
            })
            .catch((error) => {
                if (active) {
                    setLoadError(getApiError(error, "Unable to load shipping settings."));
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

    const retryLoad = () => {
        setLoadError("");
        setLoading(true);
        getAdminShippingConfiguration()
            .then((response) => setShippingAmount(response.configuration.shipping_amount_inclusive))
            .catch((error) => setLoadError(getApiError(error, "Unable to load shipping settings.")))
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
            )}
        </section>
    );
}
