import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { getAdminPayment, getAdminPayments, reconcileAdminRefund } from "../../services/adminPaymentService.js";
import { formatAdminOrderNumber, formatPaymentStatus, getPaymentViewState, getReconciliationReasons, getRefundReconciliationCandidate } from "../../utils/adminPayments.js";
import { notifyError, notifySuccess } from "../../utils/notifications.js";
import "./AdminPaymentReconciliation.css";

const STATUS_FILTERS = [
    ["payment", "pending", "Payment: Pending"], ["payment", "authorized", "Payment: Authorized"],
    ["payment", "paid", "Payment: Paid"], ["payment", "failed", "Payment: Failed"],
    ["payment", "refund_pending", "Payment: Refund pending"], ["payment", "partially_refunded", "Payment: Partially refunded"],
    ["payment", "refunded", "Payment: Refunded"],
    ["attempt", "pending", "Attempt: Pending"], ["attempt", "authorized", "Attempt: Authorized"],
    ["attempt", "failed", "Attempt: Failed"], ["attempt", "captured", "Attempt: Captured"],
    ["capture", "inventory_committed", "Capture: Inventory committed"],
    ["capture", "refund_pending", "Capture: Refund pending"],
    ["capture", "reconciliation_required", "Capture: Reconciliation required"],
    ["refund", "requested", "Refund: Requested"], ["refund", "processing", "Refund: Processing"],
    ["refund", "succeeded", "Refund: Succeeded"], ["refund", "failed", "Refund: Failed"],
    ["operation", "pending", "Provider operation: Pending"], ["operation", "submitting", "Provider operation: Submitting"],
    ["operation", "succeeded", "Provider operation: Succeeded"], ["operation", "unknown", "Provider operation: Unknown"],
    ["operation", "failed", "Provider operation: Failed"], ["operation", "reconciliation_required", "Provider operation: Reconciliation required"],
    ["webhook", "received", "Webhook: Received"], ["webhook", "processed", "Webhook: Processed"],
    ["webhook", "ignored", "Webhook: Ignored"], ["webhook", "failed", "Webhook: Failed"],
    ["webhook", "reconciliation_required", "Webhook: Reconciliation required"],
];

function formatDate(value) {
    if (!value) return "—";
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? "—" : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(parsed);
}

function Status({ children }) {
    return <span className="admin-payment-status">{formatPaymentStatus(children)}</span>;
}

