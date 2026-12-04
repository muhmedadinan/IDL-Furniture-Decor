import { useEffect, useRef } from "react";
import { AlertTriangle, Ban, X } from "lucide-react";
import "./CustomerStatusDialog.css";

export default function CustomerStatusDialog({
    open,
    action,
    customerName,
    pending,
    error,
    onCancel,
    onConfirm,
}) {
    const cancelButtonRef = useRef(null);
    const previousFocusRef = useRef(null);
    const onCancelRef = useRef(onCancel);
    const pendingRef = useRef(pending);
    const isBlocking = action === "block";

    useEffect(() => {
        onCancelRef.current = onCancel;
        pendingRef.current = pending;
    }, [onCancel, pending]);

    useEffect(() => {
        if (!open) return undefined;

        previousFocusRef.current = document.activeElement;
        cancelButtonRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !pendingRef.current) onCancelRef.current();
            if (event.key === "Tab") {
                const controls = event.currentTarget.querySelectorAll("button:not(:disabled)");
                const first = controls[0];
                const last = controls[controls.length - 1];
                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last?.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first?.focus();
                }
            }
        };
        const dialog = document.querySelector(".admin-customer-dialog");
        dialog?.addEventListener("keydown", handleKeyDown);

        return () => {
            dialog?.removeEventListener("keydown", handleKeyDown);
            previousFocusRef.current?.focus?.();
        };
    }, [open]);

    if (!open) return null;

    return (
        <div className="admin-customer-dialog-backdrop">
            <section
                className="admin-customer-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="admin-customer-dialog-title"
                aria-describedby="admin-customer-dialog-description"
            >
                <div className="admin-customer-dialog-icon" aria-hidden="true">
                    {isBlocking ? <AlertTriangle size={21} /> : <Ban size={21} />}
                </div>
                <button
                    type="button"
                    className="admin-customer-dialog-close"
                    onClick={onCancel}
                    disabled={pending}
                    aria-label="Close confirmation"
                >
                    <X size={18} aria-hidden="true" />
                </button>
                <h2 id="admin-customer-dialog-title">{isBlocking ? "Block customer?" : "Unblock customer?"}</h2>
                <p id="admin-customer-dialog-description">
                    {isBlocking
                        ? `Block ${customerName}? This prevents the customer from accessing protected customer features.`
                        : `Unblock ${customerName}? This restores access to protected customer features, subject to the account's other status checks.`}
                </p>
                {error && <p className="admin-customer-dialog-error" role="alert">{error}</p>}
                <div className="admin-customer-dialog-actions">
                    <button
                        ref={cancelButtonRef}
                        type="button"
                        className="admin-customer-dialog-cancel"
                        onClick={onCancel}
                        disabled={pending}
                    >
                        Cancel
                    </button>
                    <button
                        type="button"
                        className="admin-customer-dialog-confirm"
                        onClick={onConfirm}
                        disabled={pending}
                    >
                        {pending ? "Updating…" : isBlocking ? "Block customer" : "Unblock customer"}
                    </button>
                </div>
            </section>
        </div>
    );
}
