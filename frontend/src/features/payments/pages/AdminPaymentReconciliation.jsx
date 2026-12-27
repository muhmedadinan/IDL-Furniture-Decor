import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
    AlertTriangle,
    Banknote,
    CheckCircle2,
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    Eye,
    Filter,
    MoreHorizontal,
    Plus,
    RotateCcw,
    Search,
    Wallet,
    X,
    Zap,
} from "lucide-react";

import {
    getAdminPayment,
    getAdminPayments,
    reconcileAdminRefund,
    recordAdminCODCollection,
    submitAdminRefund,
} from "../../../services/adminPaymentService.js";
import {
    formatAdminOrderNumber,
    formatPaymentCurrency,
    formatPaymentMethodLabel,
    formatPaymentStatus,
    getPaymentOrderCode,
    getPaymentReferenceLine,
    getPaymentStatusTone,
    getPaymentViewState,
    getReconciliationReasons,
    getRefundReconciliationCandidate,
} from "../../../utils/adminPayments.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import "./AdminPaymentReconciliation.css";

const METHOD_FILTERS = [
    ["", "All methods"],
    ["razorpay", "Razorpay"],
    ["cod", "Cash on Delivery"],
    ["wallet", "Wallet"],
];

const STATUS_FILTERS = [
    ["payment", "pending", "Payment: Pending"],
    ["payment", "authorized", "Payment: Authorized"],
    ["payment", "paid", "Payment: Paid"],
    ["payment", "failed", "Payment: Failed"],
    ["payment", "refund_pending", "Payment: Refund pending"],
    ["payment", "partially_refunded", "Payment: Partially refunded"],
    ["payment", "refunded", "Payment: Refunded"],
    ["attempt", "pending", "Attempt: Pending"],
    ["attempt", "authorized", "Attempt: Authorized"],
    ["attempt", "failed", "Attempt: Failed"],
    ["attempt", "captured", "Attempt: Captured"],
    ["capture", "inventory_committed", "Capture: Inventory committed"],
    ["capture", "refund_pending", "Capture: Refund pending"],
    ["capture", "reconciliation_required", "Capture: Reconciliation required"],
    ["refund", "requested", "Refund: Requested"],
    ["refund", "processing", "Refund: Processing"],
    ["refund", "succeeded", "Refund: Succeeded"],
    ["refund", "failed", "Refund: Failed"],
    ["operation", "pending", "Provider operation: Pending"],
    ["operation", "submitting", "Provider operation: Submitting"],
    ["operation", "succeeded", "Provider operation: Succeeded"],
    ["operation", "unknown", "Provider operation: Unknown"],
    ["operation", "failed", "Provider operation: Failed"],
    ["operation", "reconciliation_required", "Provider operation: Reconciliation required"],
    ["webhook", "received", "Webhook: Received"],
    ["webhook", "processed", "Webhook: Processed"],
    ["webhook", "ignored", "Webhook: Ignored"],
    ["webhook", "failed", "Webhook: Failed"],
    ["webhook", "reconciliation_required", "Webhook: Reconciliation required"],
];

function createUuid() {
    if (typeof globalThis.crypto?.randomUUID === "function") {
        return globalThis.crypto.randomUUID();
    }
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function formatDate(value) {
    if (!value) return "—";
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime())
        ? "—"
        : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(parsed);
}

function MethodIcon({ method }) {
    if (method === "cod") return <Banknote size={17} aria-hidden="true" />;
    if (method === "wallet") return <Wallet size={17} aria-hidden="true" />;
    return <Zap size={17} aria-hidden="true" />;
}

function StatusBadge({ status }) {
    const tone = getPaymentStatusTone(status);
    return (
        <span className={`admin-payment-pill is-${tone}`}>
            <span className="admin-payment-pill-dot" aria-hidden="true" />
            <span>{formatPaymentStatus(status)}</span>
        </span>
    );
}

