import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, Download, ImageOff, Printer, RotateCcw } from "lucide-react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import LoadingSpinner from "../../../components/common/LoadingSpinner";
import MainLayout from "../../../layouts/storefront/MainLayout";
import ReturnRequestModal from "../../returns/components/ReturnRequestModal.jsx";
import {
    downloadCustomerOrderInvoicePdf,
    isOrderInvoiceEligible,
    printCustomerOrderInvoicePdf,
} from "../../../services/invoiceService.js";
import {
    getCustomerOrderReturns,
    returnStatusLabel,
} from "../../../services/returnService.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import {
    getOrderStatusDotStyle,
    getOrderStatusTextStyle,
    getPaymentStatusDotStyle,
    getPaymentStatusTextStyle,
} from "../orderStatusBadge.js";
import {
    canCustomerCancelOrder,
    createCancellationIdempotencyKey,
    CUSTOMER_CANCELLATION_REASONS,
    orderCancellationFeedback,
    orderErrorMessage,
    orderStatusLabel,
    paymentStatusLabel,
    sortOrderHistoryChronologically,
} from "../../../utils/customerOrders.js";
import {
    createCustomerRazorpayOrder,
    getCustomerOrder,
    getCustomerOrderHistory,
    requestCustomerOrderCancellation,
    verifyCustomerRazorpayPayment,
} from "../../../services/orderService.js";
import {
    createPaymentSessionGuard,
    buildRazorpayCheckoutOptions,
    loadRazorpayCheckoutSdk,
    refreshOrderAfterPaymentUncertainty,
    validateRazorpayCheckoutOrder,
    verifyRazorpayCallbackOnServer,
} from "../../../utils/razorpayCheckout.js";
import "./orders.css";

const dateTimeFormatter = new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
});
const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

const formatDateTime = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "Date unavailable" : dateTimeFormatter.format(date);
};
const formatPrice = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "Amount unavailable";
};

export function CustomerOrderCancellationDialog({ openerRef, error, pending, onClose, onSubmit, initialReason = CUSTOMER_CANCELLATION_REASONS[0] }) {
    const [reason, setReason] = useState(initialReason);
    const [explanation, setExplanation] = useState("");
    const dialogRef = useRef(null);
    const cancelRef = useRef(null);
    const stateRef = useRef({ pending, onClose });

    useEffect(() => { stateRef.current = { pending, onClose }; }, [pending, onClose]);
    useEffect(() => {
        const previous = document.activeElement;
        const opener = openerRef.current;
        cancelRef.current?.focus();
        const onKeyDown = (event) => {
            if (event.key === "Escape" && !stateRef.current.pending) {
                stateRef.current.onClose();
                return;
            }
            if (event.key !== "Tab") return;
            const controls = [...(dialogRef.current?.querySelectorAll("button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)") || [])];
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
        document.addEventListener("keydown", onKeyDown);
        return () => {
            document.removeEventListener("keydown", onKeyDown);
            const target = opener || previous;
            if (target?.isConnected) target.focus?.();
        };
    }, [openerRef]);

    const explanationIsMissing = reason === "Other" && !explanation.trim();
    return (
        <div
            className="customer-order-cancel-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !pending) onClose();
            }}
        >
            <section
                ref={dialogRef}
                className="customer-order-cancel-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="customer-order-cancel-title"
                aria-describedby="customer-order-cancel-description"
            >
                <h2 id="customer-order-cancel-title">Cancel this order?</h2>
                <p id="customer-order-cancel-description">This will request cancellation of the order. Any refund status will be shown from the backend response.</p>
                <form onSubmit={(event) => {
                    event.preventDefault();
                    onSubmit({ reason, explanation: explanation.trim() });
                }}>
                    <label>
                        Cancellation reason
                        <select value={reason} onChange={(event) => setReason(event.target.value)} disabled={pending} required>
                            {CUSTOMER_CANCELLATION_REASONS.map((choice) => <option key={choice} value={choice}>{choice}</option>)}
                        </select>
                    </label>
                    {reason === "Other" && (
                        <label>
                            Explanation
                            <textarea
                                value={explanation}
                                onChange={(event) => setExplanation(event.target.value)}
                                disabled={pending}
                                required
                                aria-describedby="customer-order-cancel-explanation-hint"
                            />
                            <small id="customer-order-cancel-explanation-hint">Please explain why you need to cancel.</small>
                        </label>
                    )}
                    {error && <p className="customer-order-cancel-error" role="alert">{error}</p>}
                    <div className="customer-order-cancel-actions">
                        <button ref={cancelRef} className="customer-order-cancel-secondary" type="button" onClick={onClose} disabled={pending}>Keep order</button>
                        <button className="customer-order-cancel-confirm" type="submit" disabled={pending || explanationIsMissing}>
                            {pending ? "Submitting…" : "Confirm cancellation"}
                        </button>
                    </div>
                </form>
            </section>
        </div>
    );
}