function ReconciliationNotice({ payment }) {
    const reasons = getReconciliationReasons(payment);
    if (!payment?.requires_reconciliation || !reasons.length) return null;
    return <div className="admin-payment-warning" role="alert"><AlertTriangle size={18} aria-hidden="true" /><div><strong>Manual reconciliation required</strong><ul>{reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul></div></div>;
}

function LifecycleSection({ title, records = [], render }) {
    return <section className="admin-payment-lifecycle-section"><h4>{title}</h4>{!records.length ? <p className="admin-payment-muted">No records.</p> : <ul>{records.map((item) => <li key={item.id}>{render(item)}</li>)}</ul>}</section>;
}

function PaymentDetails({ payment, loading, error, onClose, onRefresh }) {
    const [confirmingRefund, setConfirmingRefund] = useState(false);
    const [reconciling, setReconciling] = useState(false);
    const [reconciliationError, setReconciliationError] = useState("");
    const actionButtonRef = useRef(null);
    const dialogRef = useRef(null);
    const cancelButtonRef = useRef(null);
    const requestInFlightRef = useRef(false);
    const reconciliationCandidate = getRefundReconciliationCandidate(payment);

    useEffect(() => {
        if (!confirmingRefund) return undefined;
        const returnFocus = actionButtonRef.current || document.activeElement;
        cancelButtonRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !requestInFlightRef.current) setConfirmingRefund(false);
            if (event.key === "Tab") {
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
            }
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            returnFocus?.focus?.();
        };
    }, [confirmingRefund]);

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
    return (
        <section className="admin-payment-detail" aria-labelledby="payment-detail-title">
            <div className="admin-payment-detail-heading"><div><p className="admin-payment-eyebrow">PAYMENT RECORD</p><h3 id="payment-detail-title">{formatAdminOrderNumber(payment.order_number)}</h3></div><button type="button" className="admin-payment-icon-button" onClick={onClose} aria-label="Close payment details"><X size={18} /></button></div>
            <ReconciliationNotice payment={payment} />
            <dl className="admin-payment-summary">
                <div><dt>Order status</dt><dd><Status>{payment.status}</Status></dd></div>
                <div><dt>Payment status</dt><dd><Status>{payment.payment_status}</Status></dd></div>
                <div><dt>Payment method</dt><dd>{formatPaymentStatus(payment.payment_method)}</dd></div>
                <div><dt>Amount</dt><dd>{payment.currency} {payment.payable_total_inclusive}</dd></div>
                <div><dt>Created</dt><dd>{formatDate(payment.created_at)}</dd></div>
            </dl>
            <LifecycleSection title="Payment attempts" records={payment.payment_attempts} render={(item) => <><strong>Attempt {item.attempt_number}</strong><span>{item.provider_order_id || "Provider order not assigned"}</span><span>{item.currency} {item.amount}</span><Status>{item.status}</Status><small>{formatDate(item.created_at)}</small></>} />
            <LifecycleSection title="Capture events" records={payment.payment_events} render={(item) => <><strong>{item.provider_capture_id}</strong><span>Event {item.provider_event_id}</span><span>{item.currency} {item.amount}</span><Status>{item.processing_status}</Status><small>{formatDate(item.captured_at)}</small></>} />
            <LifecycleSection title="Refunds" records={payment.refunds} render={(item) => <><strong>{item.provider_refund_id || "Provider refund not assigned"}</strong><span>Reason: {item.reason_code}</span><span>{item.currency} {item.amount}</span><Status>{item.status}</Status><small>{formatDate(item.created_at)}</small></>} />
            <LifecycleSection title="Provider operations" records={payment.provider_operations} render={(item) => <><strong>{formatPaymentStatus(item.operation_type)}</strong><span>{item.provider_reference_id || "Provider reference not assigned"}</span><Status>{item.status}</Status>{item.safe_error_code && <span>Code: {item.safe_error_code}</span>}<small>Attempts: {item.attempt_count} · {formatDate(item.updated_at)}</small></>} />
            <LifecycleSection title="Webhook events" records={payment.webhook_events} render={(item) => <><strong>{item.event_type}</strong><span>Event {item.provider_event_id}</span><span>{item.provider_payment_id || item.provider_refund_id || "No provider reference"}</span><Status>{item.status}</Status>{item.safe_error_code && <span>Code: {item.safe_error_code}</span>}<small>{formatDate(item.received_at)}</small></>} />
            {reconciliationCandidate && <div className="admin-payment-reconcile-action">
                <button ref={actionButtonRef} type="button" className="admin-payment-reconcile-button" onClick={() => { setReconciliationError(""); setConfirmingRefund(true); }} disabled={reconciling}>
                    Reconcile Refund
                </button>
                {reconciliationError && <p className="admin-payment-reconcile-error" role="alert">{reconciliationError}</p>}
                {confirmingRefund && <div className="admin-payment-confirm-backdrop" onMouseDown={(event) => {
                    if (event.target === event.currentTarget && !requestInFlightRef.current) setConfirmingRefund(false);
                }}>
                    <section ref={dialogRef} className="admin-payment-confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="admin-refund-confirm-title" aria-describedby="admin-refund-confirm-message">
                        <h3 id="admin-refund-confirm-title">Reconcile existing refund?</h3>
                        <p id="admin-refund-confirm-message">This will verify the existing provider refund and matching webhook event. It will not submit another refund or change order inventory.</p>
                        <div className="admin-payment-confirm-actions">
                            <button ref={cancelButtonRef} type="button" onClick={() => setConfirmingRefund(false)} disabled={reconciling}>Cancel</button>
                            <button type="button" className="is-primary" onClick={reconcileRefund} disabled={reconciling}>
                                {reconciling ? "Reconciling…" : "Confirm Reconciliation"}
                            </button>
                        </div>
                    </section>
                </div>}
            </div>}
        </section>
    );
}