function ReconciliationNotice({ payment }) {
    const reasons = getReconciliationReasons(payment);
    if (!payment?.requires_reconciliation || !reasons.length) return null;
    return (
        <div className="admin-payment-warning" role="alert">
            <AlertTriangle size={18} aria-hidden="true" />
            <div>
                <strong>Manual reconciliation required</strong>
                <ul>{reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
            </div>
        </div>
    );
}

function LifecycleSection({ title, records = [], render }) {
    return (
        <section className="admin-payment-lifecycle-section">
            <h4>{title}</h4>
            {!records.length
                ? <p className="admin-payment-muted">No records.</p>
                : <ul>{records.map((item) => <li key={item.id}>{render(item)}</li>)}</ul>}
        </section>
    );
}

function getPageNumbers(currentPage, totalPages) {
    if (!totalPages || totalPages <= 1) return [1];
    if (totalPages <= 7) {
        return Array.from({ length: totalPages }, (_, index) => index + 1);
    }
    const pages = new Set([1, totalPages, currentPage - 1, currentPage, currentPage + 1]);
    return [...pages]
        .filter((value) => value >= 1 && value <= totalPages)
        .sort((left, right) => left - right);
}

function ConfirmDialog({ title, message, confirmLabel, busyLabel, busy, error, onCancel, onConfirm, children }) {
    const dialogRef = useRef(null);
    const cancelRef = useRef(null);

    useEffect(() => {
        const returnFocus = document.activeElement;
        cancelRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !busy) onCancel();
            if (event.key === "Tab") {
                const controls = dialogRef.current?.querySelectorAll("button:not(:disabled), a[href]") || [];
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
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            returnFocus?.focus?.();
        };
    }, [busy, onCancel]);

    return (
        <div
            className="admin-payment-confirm-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !busy) onCancel();
            }}
        >
            <section
                ref={dialogRef}
                className="admin-payment-confirm-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="admin-payment-dialog-title"
                aria-describedby="admin-payment-dialog-message"
            >
                <h3 id="admin-payment-dialog-title">{title}</h3>
                <p id="admin-payment-dialog-message">{message}</p>
                {children}
                {error && <p className="admin-payment-reconcile-error" role="alert">{error}</p>}
                <div className="admin-payment-confirm-actions">
                    <button ref={cancelRef} type="button" onClick={onCancel} disabled={busy}>
                        Cancel
                    </button>
                    {onConfirm && (
                        <button type="button" className="is-primary" onClick={onConfirm} disabled={busy}>
                            {busy ? busyLabel : confirmLabel}
                        </button>
                    )}
                </div>
            </section>
        </div>
    );
}