export default function OrderDetailsPage() {
    const { orderId } = useParams();
    const location = useLocation();
    const navigate = useNavigate();
    const [order, setOrder] = useState(null);
    const [history, setHistory] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [historyError, setHistoryError] = useState("");
    const [cancelDialogOpen, setCancelDialogOpen] = useState(false);
    const [cancellationError, setCancellationError] = useState("");
    const [cancellationPending, setCancellationPending] = useState(false);
    const [cancellationMessage, setCancellationMessage] = useState("");
    const [paymentBusy, setPaymentBusy] = useState(false);
    const [paymentNotice, setPaymentNotice] = useState(null);
    const [invoiceBusy, setInvoiceBusy] = useState("");
    const [returnDetails, setReturnDetails] = useState(null);
    const [returnModalOpen, setReturnModalOpen] = useState(false);
    const cancelButtonRef = useRef(null);
    const cancellationLock = useRef(false);
    const paymentLock = useRef(false);
    const autoPaymentStarted = useRef(false);

    const loadOrder = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            setOrder(await getCustomerOrder(orderId));
        } catch (requestError) {
            setError(orderErrorMessage(requestError, "This order could not be loaded."));
        } finally {
            setLoading(false);
        }
    }, [orderId]);

    const loadReturnDetails = useCallback(async () => {
        try {
            const response = await getCustomerOrderReturns(orderId);
            if (response?.success) {
                setReturnDetails({
                    eligibility: response.eligibility,
                    return_request: response.return_request,
                });
            }
        } catch {
            // Keep existing order return_summary if return details request fails.
        }
    }, [orderId]);

    const loadHistory = useCallback(async () => {
        setHistoryError("");
        try {
            setHistory(sortOrderHistoryChronologically(await getCustomerOrderHistory(orderId)));
        } catch (requestError) {
            setHistoryError(orderErrorMessage(requestError, "Order history could not be loaded."));
        }
    }, [orderId]);

    const fetchLatestOrder = useCallback(async () => {
        const latest = await getCustomerOrder(orderId);
        setOrder(latest);
        return latest;
    }, [orderId]);

    const startRazorpayPayment = useCallback(async () => {
        if (paymentLock.current || !order || order.payment_method !== "razorpay"
            || order.status !== "pending_payment") return;
        paymentLock.current = true;
        setPaymentBusy(true);
        setPaymentNotice(null);
        const finishSession = createPaymentSessionGuard();
        const release = () => {
            if (!finishSession()) return false;
            paymentLock.current = false;
            setPaymentBusy(false);
            return true;
        };
        const refreshAfterUncertainResult = async (message) => {
            const latest = await refreshOrderAfterPaymentUncertainty(fetchLatestOrder);
            if (latest) {
                setPaymentNotice({
                    tone: "neutral",
                    message: `${message} Current order status: ${orderStatusLabel(latest.status)}; payment: ${paymentStatusLabel(latest.payment_status)}.`,
                });
            } else {
                setPaymentNotice({ tone: "neutral", message: `${message} Check My Orders for the latest status.` });
            }
        };

        try {
            const checkout = validateRazorpayCheckoutOrder(await createCustomerRazorpayOrder(order.id));
            const Razorpay = await loadRazorpayCheckoutSdk();
            const onSuccess = async (paymentDetails) => {
                if (!finishSession()) return;
                try {
                    const verification = await verifyRazorpayCallbackOnServer({
                        orderId: order.id,
                        paymentDetails,
                        verify: verifyCustomerRazorpayPayment,
                        fetchOrder: () => getCustomerOrder(order.id),
                    });
                    if (!verification.verified) {
                        if (verification.order) setOrder(verification.order);
                        setPaymentNotice({
                            tone: "neutral",
                            message: `${orderErrorMessage(verification.error, "Payment verification could not be confirmed.")} ${verification.order
                                ? `Current order status: ${orderStatusLabel(verification.order.status)}; payment: ${paymentStatusLabel(verification.order.payment_status)}.`
                                : "Check My Orders for the latest status."}`,
                        });
                        return;
                    }
                    const { result } = verification;
                    setOrder(result.order);
                    if (result.disposition === "committed") {
                        setPaymentNotice({
                            tone: "success",
                            message: "Payment was verified by the server and your order is confirmed.",
                        });
                        await loadHistory();
                    } else if (result.disposition === "refund_required") {
                        setPaymentNotice({
                            tone: "neutral",
                            message: "Payment was recorded, but the order was not fulfilled. Compensation is pending; no refund completion is implied.",
                        });
                    } else {
                        setPaymentNotice({
                            tone: "neutral",
                            message: "Payment requires manual reconciliation. The order was not confirmed from the checkout callback.",
                        });
                    }
                } finally {
                    paymentLock.current = false;
                    setPaymentBusy(false);
                }
            };
            const onDismiss = async () => {
                if (!release()) return;
                await refreshAfterUncertainResult("Payment checkout was closed. No payment result is assumed.");
            };
            const onFailure = async () => {
                if (!release()) return;
                await refreshAfterUncertainResult("The provider reported a payment attempt failure.");
            };
            const checkoutWindow = new Razorpay(buildRazorpayCheckoutOptions(checkout, order, {
                onSuccess,
                onDismiss,
            }));
            checkoutWindow.on("payment.failed", onFailure);
            checkoutWindow.open();
        } catch (paymentError) {
            release();
            await refreshAfterUncertainResult(orderErrorMessage(
                paymentError,
                "Secure payment could not be started.",
            ));
        }
    }, [fetchLatestOrder, loadHistory, order]);

    useEffect(() => {
        let active = true;
        getCustomerOrder(orderId)
            .then((result) => { if (active) setOrder(result); })
            .catch((requestError) => {
                if (active) setError(orderErrorMessage(requestError, "This order could not be loaded."));
            })
            .finally(() => { if (active) setLoading(false); });
        getCustomerOrderHistory(orderId)
            .then((result) => {
                if (active) setHistory(sortOrderHistoryChronologically(result));
            })
            .catch((requestError) => {
                if (active) setHistoryError(orderErrorMessage(requestError, "Order history could not be loaded."));
            });
        getCustomerOrderReturns(orderId)
            .then((response) => {
                if (active && response?.success) {
                    setReturnDetails({
                        eligibility: response.eligibility,
                        return_request: response.return_request,
                    });
                }
            })
            .catch(() => { /* Keep order return_summary fallback. */ });
        return () => { active = false; };
    }, [orderId]);

    useEffect(() => {
        if (!order || !location.state?.startPayment || autoPaymentStarted.current) return;
        autoPaymentStarted.current = true;
        navigate(location.pathname, { replace: true, state: { orderCreated: true } });
        startRazorpayPayment();
    }, [location.pathname, location.state, navigate, order, startRazorpayPayment]);

    const closeCancelDialog = () => {
        if (cancellationPending) return;
        setCancelDialogOpen(false);
        setCancellationError("");
    };

    const submitCancellation = async ({ reason, explanation }) => {
        if (cancellationLock.current || !order || !canCustomerCancelOrder(order)) return;
        cancellationLock.current = true;
        setCancellationPending(true);
        setCancellationError("");
        try {
            const response = await requestCustomerOrderCancellation(order.id, {
                reason,
                ...(reason === "Other" ? { explanation } : {}),
                idempotency_key: createCancellationIdempotencyKey(),
            });
            if (!response?.success || !response.order) {
                throw new Error(response?.message || "The cancellation request was not confirmed.");
            }
            setOrder(response.order);
            setCancellationMessage(response.message || "Order cancelled successfully.");
            setCancelDialogOpen(false);
            notifySuccess(response.message || "Order cancelled successfully.");

            // Reload after provider submission so the displayed payment status reflects the latest backend value.
            try { setOrder(await getCustomerOrder(order.id)); } catch { /* Keep the confirmed cancellation response. */ }
            await loadHistory();
        } catch (requestError) {
            setCancellationError(orderErrorMessage(requestError, "The order could not be cancelled."));
        } finally {
            cancellationLock.current = false;
            setCancellationPending(false);
        }
    };

    const handlePrintInvoice = async () => {
        if (!order || invoiceBusy) return;
        setInvoiceBusy("print");
        try {
            await printCustomerOrderInvoicePdf(order.id);
        } catch (invoiceError) {
            notifyError(invoiceError?.message || "Invoice could not be opened for printing.");
        } finally {
            setInvoiceBusy("");
        }
    };

    const handleDownloadInvoice = async () => {
        if (!order || invoiceBusy) return;
        setInvoiceBusy("pdf");
        try {
            const filename = await downloadCustomerOrderInvoicePdf(order.id);
            notifySuccess(`Downloaded ${filename}`);
        } catch (invoiceError) {
            notifyError(invoiceError?.message || "Invoice PDF could not be downloaded.");
        } finally {
            setInvoiceBusy("");
        }
    };

    const items = Array.isArray(order?.items) ? order.items : [];
    const paymentMethodLabel = order?.payment_method === "cod"
        ? "Cash on Delivery"
        : order?.payment_method === "wallet"
            ? "Wallet"
            : "Razorpay";
    const originalSubtotal = order?.original_items_subtotal_inclusive ?? order?.items_subtotal_inclusive;
    const productDiscountValue = Number(order?.product_discount_inclusive ?? 0);
    const couponDiscountValue = Number(order?.coupon_discount_inclusive ?? 0);
    const walletAppliedValue = Number(order?.wallet_amount_inclusive ?? 0);
    const finalOrderAmount = order?.final_order_amount_inclusive ?? order?.payable_total_inclusive;
    const isSettledPayment = ["paid", "refund_pending", "partially_refunded", "refunded"].includes(order?.payment_status);
    const methodAmountLabel = order?.payment_method === "cod"
        ? (isSettledPayment ? "Paid on delivery (COD)" : "Payable on delivery (COD)")
        : order?.payment_method === "wallet"
            ? "Paid via Wallet"
            : (isSettledPayment ? "Paid via Razorpay" : "Payable via Razorpay");
    const successHeading = order?.status === "confirmed"
        ? "Order placed successfully"
        : order?.payment_method === "razorpay" && order?.status === "pending_payment"
            ? "Order created — Payment Pending"
            : "Order details";
    const isCreatedRoute = Boolean(location.state?.orderCreated);

    return (
        <MainLayout>
            <main className="customer-order-details-page" aria-busy={loading || cancellationPending}>
                <Link className="customer-order-back-link" to="/orders">← My Orders</Link>
                {loading ? (
                    <div className="customer-orders-loading"><LoadingSpinner message="Loading order details…" /></div>
                ) : error || !order ? (
                    <section className="customer-orders-message" role="alert">
                        <p>{error || "This order could not be found."}</p>
                        <button type="button" onClick={loadOrder}>Try again</button>
                    </section>
                ) : (
                    <>
                        <header className="customer-order-heading">
                            <div className="customer-order-heading-copy">
                                <p className="customer-order-eyebrow">ORDER {order.order_number || `#${order.id}`}</p>
                                <h1>{successHeading}</h1>
                                <p>Placed {formatDateTime(order.created_at)}</p>
                            </div>
                            <span
                                className="customer-order-state-badge"
                                style={getOrderStatusTextStyle(order.status)}
                            >
                                <span
                                    className="customer-order-status-dot"
                                    style={getOrderStatusDotStyle(order.status)}
                                    aria-hidden="true"
                                />
                                {orderStatusLabel(order.status)}
                            </span>
                        </header>
                        {isCreatedRoute && (
                            <section className="customer-order-success" role="status">
                                <div className="customer-order-success-header">
                                    {order.status === "confirmed" && (order.payment_method === "cod" || order.payment_status === "paid")
                                        ? <CheckCircle2 size={22} aria-hidden="true" />
                                        : <Clock size={22} aria-hidden="true" />}
                                    <div>
                                        <h2>{order.payment_method === "cod"
                                            ? "Your order is confirmed"
                                            : order.payment_status === "paid" && order.status === "confirmed"
                                                ? "Payment is confirmed"
                                                : order.payment_status === "refund_pending"
                                                    ? "Payment requires follow-up"
                                                    : order.status === "pending_payment"
                                                        ? "Payment is pending"
                                                        : "Order status updated"}</h2>
                                        <p>{order.payment_method === "cod"
                                            ? "Your COD order has been confirmed successfully."
                                            : order.payment_status === "paid" && order.status === "confirmed"
                                                ? "The server verified your payment and confirmed the order."
                                                : order.payment_status === "refund_pending"
                                                    ? "The order was not confirmed. Payment compensation is pending provider confirmation."
                                                    : order.status === "pending_payment"
                                                        ? "Your order awaits online payment. No payment success has been recorded yet."
                                                        : "The current order and payment status are shown below."}</p>
                                    </div>
                                </div>
                                <div className="customer-order-success-meta">
                                    <span>Order ID: <strong>{order.order_number || `#${order.id}`}</strong></span>
                                    <span>Placed: <strong>{formatDateTime(order.created_at)}</strong></span>
                                    <span>Payment: <strong>{paymentStatusLabel(order.payment_status)}</strong></span>
                                </div>
                            </section>
                        )}
                        {cancellationMessage && (
                            <section className="customer-order-cancellation-result" role="status">
                                <strong>{cancellationMessage}</strong>
                                <p>{orderCancellationFeedback(order)}</p>
                                {order.payment_method === "razorpay" && <p>Payment status: {paymentStatusLabel(order.payment_status)}</p>}
                            </section>
                        )}
                        <div className="customer-order-details-grid">
                            <div className="customer-order-details-main">
                                <section className="customer-order-card-section">
                                    <h2>Items</h2>
                                    {items.length === 0 ? <p>Item details are unavailable.</p> : items.map((item, index) => (
                                        <article className="customer-order-line-item" key={`${item.product_name_snapshot}-${index}`}>
                                            <div className="customer-order-line-item-media">
                                                {item.product_image ? (
                                                    <img src={item.product_image} alt={item.product_name_snapshot} />
                                                ) : (
                                                    <ImageOff size={20} aria-label="Product image unavailable" />
                                                )}
                                            </div>
                                            <div className="customer-order-line-item-copy">
                                                <h3>{item.product_name_snapshot}</h3>
                                                <p>Quantity: {item.quantity}</p>
                                                <p>{formatPrice(item.unit_price_inclusive)} each · GST-inclusive</p>
                                            </div>
                                            <strong>{formatPrice(item.line_total_inclusive)}</strong>
                                        </article>
                                    ))}
                                </section>

                                <section className="customer-order-card-section customer-order-address">
                                    <h2>Delivery address</h2>
                                    <strong>{order.customer_name_snapshot}</strong>
                                    {order.customer_mobile_snapshot && <p>{order.customer_mobile_snapshot}</p>}
                                    <p>
                                        {order.delivery_address_line_1_snapshot}
                                        {order.delivery_address_line_2_snapshot ? `, ${order.delivery_address_line_2_snapshot}` : ""}<br />
                                        {order.delivery_city_snapshot}, {order.delivery_state_snapshot} {order.delivery_postal_code_snapshot}<br />
                                        {order.delivery_country_snapshot}
                                    </p>
                                </section>

                                {(() => {
                                    const activeReturn = returnDetails?.return_request || order.return_summary?.request || null;
                                    const returnEligibility = returnDetails?.eligibility || order.return_summary || null;
                                    if (activeReturn) {
                                        return (
                                            <section className="customer-order-card-section customer-order-return-card">
                                                <div className="customer-order-return-head">
                                                    <h2>Return request</h2>
                                                    <span className="customer-order-return-badge">
                                                        {returnStatusLabel(activeReturn.status)}
                                                    </span>
                                                </div>
                                                <p>Requested: {formatDateTime(activeReturn.requested_at)}</p>
                                                {activeReturn.status === "approved" && Number(activeReturn.refund_amount ?? 0) <= 0 ? (
                                                    <p>Approved — no Wallet refund due.</p>
                                                ) : activeReturn.refund_amount && Number(activeReturn.refund_amount) > 0 ? (
                                                    <p>
                                                        Refund amount: <strong>{formatPrice(activeReturn.refund_amount)}</strong>
                                                        {activeReturn.wallet_credited ? " · Credited to Wallet" : " · Pending Wallet credit"}
                                                    </p>
                                                ) : null}
                                                {activeReturn.rejection_reason && (
                                                    <p>Rejection reason: {activeReturn.rejection_reason}</p>
                                                )}
                                                {Array.isArray(activeReturn.items) && activeReturn.items.length > 0 && (
                                                    <ul className="customer-order-return-items">
                                                        {activeReturn.items.map((rItem) => (
                                                            <li key={rItem.id}>
                                                                <strong>{rItem.product_name}</strong> — Requested: {rItem.requested_quantity}
                                                                {activeReturn.status !== "pending_review"
                                                                    ? ` · Accepted: ${rItem.accepted_quantity} · Rejected: ${rItem.rejected_quantity}`
                                                                    : ""}
                                                                <br />
                                                                <small>Reason: {rItem.reason}{rItem.explanation ? ` — ${rItem.explanation}` : ""}</small>
                                                            </li>
                                                        ))}
                                                    </ul>
                                                )}
                                            </section>
                                        );
                                    }
                                    if (returnEligibility?.deadline_at && order.status === "delivered") {
                                        return (
                                            <section className="customer-order-card-section customer-order-return-card">
                                                <h2>Return eligibility</h2>
                                                <p>
                                                    {returnEligibility.eligible
                                                        ? `Eligible for return until ${formatDateTime(returnEligibility.deadline_at)}.`
                                                        : (returnEligibility.reason || returnEligibility.ineligibility_reason || "Not eligible for return.")}
                                                </p>
                                            </section>
                                        );
                                    }
                                    return null;
                                })()}

                                <section className="customer-order-timeline">
                                    <h2>Order status history</h2>
                                    {historyError ? (
                                        <div className="customer-orders-message" role="alert"><p>{historyError}</p><button type="button" onClick={loadHistory}>Try again</button></div>
                                    ) : history.length === 0 ? <p>No status history is available.</p> : (
                                        <ol>
                                            {history.map((entry, index) => (
                                                <li key={`${entry.created_at}-${index}`}>
                                                    <strong>{entry.previous_status ? `${orderStatusLabel(entry.previous_status)} → ` : ""}{orderStatusLabel(entry.new_status)}</strong>
                                                    <time dateTime={entry.created_at}>{formatDateTime(entry.created_at)}</time>
                                                    {entry.reason && <p>{entry.reason}</p>}
                                                </li>
                                            ))}
                                        </ol>
                                    )}
                                </section>
                            </div>

                            <aside className="customer-order-summary" aria-label="Order payment summary">
                                <h2>Payment summary</h2>
                                <div className="customer-order-summary-meta">
                                    <div className="customer-order-summary-row">
                                        <span>Payment method</span>
                                        <strong>{paymentMethodLabel}</strong>
                                    </div>
                                    <div className="customer-order-summary-row">
                                        <span>Payment status</span>
                                        <span
                                            className="customer-order-payment-pill"
                                            style={getPaymentStatusTextStyle(order.payment_status)}
                                        >
                                            <span
                                                className="customer-order-status-dot"
                                                style={getPaymentStatusDotStyle(order.payment_status)}
                                                aria-hidden="true"
                                            />
                                            {paymentStatusLabel(order.payment_status)}
                                        </span>
                                    </div>
                                </div>
                                <div className="customer-order-summary-breakdown">
                                    <div className="customer-order-summary-row">
                                        <span>Product subtotal</span>
                                        <strong>{formatPrice(originalSubtotal)}</strong>
                                    </div>
                                    <div className={`customer-order-summary-row${productDiscountValue > 0 ? " is-discount" : ""}`}>
                                        <span>Product discounts</span>
                                        <strong>{productDiscountValue > 0 ? `−${formatPrice(productDiscountValue)}` : formatPrice(0)}</strong>
                                    </div>
                                    <div className={`customer-order-summary-row${couponDiscountValue > 0 ? " is-discount" : ""}`}>
                                        <span>
                                            Coupon discount
                                            {order.coupon_code_snapshot ? ` (${order.coupon_code_snapshot})` : ""}
                                        </span>
                                        <strong>{couponDiscountValue > 0 ? `−${formatPrice(couponDiscountValue)}` : formatPrice(0)}</strong>
                                    </div>
                                    <div className="customer-order-summary-row">
                                        <span>Shipping (GST-inclusive)</span>
                                        <strong>{formatPrice(order.shipping_amount_inclusive)}</strong>
                                    </div>
                                    <div className="customer-order-summary-row customer-order-final-amount">
                                        <span>Final order amount</span>
                                        <strong>{formatPrice(finalOrderAmount)}</strong>
                                    </div>
                                    <div className={`customer-order-summary-row${walletAppliedValue > 0 ? " is-discount" : ""}`}>
                                        <span>Wallet amount applied</span>
                                        <strong>{walletAppliedValue > 0 ? `−${formatPrice(walletAppliedValue)}` : formatPrice(0)}</strong>
                                    </div>
                                    <div className="customer-order-summary-row customer-order-total">
                                        <span>{methodAmountLabel}</span>
                                        <strong>{formatPrice(order.payable_total_inclusive)}</strong>
                                    </div>
                                </div>
                                {paymentNotice && (
                                    <p className={`customer-order-payment-notice is-${paymentNotice.tone}`} role="status">
                                        {paymentNotice.message}
                                    </p>
                                )}
                                {order.payment_method === "razorpay" && order.status === "pending_payment" && (
                                    <button
                                        className="customer-order-pay-button"
                                        type="button"
                                        onClick={startRazorpayPayment}
                                        disabled={paymentBusy}
                                    >
                                        {paymentBusy ? "Preparing secure payment…" : "Pay securely with Razorpay"}
                                    </button>
                                )}
                                {!(returnDetails?.return_request || order.return_summary?.request)
                                    && (returnDetails?.eligibility?.eligible ?? order.return_summary?.eligible) && (
                                    <button
                                        className="customer-order-invoice-btn is-full"
                                        type="button"
                                        onClick={() => setReturnModalOpen(true)}
                                    >
                                        <RotateCcw size={15} aria-hidden="true" />
                                        <span>Request Return</span>
                                    </button>
                                )}
                                {canCustomerCancelOrder(order) && (
                                    <button
                                        ref={cancelButtonRef}
                                        className="customer-order-cancel-button"
                                        type="button"
                                        onClick={() => {
                                            setCancellationError("");
                                            setCancelDialogOpen(true);
                                        }}
                                        disabled={cancellationPending}
                                    >
                                        Cancel order
                                    </button>
                                )}
                                {isOrderInvoiceEligible(order) && (
                                    <div className="customer-order-summary-invoice-actions">
                                        <button
                                            type="button"
                                            className="customer-order-invoice-btn is-full"
                                            onClick={handlePrintInvoice}
                                            disabled={Boolean(invoiceBusy)}
                                        >
                                            <Printer size={15} aria-hidden="true" />
                                            <span>{invoiceBusy === "print" ? "Preparing invoice…" : "Print Invoice"}</span>
                                        </button>
                                        <button
                                            type="button"
                                            className="customer-order-invoice-btn is-full"
                                            onClick={handleDownloadInvoice}
                                            disabled={Boolean(invoiceBusy)}
                                        >
                                            <Download size={15} aria-hidden="true" />
                                            <span>{invoiceBusy === "pdf" ? "Downloading PDF…" : "Download Invoice PDF"}</span>
                                        </button>
                                    </div>
                                )}
                                <div className="customer-order-nav-links">
                                    <Link className="customer-order-nav-primary" to="/shop">Continue Shopping</Link>
                                    <Link className="customer-order-nav-secondary" to="/orders">View Orders</Link>
                                </div>
                            </aside>
                        </div>
                    </>
                )}
            </main>
            {cancelDialogOpen && (
                <CustomerOrderCancellationDialog
                    openerRef={cancelButtonRef}
                    error={cancellationError}
                    pending={cancellationPending}
                    onClose={closeCancelDialog}
                    onSubmit={submitCancellation}
                />
            )}
            {returnModalOpen && order && (
                <ReturnRequestModal
                    order={order}
                    onClose={() => setReturnModalOpen(false)}
                    onSubmitted={async () => {
                        setReturnModalOpen(false);
                        await Promise.all([loadOrder(), loadReturnDetails()]);
                    }}
                />
            )}
        </MainLayout>
    );
}
