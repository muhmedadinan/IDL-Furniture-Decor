import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";

import {
    createReturnIdempotencyKey,
    RETURN_REASONS,
    submitCustomerOrderReturn,
} from "../../../services/returnService.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";

const getReturnError = (error, fallback) => {
    const fieldErrors = error?.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const first = Object.values(fieldErrors).flat().find(Boolean);
        if (first) return String(first);
    }
    return error?.response?.data?.message || error?.message || fallback;
};

const buildPayloadSignature = (chosen) => (
    JSON.stringify(
        [...chosen]
            .sort((a, b) => a.order_item_id - b.order_item_id)
            .map((item) => [item.order_item_id, item.quantity, item.reason, item.explanation]),
    )
);

export default function ReturnRequestModal({ order, onClose, onSubmitted }) {
    const items = Array.isArray(order?.items) ? order.items : [];
    const [selections, setSelections] = useState(() => (
        Object.fromEntries(items.map((item) => [
            item.id,
            {
                selected: items.length === 1,
                quantity: String(item.quantity),
                reason: RETURN_REASONS[0],
                explanation: "",
            },
        ]))
    ));
    const [error, setError] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const submitKeyRef = useRef(createReturnIdempotencyKey());
    const lastPayloadSignatureRef = useRef("");
    const modalStateRef = useRef({ submitting, onClose });

    useEffect(() => { modalStateRef.current = { submitting, onClose }; }, [submitting, onClose]);
    useEffect(() => {
        const previous = document.activeElement;
        const onKeyDown = (event) => {
            if (event.key === "Escape" && !modalStateRef.current.submitting) {
                modalStateRef.current.onClose();
            }
        };
        document.addEventListener("keydown", onKeyDown);
        return () => {
            document.removeEventListener("keydown", onKeyDown);
            if (previous?.isConnected) previous.focus?.();
        };
    }, []);

    const updateSelection = (itemId, patch) => {
        setSelections((current) => ({
            ...current,
            [itemId]: { ...current[itemId], ...patch },
        }));
        setError("");
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (submitting) return;

        const selectedItems = items.filter((item) => selections[item.id]?.selected);
        if (selectedItems.length === 0) {
            setError("Select at least one item to return.");
            return;
        }

        const chosen = [];
        for (const item of selectedItems) {
            const entry = selections[item.id];
            const rawQuantity = String(entry.quantity ?? "").trim();
            if (!/^\d+$/.test(rawQuantity)) {
                setError(`Enter a whole return quantity between 1 and ${item.quantity} for ${item.product_name_snapshot}.`);
                return;
            }
            const parsedQuantity = Number(rawQuantity);
            if (!Number.isInteger(parsedQuantity) || parsedQuantity < 1 || parsedQuantity > item.quantity) {
                setError(`Enter a whole return quantity between 1 and ${item.quantity} for ${item.product_name_snapshot}.`);
                return;
            }
            const explanation = entry.reason === "Other" ? entry.explanation.trim() : "";
            if (entry.reason === "Other" && !explanation) {
                setError("Provide an explanation for every item marked 'Other'.");
                return;
            }
            chosen.push({
                order_item_id: item.id,
                quantity: parsedQuantity,
                reason: entry.reason,
                explanation,
            });
        }

        const signature = buildPayloadSignature(chosen);
        if (lastPayloadSignatureRef.current && lastPayloadSignatureRef.current !== signature) {
            submitKeyRef.current = createReturnIdempotencyKey();
        }
        lastPayloadSignatureRef.current = signature;

        setSubmitting(true);
        setError("");
        try {
            const response = await submitCustomerOrderReturn(order.id, {
                idempotency_key: submitKeyRef.current,
                items: chosen,
            });
            notifySuccess(response?.message || "Return request submitted successfully.");
            await onSubmitted?.(response.return_request);
        } catch (requestError) {
            const message = getReturnError(requestError, "Could not submit your return request.");
            setError(message);
            notifyError(message);
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div
            className="customer-order-cancel-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !submitting) onClose();
            }}
        >
            <section
                className="customer-order-cancel-dialog customer-return-dialog"
                role="dialog"
                aria-modal="true"
                aria-labelledby="customer-return-title"
            >
                <div className="customer-return-dialog-head">
                    <div>
                        <h2 id="customer-return-title">Request Return</h2>
                        <p>Order {order.order_number || `#${order.id}`}. Admin review is required before any wallet refund.</p>
                    </div>
                    <button
                        type="button"
                        className="customer-return-close-btn"
                        aria-label="Close"
                        onClick={onClose}
                        disabled={submitting}
                    >
                        <X size={18} aria-hidden="true" />
                    </button>
                </div>

                <form onSubmit={handleSubmit}>
                    <div className="customer-return-items">
                        {items.map((item) => {
                            const entry = selections[item.id] || {
                                selected: false,
                                quantity: 1,
                                reason: RETURN_REASONS[0],
                                explanation: "",
                            };
                            return (
                                <div className={`customer-return-item${entry.selected ? " is-selected" : ""}`} key={item.id}>
                                    <label className="customer-return-check">
                                        <input
                                            type="checkbox"
                                            checked={entry.selected}
                                            disabled={submitting}
                                            onChange={(event) => updateSelection(item.id, { selected: event.target.checked })}
                                        />
                                        <span>
                                            <strong>{item.product_name_snapshot}</strong>
                                            <small>Purchased qty: {item.quantity}</small>
                                        </span>
                                    </label>
                                    {entry.selected && (
                                        <div className="customer-return-item-fields">
                                            <label>
                                                Return quantity
                                                <input
                                                    type="number"
                                                    step={1}
                                                    min={1}
                                                    max={item.quantity}
                                                    value={entry.quantity}
                                                    disabled={submitting}
                                                    required
                                                    onChange={(event) => updateSelection(item.id, {
                                                        quantity: event.target.value,
                                                    })}
                                                />
                                            </label>
                                            <label>
                                                Reason
                                                <select
                                                    value={entry.reason}
                                                    disabled={submitting}
                                                    required
                                                    onChange={(event) => updateSelection(item.id, { reason: event.target.value })}
                                                >
                                                    {RETURN_REASONS.map((reason) => (
                                                        <option key={reason} value={reason}>{reason}</option>
                                                    ))}
                                                </select>
                                            </label>
                                            {entry.reason === "Other" && (
                                                <label className="customer-return-span-2">
                                                    Explanation
                                                    <textarea
                                                        value={entry.explanation}
                                                        disabled={submitting}
                                                        required
                                                        maxLength={2000}
                                                        placeholder="Describe the issue clearly"
                                                        onChange={(event) => updateSelection(item.id, { explanation: event.target.value })}
                                                    />
                                                </label>
                                            )}
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>

                    {error && <p className="customer-order-cancel-error" role="alert">{error}</p>}

                    <div className="customer-order-cancel-actions">
                        <button
                            className="customer-order-cancel-secondary"
                            type="button"
                            onClick={onClose}
                            disabled={submitting}
                        >
                            Cancel
                        </button>
                        <button
                            className="customer-order-cancel-confirm"
                            type="submit"
                            disabled={submitting}
                        >
                            {submitting ? "Submitting…" : "Submit Return Request"}
                        </button>
                    </div>
                </form>
            </section>
        </div>
    );
}