export function PaymentReconciliationContent({ loading, error, payments = [], selectedPayment, detailLoading, detailError, pagination, onRetry, onSelect, onPageChange, onCloseDetails }) {
    const state = getPaymentViewState({ loading, error, payments });
    if (state === "loading") return <div className="admin-payment-state" role="status">Loading payment records…</div>;
    if (state === "error") return <div className="admin-payment-state admin-payment-error" role="alert"><p>{error}</p><button type="button" onClick={onRetry}>Try again</button></div>;
    if (state === "empty") return <div className="admin-payment-state"><strong>No payment records found.</strong><p>Try changing the filters or search term.</p></div>;
    return (
        <>
            <div className="admin-payment-table-wrap"><table className="admin-payment-table"><thead><tr><th>Order</th><th>Created</th><th>Order status</th><th>Payment status</th><th>Amount</th><th>Review</th><th><span className="admin-payment-visually-hidden">Actions</span></th></tr></thead><tbody>{payments.map((payment) => <tr key={payment.id}>
                <td><strong>{formatAdminOrderNumber(payment.order_number)}</strong></td><td>{formatDate(payment.created_at)}</td><td><Status>{payment.status}</Status></td><td><Status>{payment.payment_status}</Status></td><td>{payment.currency} {payment.payable_total_inclusive}</td><td>{payment.requires_reconciliation ? <span className="admin-payment-review">Manual review</span> : "—"}</td><td><button type="button" className="admin-payment-view-button" onClick={() => onSelect(payment.id)}>View details</button></td>
            </tr>)}</tbody></table></div>
            {pagination?.total_pages > 1 && <nav className="admin-payment-pagination" aria-label="Payment records pages"><button type="button" disabled={pagination.page <= 1} onClick={() => onPageChange(pagination.page - 1)}><ChevronLeft size={16} />Previous</button><span>Page {pagination.page} of {pagination.total_pages} · {pagination.count} records</span><button type="button" disabled={pagination.page >= pagination.total_pages} onClick={() => onPageChange(pagination.page + 1)}>Next<ChevronRight size={16} /></button></nav>}
            <PaymentDetails payment={selectedPayment} loading={detailLoading} error={detailError} onClose={onCloseDetails} onRefresh={onSelect} />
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
    const [orderNumberInput, setOrderNumberInput] = useState("");
    const [orderNumber, setOrderNumber] = useState("");
    const [statusFilter, setStatusFilter] = useState("");
    const [reconciliationFilter, setReconciliationFilter] = useState("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reloadKey, setReloadKey] = useState(0);

    useEffect(() => {
        let active = true;
        const [statusType = "", status = ""] = statusFilter.split("|");
        getAdminPayments({ page, orderNumber, statusType, status, requiresReconciliation: reconciliationFilter })
            .then((response) => {
                if (!active) return;
                if (!response?.success || !Array.isArray(response.payments)) throw new Error(response?.message || "Payment records could not be loaded.");
                setPayments(response.payments);
                setPagination(response);
                setSelectedPayment(null);
                setError("");
            })
            .catch((requestError) => {
                if (!active) return;
                setError(requestError.response?.data?.message || requestError.message || "Payment records could not be loaded.");
                setPayments([]);
                setPagination(null);
            })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, [page, orderNumber, statusFilter, reconciliationFilter, reloadKey]);

    const viewPayment = async (orderId) => {
        setDetailLoading(true);
        setDetailError("");
        try {
            const response = await getAdminPayment(orderId);
            if (!response?.success || !response.payment) throw new Error(response?.message || "Payment details could not be loaded.");
            setSelectedPayment(response.payment);
        } catch (requestError) { setDetailError(requestError.response?.data?.message || requestError.message || "Payment details could not be loaded."); }
        finally { setDetailLoading(false); }
    };

    const applyFilters = (event) => { event.preventDefault(); setLoading(true); setPage(1); setOrderNumber(orderNumberInput.trim()); setReloadKey((value) => value + 1); };

    return (
        <section className="admin-payment-page" aria-labelledby="admin-payment-title">
            <div className="admin-payment-heading"><div><p className="admin-payment-eyebrow">PAYMENT OPERATIONS</p><h2 id="admin-payment-title">Payment &amp; Reconciliation</h2><p>Review payment attempts, captures, refunds and provider events. Only explicitly eligible refund events can be reconciled here.</p></div></div>
            <form className="admin-payment-filters" onSubmit={applyFilters}>
                <label className="admin-payment-search"><span>Order number</span><div><Search size={17} aria-hidden="true" /><input value={orderNumberInput} onChange={(event) => setOrderNumberInput(event.target.value)} placeholder="Search exact order number" /></div></label>
                <label><span>Lifecycle status</span><select value={statusFilter} onChange={(event) => { setLoading(true); setPage(1); setStatusFilter(event.target.value); }}><option value="">All statuses</option>{STATUS_FILTERS.map(([type, value, label]) => <option key={type + "-" + value} value={type + "|" + value}>{label}</option>)}</select></label>
                <label><span>Reconciliation</span><select value={reconciliationFilter} onChange={(event) => { setLoading(true); setPage(1); setReconciliationFilter(event.target.value); }}><option value="">All records</option><option value="true">Requires review</option><option value="false">No reconciliation flag</option></select></label>
                <button type="submit" className="admin-payment-search-button">Search</button>
            </form>
            <PaymentReconciliationContent loading={loading} error={error} payments={payments} selectedPayment={selectedPayment} detailLoading={detailLoading} detailError={detailError} pagination={pagination} onRetry={() => { setLoading(true); setReloadKey((value) => value + 1); }} onSelect={viewPayment} onPageChange={(nextPage) => { setLoading(true); setPage(nextPage); }} onCloseDetails={() => setSelectedPayment(null)} />
        </section>
    );
}
