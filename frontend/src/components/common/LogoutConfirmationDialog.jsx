import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import "./LogoutConfirmationDialog.css";

export default function LogoutConfirmationDialog({
    open,
    accountType,
    pending = false,
    returnFocusRef,
    onCancel,
    onConfirm,
}) {
    const dialogRef = useRef(null);
    const cancelButtonRef = useRef(null);
    const previousFocusRef = useRef(null);
    const callbacksRef = useRef({ onCancel, pending });

    useEffect(() => {
        callbacksRef.current = { onCancel, pending };
    }, [onCancel, pending]);

    useEffect(() => {
        if (!open) return undefined;

        previousFocusRef.current = document.activeElement;
        const preferredFocusTarget = returnFocusRef?.current;
        cancelButtonRef.current?.focus();

        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !callbacksRef.current.pending) {
                callbacksRef.current.onCancel?.();
                return;
            }
            if (event.key !== "Tab") return;

            const controls = dialogRef.current?.querySelectorAll("button:not(:disabled)") || [];
            const first = controls[0];
            const last = controls[controls.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last?.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first?.focus();
            }
        };

        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            const returnTarget = preferredFocusTarget || previousFocusRef.current;
            if (returnTarget?.isConnected) returnTarget.focus?.();
        };
    }, [open, returnFocusRef]);

    if (!open) return null;

    const message = accountType === "admin"
        ? "Are you sure you want to log out of the admin account?"
        : "Are you sure you want to log out of your account?";

    return (
        <div
            className="logout-confirmation-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !pending) onCancel?.();
            }}
        >
            <section
                ref={dialogRef}
                className="logout-confirmation-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="logout-confirmation-title"
                aria-describedby="logout-confirmation-message"
            >
                <button
                    type="button"
                    className="logout-confirmation-close"
                    aria-label="Close logout confirmation"
                    onClick={onCancel}
                    disabled={pending}
                >
                    <X size={18} aria-hidden="true" />
                </button>
                <h2 id="logout-confirmation-title">Logout?</h2>
                <p id="logout-confirmation-message">{message}</p>
                <div className="logout-confirmation-actions">
                    <button
                        ref={cancelButtonRef}
                        type="button"
                        className="logout-confirmation-cancel"
                        onClick={onCancel}
                        disabled={pending}
                    >
                        Cancel
                    </button>
                    <button
                        type="button"
                        className="logout-confirmation-confirm"
                        onClick={onConfirm}
                        disabled={pending}
                    >
                        {pending ? "Logging out…" : "Logout"}
                    </button>
                </div>
            </section>
        </div>
    );
}