function PaymentDetails({ payment, loading, error, onClose, onRefresh, onRequestMarkCollected, onRequestIssueRefund }) {
    const [confirmingRefund, setConfirmingRefund] = useState(false);
    const [reconciling, setReconciling] = useState(false);
    const [reconciliationError, setReconciliationError] = useState("");
    const requestInFlightRef = useRef(false);
    const reconciliationCandidate = getRefundReconciliationCandidate(payment);

    const reconcileRefund = async () => {
        if (!reconciliationCandidate || requestInFlightRef.current) return;
        requestInFlightRef.current = true;
        setReconciling(true);
        setReconciliationError("");
        try {
            const response = await reconcileAdminRefund(reconciliationCandidate.id);
            if (!response?.success) throw new Error(response?.message || "The existing refund could not be reconciled.");
            setConfirmingRefund(false);
            notifySuccess(response.message || "The existing refund was reconciled.");
            await onRefresh?.(payment.id);
        } catch (requestError) {
            const message = requestError.response?.data?.message
                || requestError.message
                || "The existing refund could not be reconciled.";
            setReconciliationError(message);
            notifyError(message);
        } finally {
            requestInFlightRef.current = false;
            setReconciling(false);
        }
    };

    if (loading) return <section className="admin-payment-detail" role="status">Loading payment details…</section>;
    if (error) return <section className="admin-payment-detail" role="alert"><p>{error}</p></section>;
    if (!payment) return null;

    const isCOD = payment.payment_method === "cod";
    const isWallet = payment.payment_method === "wallet";

    return (
        <section className="admin-payment-detail" aria-labelledby="payment-detail-title">
            <div className="admin-payment-detail-heading">
                <div>
                    <p className="admin-payment-eyebrow">PAYMENT RECORD</p>
                    <h3 id="payment-detail-title">
                        {getPaymentOrderCode(payment)}
                        {payment.customer_name ? ` · ${payment.customer_name}` : ""}
                    </h3>
                    <p className="admin-payment-detail-uuid">{formatAdminOrderNumber(payment.order_number)}</p>
                </div>
                <button
                    type="button"
                    className="admin-payment-icon-button"
                    onClick={onClose}
                    aria-label="Close payment details"
                >
                    <X size={18} />
                </button>
            </div>
            <ReconciliationNotice payment={payment} />
            <dl className="admin-payment-summary">
                <div><dt>Order status</dt><dd><StatusBadge status={payment.status} /></dd></div>
                <div><dt>Payment status</dt><dd><StatusBadge status={payment.payment_status} /></dd></div>
                <div><dt>Payment method</dt><dd>{formatPaymentMethodLabel(payment.payment_method)}</dd></div>
                <div><dt>Amount</dt><dd>{formatPaymentCurrency(payment.payable_total_inclusive, payment.currency)}</dd></div>
                <div><dt>Created</dt><dd>{formatDate(payment.created_at)}</dd></div>
            </dl>

            {isCOD ? (
                <section className="admin-payment-lifecycle-section">
                    <h4>Cash on Delivery collection</h4>
                    <ul>
                        <li>
                            <strong>{payment.cod_collected_at ? "Collection verified" : "Awaiting collection"}</strong>
                            <span>{payment.cod_collected_at ? formatDate(payment.cod_collected_at) : "Recorded when out for delivery or delivered"}</span>
                            <span>{payment.cod_collected_by_name ? `Verified by ${payment.cod_collected_by_name}` : "No verifier recorded yet"}</span>
                            <StatusBadge status={payment.payment_status} />
                        </li>
                    </ul>
                </section>
            ) : !isWallet ? (
                <>
                    <LifecycleSection
                        title="Payment attempts"
                        records={payment.payment_attempts}
                        render={(item) => (
                            <>
                                <strong>Attempt {item.attempt_number}</strong>
                                <span>{item.provider_order_id || "Provider order not assigned"}</span>
                                <span>{formatPaymentCurrency(item.amount, item.currency)}</span>
                                <StatusBadge status={item.status} />
                                <small>{formatDate(item.created_at)}</small>
                            </>
                        )}
                    />
                    <LifecycleSection
                        title="Capture events"
                        records={payment.payment_events}
                        render={(item) => (
                            <>
                                <strong>{item.provider_capture_id}</strong>
                                <span>Event {item.provider_event_id}</span>
                                <span>{formatPaymentCurrency(item.amount, item.currency)}</span>
                                <StatusBadge status={item.processing_status} />
                                <small>{formatDate(item.captured_at)}</small>
                            </>
                        )}
                    />
                    <LifecycleSection
                        title="Refunds"
                        records={payment.refunds}
                        render={(item) => (
                            <>
                                <strong>{item.provider_refund_id || "Provider refund not assigned"}</strong>
                                <span>Reason: {item.reason_code}</span>
                                <span>{formatPaymentCurrency(item.amount, item.currency)}</span>
                                <StatusBadge status={item.status} />
                                <small>{formatDate(item.created_at)}</small>
                            </>
                        )}
                    />
                    <LifecycleSection
                        title="Provider operations"
                        records={payment.provider_operations}
                        render={(item) => (
                            <>
                                <strong>{formatPaymentStatus(item.operation_type)}</strong>
                                <span>{item.provider_reference_id || "Provider reference not assigned"}</span>
                                <StatusBadge status={item.status} />
                                {item.safe_error_code && <span>Code: {item.safe_error_code}</span>}
                                <small>Attempts: {item.attempt_count} · {formatDate(item.updated_at)}</small>
                            </>
                        )}
                    />
                    <LifecycleSection
                        title="Webhook events"
                        records={payment.webhook_events}
                        render={(item) => (
                            <>
                                <strong>{item.event_type}</strong>
                                <span>Event {item.provider_event_id}</span>
                                <span>{item.provider_payment_id || item.provider_refund_id || "No provider reference"}</span>
                                <StatusBadge status={item.status} />
                                {item.safe_error_code && <span>Code: {item.safe_error_code}</span>}
                                <small>{formatDate(item.received_at)}</small>
                            </>
                        )}
                    />
                </>
            ) : (
                <section className="admin-payment-lifecycle-section">
                    <h4>Wallet payment</h4>
                    <p className="admin-payment-muted">Paid using customer Wallet balance. No external provider events apply.</p>
                </section>
            )}

            <div className="admin-payment-detail-actions">
                {payment.payment_status === "pending" && payment.payment_method === "cod" && (
                    <button
                        type="button"
                        className="admin-payment-reconcile-button"
                        onClick={() => onRequestMarkCollected?.(payment)}
                        disabled={!payment.can_mark_cod_collected}
                        title={payment.can_mark_cod_collected
                            ? "Verify Cash on Delivery collection"
                            : "Available once the order is out for delivery or delivered"}
                    >
                        <CheckCircle2 size={15} aria-hidden="true" />
                        <span>Mark collected</span>
                    </button>
                )}
                {payment.payment_status === "paid" && (
                    <button
                        type="button"
                        className="admin-payment-secondary-button"
                        onClick={() => onRequestIssueRefund?.(payment)}
                    >
                        <RotateCcw size={15} aria-hidden="true" />
                        <span>Issue refund</span>
                    </button>
                )}
                {reconciliationCandidate && (
                    <button
                        type="button"
                        className="admin-payment-reconcile-button"
                        onClick={() => { setReconciliationError(""); setConfirmingRefund(true); }}
                        disabled={reconciling}
                    >
                        Reconcile Refund
                    </button>
                )}
            </div>

            {confirmingRefund && (
                <ConfirmDialog
                    title="Reconcile existing refund?"
                    message="This will verify the existing provider refund and matching webhook event. It will not submit another refund or change order inventory."
                    confirmLabel="Confirm Reconciliation"
                    busyLabel="Reconciling…"
                    busy={reconciling}
                    error={reconciliationError}
                    onCancel={() => setConfirmingRefund(false)}
                    onConfirm={reconcileRefund}
                />
            )}
        </section>
    );
}

