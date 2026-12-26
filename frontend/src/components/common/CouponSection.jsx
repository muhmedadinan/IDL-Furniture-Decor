import { useId, useState } from "react";
import { Tag, X } from "lucide-react";

import "./CouponSection.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

const formatMoney = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "₹0.00";
};

export default function CouponSection({
    appliedCoupon,
    applying = false,
    disabled = false,
    disabledNote = "",
    error = "",
    message = "",
    onApply,
    onRemove,
    onClearFeedback,
}) {
    const inputId = useId();
    const [codeInput, setCodeInput] = useState("");
    const [localError, setLocalError] = useState("");

    const displayError = error || localError;
    const isApplied = Boolean(appliedCoupon?.code);

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (applying || disabled || isApplied) return;
        const normalized = codeInput.trim();
        if (!normalized) {
            setLocalError("Enter a coupon code.");
            return;
        }
        setLocalError("");
        const applied = await onApply(normalized);
        if (applied) setCodeInput("");
    };

    const handleRemove = () => {
        if (applying || disabled) return;
        setLocalError("");
        onClearFeedback?.();
        onRemove();
    };

    return (
        <section className="idl-coupon-section" aria-label="Apply coupon">
            <div className="idl-coupon-heading">
                <Tag size={15} aria-hidden="true" />
                <h3>Coupon</h3>
            </div>

            {isApplied ? (
                <div className="idl-coupon-applied" role="status">
                    <div className="idl-coupon-applied-info">
                        <strong>{appliedCoupon.code}</strong>
                        <span>
                            {appliedCoupon.discountAmount
                                ? `−${formatMoney(appliedCoupon.discountAmount)} off`
                                : "Applied"}
                        </span>
                    </div>
                    <button
                        type="button"
                        className="idl-coupon-remove"
                        onClick={handleRemove}
                        disabled={applying || disabled}
                        aria-label={`Remove coupon ${appliedCoupon.code}`}
                    >
                        <X size={14} aria-hidden="true" />
                        <span>Remove</span>
                    </button>
                </div>
            ) : (
                <div className="idl-coupon-form" role="group" aria-label="Coupon code entry">
                    <label htmlFor={inputId} className="idl-coupon-sr-only">
                        Coupon code
                    </label>
                    <input
                        id={inputId}
                        type="text"
                        value={codeInput}
                        onChange={(event) => {
                            setCodeInput(event.target.value);
                            if (localError) setLocalError("");
                            if (error || message) onClearFeedback?.();
                        }}
                        onKeyDown={(event) => {
                            if (event.key === "Enter" && !event.nativeEvent?.isComposing) {
                                event.preventDefault();
                                event.stopPropagation();
                                handleSubmit(event);
                            }
                        }}
                        placeholder="Enter coupon code"
                        autoComplete="off"
                        maxLength={64}
                        disabled={applying || disabled}
                        aria-invalid={Boolean(displayError)}
                    />
                    <button
                        type="button"
                        className="idl-coupon-apply"
                        onClick={handleSubmit}
                        disabled={applying || disabled || !codeInput.trim()}
                    >
                        {applying ? "Applying…" : "Apply"}
                    </button>
                </div>
            )}

            {disabled && disabledNote && (
                <p className="idl-coupon-note" role="status">{disabledNote}</p>
            )}
            {!displayError && message && (
                <p className="idl-coupon-success" role="status">{message}</p>
            )}
            {displayError && (
                <p className="idl-coupon-error" role="alert">{displayError}</p>
            )}
        </section>
    );
}