function RecordCODModal({ onClose, onSelectOrder }) {
    const [candidates, setCandidates] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    useEffect(() => {
        const controller = new AbortController();
        getAdminPayments({
            page: 1,
            pageSize: 50,
            paymentMethod: "cod",
            statusType: "payment",
            status: "pending",
            signal: controller.signal,
        })
            .then((response) => {
                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.payments)) {
                    throw new Error(response?.message || "Pending COD orders could not be loaded.");
                }
                setCandidates(response.payments);
                setError("");
            })
            .catch((requestError) => {
                if (controller.signal.aborted) return;
                setError(requestError.response?.data?.message || requestError.message || "Pending COD orders could not be loaded.");
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoading(false);
            });
        return () => controller.abort();
    }, []);

    return (
        <div
            className="admin-payment-confirm-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget) onClose();
            }}
        >
            <section
                className="admin-payment-confirm-dialog is-wide"
                role="dialog"
                aria-modal="true"
                aria-labelledby="record-cod-modal-title"
            >
                <div className="admin-payment-detail-heading">
                    <div>
                        <p className="admin-payment-eyebrow">CASH ON DELIVERY</p>
                        <h3 id="record-cod-modal-title">Record COD collection</h3>
                    </div>
                    <button type="button" className="admin-payment-icon-button" onClick={onClose} aria-label="Close Record COD dialog">
                        <X size={18} />
                    </button>
                </div>
                <p className="admin-payment-modal-subtitle">
                    Select a pending Cash on Delivery order that is out for delivery or delivered to verify cash collection.
                </p>
                {loading ? (
                    <p className="admin-payment-muted" role="status">Loading pending COD orders…</p>
                ) : error ? (
                    <p className="admin-payment-reconcile-error" role="alert">{error}</p>
                ) : candidates.length === 0 ? (
                    <p className="admin-payment-muted">No pending COD orders found.</p>
                ) : (
                    <ul className="admin-payment-cod-picker">
                        {candidates.map((order) => (
                            <li key={order.id}>
                                <div className="admin-payment-cod-picker-info">
                                    <strong>{getPaymentOrderCode(order)} · {order.customer_name || "Customer"}</strong>
                                    <small>
                                        {formatPaymentCurrency(order.payable_total_inclusive, order.currency)}
                                        {" · "}
                                        Order status: {formatPaymentStatus(order.status)}
                                    </small>
                                </div>
                                <button
                                    type="button"
                                    className="admin-payment-picker-button"
                                    disabled={!order.can_mark_cod_collected}
                                    onClick={() => onSelectOrder(order)}
                                    title={order.can_mark_cod_collected
                                        ? "Mark this COD order as collected"
                                        : "Available once out for delivery or delivered"}
                                >
                                    {order.can_mark_cod_collected ? "Mark collected" : "Not at delivery"}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </section>
        </div>
    );
}

export function PaymentReconciliationContent({
    loading,
    error,
    payments = [],
    selectedPayment,
    detailLoading,
    detailError,
    pagination,
    onRetry,
    onSelect,
    onPageChange,
    onCloseDetails,
    onMarkCollected,
    onIssueRefund,
}) {
    const [openMenuId, setOpenMenuId] = useState(null);
    const menuContainerRef = useRef(null);

    useEffect(() => {
        if (openMenuId === null) return undefined;
        const handleKeyDown = (event) => {
            if (event.key === "Escape") setOpenMenuId(null);
        };
        const handleClickOutside = (event) => {
            if (menuContainerRef.current && !menuContainerRef.current.contains(event.target)) {
                setOpenMenuId(null);
            }
        };
        document.addEventListener("keydown", handleKeyDown);
        document.addEventListener("mousedown", handleClickOutside);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            document.removeEventListener("mousedown", handleClickOutside);
        };
    }, [openMenuId]);

    const state = getPaymentViewState({ loading, error, payments });
    if (state === "loading") return <div className="admin-payment-state" role="status">Loading payment records…</div>;
    if (state === "error") {
        return (
            <div className="admin-payment-state admin-payment-error" role="alert">
                <p>{error}</p>
                <button type="button" onClick={onRetry}>Try again</button>
            </div>
        );
    }
    if (state === "empty") {
        return (
            <div className="admin-payment-state">
                <strong>No payment records found.</strong>
                <p>Try changing the filters or search term.</p>
            </div>
        );
    }

    const total = Number(pagination?.count ?? payments.length);
    const currentPage = Number(pagination?.page ?? 1);
    const pageSize = Number(pagination?.page_size ?? 10);
    const totalPages = Number(pagination?.total_pages ?? 1);
    const startItem = total > 0 ? ((currentPage - 1) * pageSize) + 1 : 0;
    const endItem = Math.min(currentPage * pageSize, total);
    const pageNumbers = getPageNumbers(currentPage, totalPages);

    return (
        <>
            <div className="admin-payment-table-wrap" ref={menuContainerRef}>
                <table className="admin-payment-table">
                    <thead>
                        <tr>
                            <th>Payment / Order</th>
                            <th>Method</th>
                            <th>Amount</th>
                            <th>Status</th>
                            <th className="admin-payment-actions-col">Actions</th>
                        </tr>
                    </thead>
                    <tbody>
                        {payments.map((payment, rowIndex) => {
                            const isMenuOpen = openMenuId === payment.id;
                            const openUp = payments.length > 3 && rowIndex >= payments.length - 2;
                            const isPaid = payment.payment_status === "paid";
                            const isPending = payment.payment_status === "pending";
                            const canCollectCOD = Boolean(payment.can_mark_cod_collected);

                            return (
                                <tr key={payment.id}>
                                    <td>
                                        <div className="admin-payment-order-cell">
                                            <span className="admin-payment-method-icon">
                                                <MethodIcon method={payment.payment_method} />
                                            </span>
                                            <div className="admin-payment-order-copy">
                                                <strong>
                                                    {getPaymentOrderCode(payment)}
                                                    {payment.customer_name ? ` · ${payment.customer_name}` : ""}
                                                </strong>
                                                <small className="admin-payment-mono">
                                                    {getPaymentReferenceLine(payment)}
                                                </small>
                                            </div>
                                        </div>
                                    </td>
                                    <td className="admin-payment-method-cell">
                                        {formatPaymentMethodLabel(payment.payment_method)}
                                    </td>
                                    <td className="admin-payment-amount-cell">
                                        {formatPaymentCurrency(payment.payable_total_inclusive, payment.currency)}
                                    </td>
                                    <td>
                                        <div className="admin-payment-status-cell">
                                            <StatusBadge status={payment.payment_status} />
                                            {payment.requires_reconciliation && (
                                                <span className="admin-payment-review">Manual review</span>
                                            )}
                                        </div>
                                    </td>
                                    <td className="admin-payment-menu-cell">
                                        <button
                                            type="button"
                                            className="admin-payment-menu-trigger"
                                            aria-label={`Actions for ${getPaymentOrderCode(payment)}`}
                                            aria-haspopup="menu"
                                            aria-expanded={isMenuOpen}
                                            onClick={() => setOpenMenuId((current) => (current === payment.id ? null : payment.id))}
                                        >
                                            <MoreHorizontal size={18} aria-hidden="true" />
                                        </button>
                                        {isMenuOpen && (
                                            <div
                                                className={`admin-payment-menu-dropdown${openUp ? " is-open-up" : ""}`}
                                                role="menu"
                                            >
                                                <button
                                                    type="button"
                                                    role="menuitem"
                                                    className="admin-payment-menu-item"
                                                    onClick={() => {
                                                        setOpenMenuId(null);
                                                        onSelect(payment.id);
                                                    }}
                                                >
                                                    <Eye size={15} aria-hidden="true" />
                                                    <span>View details</span>
                                                </button>
                                                {isPaid && (
                                                    <button
                                                        type="button"
                                                        role="menuitem"
                                                        className="admin-payment-menu-item"
                                                        onClick={() => {
                                                            setOpenMenuId(null);
                                                            onIssueRefund?.(payment);
                                                        }}
                                                    >
                                                        <RotateCcw size={15} aria-hidden="true" />
                                                        <span>Issue refund</span>
                                                    </button>
                                                )}
                                                {isPending && (
                                                    <button
                                                        type="button"
                                                        role="menuitem"
                                                        className="admin-payment-menu-item"
                                                        disabled={!canCollectCOD}
                                                        title={canCollectCOD
                                                            ? "Verify Cash on Delivery collection"
                                                            : payment.payment_method === "cod"
                                                                ? "Available once out for delivery or delivered"
                                                                : "Only Cash on Delivery orders can be marked collected"}
                                                        onClick={() => {
                                                            setOpenMenuId(null);
                                                            if (canCollectCOD) onMarkCollected?.(payment);
                                                        }}
                                                    >
                                                        <CheckCircle2 size={15} aria-hidden="true" />
                                                        <span>Mark collected</span>
                                                    </button>
                                                )}
                                            </div>
                                        )}
                                    </td>
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>

            <footer className="admin-payment-footer">
                <span className="admin-payment-footer-count">
                    Showing {startItem} to {endItem} of {total} payments
                </span>
                {totalPages > 1 && (
                    <nav className="admin-payment-pagination" aria-label="Payment records pages">
                        <button
                            type="button"
                            className="admin-payment-page-btn"
                            disabled={currentPage <= 1}
                            onClick={() => onPageChange(currentPage - 1)}
                            aria-label="Previous page"
                        >
                            <ChevronLeft size={16} aria-hidden="true" />
                        </button>
                        {pageNumbers.map((pageNum, index) => (
                            <span className="admin-payment-page-group" key={pageNum}>
                                {index > 0 && pageNum - pageNumbers[index - 1] > 1 && (
                                    <span className="admin-payment-page-ellipsis" aria-hidden="true">…</span>
                                )}
                                <button
                                    type="button"
                                    className={`admin-payment-page-btn${pageNum === currentPage ? " is-active" : ""}`}
                                    aria-current={pageNum === currentPage ? "page" : undefined}
                                    onClick={() => onPageChange(pageNum)}
                                >
                                    {pageNum}
                                </button>
                            </span>
                        ))}
                        <button
                            type="button"
                            className="admin-payment-page-btn"
                            disabled={currentPage >= totalPages}
                            onClick={() => onPageChange(currentPage + 1)}
                            aria-label="Next page"
                        >
                            <ChevronRight size={16} aria-hidden="true" />
                        </button>
                    </nav>
                )}
            </footer>

            <PaymentDetails
                payment={selectedPayment}
                loading={detailLoading}
                error={detailError}
                onClose={onCloseDetails}
                onRefresh={onSelect}
                onRequestMarkCollected={onMarkCollected}
                onRequestIssueRefund={onIssueRefund}
            />
        </>
    );
}

export default function AdminPaymentReconciliation() {
    const [payments, setPayments] = useState([]);
    const [pagination, setPagination] = useState(null);
    const [selectedPayment, setSelectedPayment] = useState(null);
    const [detailLoading, setDetailLoading] = useState(false);
    const [detailError, setDetailError] = useState("");
    const [page, setPage] = useState(1);
    const [searchInput, setSearchInput] = useState("");
    const [search, setSearch] = useState("");
    const [methodFilter, setMethodFilter] = useState("");
    const [statusFilter, setStatusFilter] = useState("");
    const [reconciliationFilter, setReconciliationFilter] = useState("");
    const [filtersOpen, setFiltersOpen] = useState(false);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reloadKey, setReloadKey] = useState(0);
    const [recordCODOpen, setRecordCODOpen] = useState(false);
    const [codTarget, setCodTarget] = useState(null);
    const [codIdempotencyKey, setCodIdempotencyKey] = useState("");
    const [codBusy, setCodBusy] = useState(false);
    const [codError, setCodError] = useState("");
    const [refundTarget, setRefundTarget] = useState(null);
    const [refundBusy, setRefundBusy] = useState(false);
    const [refundError, setRefundError] = useState("");
    const actionLockRef = useRef(false);

    useEffect(() => {
        const normalizedSearch = searchInput.trim();
        if (normalizedSearch === search) return undefined;

        const debounceTimer = window.setTimeout(() => {
            setLoading(true);
            setPage(1);
            setSelectedPayment(null);
            setSearch(normalizedSearch);
        }, 300);

        return () => window.clearTimeout(debounceTimer);
    }, [search, searchInput]);

    useEffect(() => {
        const controller = new AbortController();
        const [statusType = "", status = ""] = statusFilter.split("|");
        getAdminPayments({
            page,
            pageSize: 10,
            search,
            paymentMethod: methodFilter,
            statusType,
            status,
            requiresReconciliation: reconciliationFilter,
            signal: controller.signal,
        })
            .then((response) => {
                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.payments)) {
                    throw new Error(response?.message || "Payment records could not be loaded.");
                }
                setPayments(response.payments);
                setPagination(response);
                setError("");
            })
            .catch((requestError) => {
                if (controller.signal.aborted) return;
                setError(requestError.response?.data?.message || requestError.message || "Payment records could not be loaded.");
                setPayments([]);
                setPagination(null);
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoading(false);
            });
        return () => controller.abort();
    }, [page, search, methodFilter, statusFilter, reconciliationFilter, reloadKey]);

    const viewPayment = async (orderId) => {
        setDetailLoading(true);
        setDetailError("");
        try {
            const response = await getAdminPayment(orderId);
            if (!response?.success || !response.payment) {
                throw new Error(response?.message || "Payment details could not be loaded.");
            }
            setSelectedPayment(response.payment);
        } catch (requestError) {
            setDetailError(requestError.response?.data?.message || requestError.message || "Payment details could not be loaded.");
        } finally {
            setDetailLoading(false);
        }
    };

    const openMarkCollected = (payment) => {
        setRecordCODOpen(false);
        setCodError("");
        setCodIdempotencyKey(createUuid());
        setCodTarget(payment);
    };

    const confirmMarkCollected = async () => {
        if (!codTarget || actionLockRef.current) return;
        actionLockRef.current = true;
        setCodBusy(true);
        setCodError("");
        try {
            const response = await recordAdminCODCollection(codTarget.id, codIdempotencyKey);
            if (!response?.success) {
                throw new Error(response?.message || "COD collection could not be recorded.");
            }
            notifySuccess(response.message || "COD collection verified and recorded.");
            if (selectedPayment?.id === codTarget.id && response.payment) {
                setSelectedPayment(response.payment);
            }
            setCodTarget(null);
            setCodIdempotencyKey("");
            setLoading(true);
            setReloadKey((value) => value + 1);
        } catch (requestError) {
            const message = requestError.response?.data?.message
                || requestError.message
                || "COD collection could not be recorded.";
            setCodError(message);
            notifyError(message);
        } finally {
            actionLockRef.current = false;
            setCodBusy(false);
        }
    };

    const openIssueRefund = (payment) => {
        setRefundError("");
        setRefundTarget(payment);
    };

    const confirmIssueRefund = async () => {
        const refundId = refundTarget?.pending_refund_id;
        if (!refundTarget || !refundId || actionLockRef.current) return;
        actionLockRef.current = true;
        setRefundBusy(true);
        setRefundError("");
        try {
            const response = await submitAdminRefund(refundId);
            if (!response?.success) {
                throw new Error(response?.message || "Refund could not be submitted.");
            }
            notifySuccess(response.message || "Refund submitted successfully.");
            const refreshedOrderId = refundTarget.id;
            setRefundTarget(null);
            setLoading(true);
            setReloadKey((value) => value + 1);
            if (selectedPayment?.id === refreshedOrderId) {
                await viewPayment(refreshedOrderId);
            }
        } catch (requestError) {
            const message = requestError.response?.data?.message
                || requestError.message
                || "Refund could not be submitted.";
            setRefundError(message);
            notifyError(message);
        } finally {
            actionLockRef.current = false;
            setRefundBusy(false);
        }
    };

    const applySearch = (event) => {
        event.preventDefault();
        const normalizedSearch = searchInput.trim();
        if (normalizedSearch !== search) {
            setLoading(true);
            setPage(1);
            setSelectedPayment(null);
            setSearch(normalizedSearch);
        }
    };

    const clearSearch = () => {
        setSearchInput("");
        if (search !== "") {
            setLoading(true);
            setPage(1);
            setSelectedPayment(null);
            setSearch("");
        }
    };

    const activeFilterCount = [methodFilter, statusFilter, reconciliationFilter].filter(Boolean).length;

    const resetFilters = () => {
        setLoading(true);
        setPage(1);
        setSelectedPayment(null);
        setSearchInput("");
        setSearch("");
        setMethodFilter("");
        setStatusFilter("");
        setReconciliationFilter("");
    };

    return (
        <section className="admin-payment-page" aria-labelledby="admin-payment-title">
            <header className="admin-payment-heading">
                <div>
                    <h2 id="admin-payment-title">Payment Management</h2>
                    <p>Track Razorpay transactions and Cash on Delivery collections.</p>
                </div>
                <button
                    type="button"
                    className="admin-payment-primary-btn"
                    onClick={() => setRecordCODOpen(true)}
                >
                    <Plus size={16} aria-hidden="true" />
                    <span>Record COD</span>
                </button>
            </header>

            <div className="admin-payment-toolbar">
                <form className="admin-payment-search-form" onSubmit={applySearch}>
                    <label className="admin-payment-search-label" htmlFor="admin-payment-search-input">
                        Search payments
                    </label>
                    <Search size={16} aria-hidden="true" />
                    <input
                        id="admin-payment-search-input"
                        type="search"
                        value={searchInput}
                        onChange={(event) => setSearchInput(event.target.value)}
                        placeholder="Search by payment ID, order ID, or customer..."
                        autoComplete="off"
                    />
                    {searchInput && (
                        <button
                            type="button"
                            className="admin-payment-search-clear"
                            onClick={clearSearch}
                            aria-label="Clear payment search"
                        >
                            <X size={15} aria-hidden="true" />
                        </button>
                    )}
                </form>
                <button
                    type="button"
                    className={`admin-payment-filter-toggle${filtersOpen || activeFilterCount > 0 ? " is-active" : ""}`}
                    aria-expanded={filtersOpen}
                    onClick={() => setFiltersOpen((open) => !open)}
                >
                    <Filter size={15} aria-hidden="true" />
                    <span>Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}</span>
                    <ChevronDown size={15} aria-hidden="true" />
                </button>
            </div>

            {filtersOpen && (
                <div className="admin-payment-filters-panel">
                    <label>
                        <span>Method</span>
                        <select
                            value={methodFilter}
                            onChange={(event) => {
                                setLoading(true);
                                setPage(1);
                                setSelectedPayment(null);
                                setMethodFilter(event.target.value);
                            }}
                        >
                            {METHOD_FILTERS.map(([value, label]) => (
                                <option key={value || "all"} value={value}>{label}</option>
                            ))}
                        </select>
                    </label>
                    <label>
                        <span>Lifecycle status</span>
                        <select
                            value={statusFilter}
                            onChange={(event) => {
                                setLoading(true);
                                setPage(1);
                                setSelectedPayment(null);
                                setStatusFilter(event.target.value);
                            }}
                        >
                            <option value="">All statuses</option>
                            {STATUS_FILTERS.map(([type, value, label]) => (
                                <option key={`${type}-${value}`} value={`${type}|${value}`}>{label}</option>
                            ))}
                        </select>
                    </label>
                    <label>
                        <span>Reconciliation</span>
                        <select
                            value={reconciliationFilter}
                            onChange={(event) => {
                                setLoading(true);
                                setPage(1);
                                setSelectedPayment(null);
                                setReconciliationFilter(event.target.value);
                            }}
                        >
                            <option value="">All records</option>
                            <option value="true">Requires review</option>
                            <option value="false">No reconciliation flag</option>
                        </select>
                    </label>
                    <button type="button" className="admin-payment-clear-btn" onClick={resetFilters}>
                        Reset
                    </button>
                </div>
            )}

            <PaymentReconciliationContent
                loading={loading}
                error={error}
                payments={payments}
                selectedPayment={selectedPayment}
                detailLoading={detailLoading}
                detailError={detailError}
                pagination={pagination}
                onRetry={() => { setLoading(true); setReloadKey((value) => value + 1); }}
                onSelect={viewPayment}
                onPageChange={(nextPage) => { setLoading(true); setSelectedPayment(null); setPage(nextPage); }}
                onCloseDetails={() => setSelectedPayment(null)}
                onMarkCollected={openMarkCollected}
                onIssueRefund={openIssueRefund}
            />

            {recordCODOpen && (
                <RecordCODModal
                    onClose={() => setRecordCODOpen(false)}
                    onSelectOrder={openMarkCollected}
                />
            )}

            {codTarget && (
                <ConfirmDialog
                    title="Mark COD order as collected?"
                    message={`Confirm that ${formatPaymentCurrency(codTarget.payable_total_inclusive, codTarget.currency)} in cash was collected for ${getPaymentOrderCode(codTarget)}. This records your Admin verification and updates payment status to Paid.`}
                    confirmLabel="Confirm Collected"
                    busyLabel="Recording…"
                    busy={codBusy}
                    error={codError}
                    onCancel={() => {
                        setCodTarget(null);
                        setCodIdempotencyKey("");
                        setCodError("");
                    }}
                    onConfirm={confirmMarkCollected}
                />
            )}

            {refundTarget && (
                refundTarget.pending_refund_id ? (
                    <ConfirmDialog
                        title="Issue Razorpay refund?"
                        message={`Submit the approved pending refund for ${getPaymentOrderCode(refundTarget)} (${formatPaymentCurrency(refundTarget.payable_total_inclusive, refundTarget.currency)}) to Razorpay Test Mode?`}
                        confirmLabel="Issue Refund"
                        busyLabel="Submitting…"
                        busy={refundBusy}
                        error={refundError}
                        onCancel={() => {
                            setRefundTarget(null);
                            setRefundError("");
                        }}
                        onConfirm={confirmIssueRefund}
                    />
                ) : (
                    <ConfirmDialog
                        title="Issue refund via Returns & Refunds"
                        message={`No approved pending Razorpay refund record exists yet for ${getPaymentOrderCode(refundTarget)}. Refunds are initiated from approved cancellation or return requests to preserve audit and inventory accuracy.`}
                        busy={false}
                        onCancel={() => setRefundTarget(null)}
                    >
                        <div className="admin-payment-dialog-link-wrap">
                            <Link className="admin-payment-dialog-link" to="/admin/returns-refunds">
                                Open Returns &amp; Refunds
                            </Link>
                        </div>
                    </ConfirmDialog>
                )
            )}
        </section>
    );
}
