import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, X } from "lucide-react";
import { Link, useParams } from "react-router-dom";

import {
    getAdminOrder,
    transitionAdminOrderStatus,
} from "../../../services/adminManagementService.js";
import { createCancellationIdempotencyKey } from "../../../utils/customerOrders.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import {
    formatOrderStatusLabel,
    getOrderStatusDotStyle,
    getOrderStatusTextStyle,
    getOrderTransitionActionLabel,
    getPaymentStatusDotStyle,
    getPaymentStatusTextStyle,
} from "../orderStatusBadge.js";
import "../../../components/admin/AdminManagement.css";
import "./AdminOrders.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

const formatMoney = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "—";
};

const formatDateTime = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "—" : date.toLocaleString("en-IN");
};

export default function AdminOrderDetails() {
    const { orderId } = useParams();
    const [order, setOrder] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [confirmTarget, setConfirmTarget] = useState(null);
    const [transitioning, setTransitioning] = useState(false);
    const [transitionError, setTransitionError] = useState("");
    const [reloadKey, setReloadKey] = useState(0);
    const transitionLock = useRef(false);

    useEffect(() => {
        let active = true;
        const load = async () => {
            try {
                const response = await getAdminOrder(orderId);
                if (!active) return;
                if (!response?.success || !response.order) {
                    throw new Error(response?.message || "Order could not be loaded.");
                }
                setOrder(response.order);
                setError("");
            } catch (requestError) {
                if (active) {
                    setError(
                        requestError.response?.data?.message
                        || requestError.message
                        || "Order could not be loaded.",
                    );
                }
            } finally {
                if (active) setLoading(false);
            }
        };
        load();
        return () => { active = false; };
    }, [orderId, reloadKey]);

    const handleRetry = () => {
        setLoading(true);
        setError("");
        setReloadKey((value) => value + 1);
    };

    const closeConfirm = useCallback(() => {
        if (transitionLock.current) return;
        setConfirmTarget(null);
        setTransitionError("");
    }, []);

    useEffect(() => {
        if (!confirmTarget) return undefined;
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !transitionLock.current) closeConfirm();
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => document.removeEventListener("keydown", handleKeyDown);
    }, [closeConfirm, confirmTarget]);

    const handleConfirmTransition = async () => {
        if (!order || !confirmTarget || transitionLock.current) return;
        transitionLock.current = true;
        setTransitioning(true);
        setTransitionError("");
        try {
            const response = await transitionAdminOrderStatus(order.id, {
                status: confirmTarget,
                idempotency_key: createCancellationIdempotencyKey(),
            });
            if (!response?.success || !response.order) {
                throw new Error(response?.message || "Order status could not be updated.");
            }
            setOrder(response.order);
            setConfirmTarget(null);
            notifySuccess(response.message || "Order status updated.");
        } catch (requestError) {
            const message = requestError.response?.data?.message
                || requestError.message
                || "Order status could not be updated.";
            setTransitionError(message);
            notifyError(message);
        } finally {
            transitionLock.current = false;
            setTransitioning(false);
        }
    };

    const allowedTransitions = Array.isArray(order?.allowed_transitions)
        ? order.allowed_transitions
        : [];
    const items = Array.isArray(order?.items) ? order.items : [];
    const history = Array.isArray(order?.status_history) ? order.status_history : [];

    return (
        <section className="admin-management-page">
            <Link className="admin-order-detail-back" to="/admin/orders">
                <ArrowLeft size={15} aria-hidden="true" />
                <span>Back to Orders</span>
            </Link>

            {loading ? (
                <div className="admin-management-state" role="status">Loading order details…</div>
            ) : error || !order ? (
                <div className="admin-management-state" role="alert">
                    <p>{error || "Order not found."}</p>
                    <button type="button" className="admin-management-secondary" onClick={handleRetry}>
                        Try again
                    </button>
                </div>
            ) : (
                <>
                    <header className="admin-management-heading">
                        <div>
                            <h2>Order {String(order.order_number || order.id).slice(0, 8).toUpperCase()}</h2>
                            <p>Placed {formatDateTime(order.created_at)} · {order.customer}</p>
                        </div>
                        <span
                            className="admin-order-status-badge"
                            style={getOrderStatusTextStyle(order.status)}
                        >
                            <span
                                className="admin-order-status-dot"
                                style={getOrderStatusDotStyle(order.status)}
                                aria-hidden="true"
                            />
                            {formatOrderStatusLabel(order.status)}
                        </span>
                    </header>

                    <div className="admin-order-detail-grid">
                        <div className="admin-order-detail-main">
                            <article className="admin-order-detail-card">
                                <h3>Items ({order.item_count})</h3>
                                <div className="admin-management-table-wrap">
                                    <table className="admin-management-table">
                                        <thead>
                                            <tr>
                                                <th scope="col">Product</th>
                                                <th scope="col">Qty</th>
                                                <th scope="col">Unit Price</th>
                                                <th scope="col">Line Total</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {items.map((item) => (
                                                <tr key={item.id}>
                                                    <td>{item.product}</td>
                                                    <td>{item.quantity}</td>
                                                    <td>{formatMoney(item.unit_price_inclusive)}</td>
                                                    <td>{formatMoney(item.line_total_inclusive)}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            </article>

                            <article className="admin-order-detail-card">
                                <h3>Delivery Address</h3>
                                <p>
                                    <strong>{order.customer}</strong>
                                    {order.customer_mobile ? ` · ${order.customer_mobile}` : ""}
                                    <br />
                                    {order.delivery_address_line_1}
                                    {order.delivery_address_line_2 ? `, ${order.delivery_address_line_2}` : ""}
                                    <br />
                                    {order.delivery_city}, {order.delivery_state} {order.delivery_postal_code}
                                    <br />
                                    {order.delivery_country}
                                </p>
                            </article>

                            <article className="admin-order-detail-card">
                                <h3>Order Status History</h3>
                                {history.length === 0 ? (
                                    <p>No status history recorded.</p>
                                ) : (
                                    <ol className="admin-order-detail-history">
                                        {history.map((entry) => (
                                            <li key={entry.id}>
                                                <strong>
                                                    {entry.previous_status
                                                        ? `${formatOrderStatusLabel(entry.previous_status)} → `
                                                        : ""}
                                                    {formatOrderStatusLabel(entry.new_status)}
                                                </strong>
                                                <time dateTime={entry.created_at}>
                                                    {formatDateTime(entry.created_at)} · {formatOrderStatusLabel(entry.actor_type)}
                                                </time>
                                                {entry.reason && <p>{entry.reason}</p>}
                                            </li>
                                        ))}
                                    </ol>
                                )}
                            </article>
                        </div>

                        <aside className="admin-order-detail-card">
                            <h3>Payment Summary</h3>
                            <div className="admin-order-detail-row">
                                <span>Payment method</span>
                                <strong>{formatOrderStatusLabel(order.payment_method)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Payment status</span>
                                <span
                                    className="admin-order-status-badge"
                                    style={getPaymentStatusTextStyle(order.payment_status)}
                                >
                                    <span
                                        className="admin-order-status-dot"
                                        style={getPaymentStatusDotStyle(order.payment_status)}
                                        aria-hidden="true"
                                    />
                                    {formatOrderStatusLabel(order.payment_status)}
                                </span>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Product subtotal</span>
                                <strong>{formatMoney(order.original_items_subtotal_inclusive)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Product discounts</span>
                                <strong>{Number(order.product_discount_inclusive) > 0 ? `−${formatMoney(order.product_discount_inclusive)}` : formatMoney(0)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Coupon discount{order.coupon_code ? ` (${order.coupon_code})` : ""}</span>
                                <strong>{Number(order.coupon_discount_inclusive) > 0 ? `−${formatMoney(order.coupon_discount_inclusive)}` : formatMoney(0)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Shipping (GST-inclusive)</span>
                                <strong>{formatMoney(order.shipping_amount_inclusive)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Final order amount</span>
                                <strong>{formatMoney(order.final_order_amount_inclusive)}</strong>
                            </div>
                            <div className="admin-order-detail-row">
                                <span>Wallet applied</span>
                                <strong>{Number(order.wallet_amount_inclusive) > 0 ? `−${formatMoney(order.wallet_amount_inclusive)}` : formatMoney(0)}</strong>
                            </div>
                            <div className="admin-order-detail-row is-total">
                                <span>{order.payment_method === "cod" ? "COD payable" : order.payment_method === "wallet" ? "Paid via Wallet" : "Razorpay amount"}</span>
                                <strong>{formatMoney(order.payable_total_inclusive)}</strong>
                            </div>

                            {allowedTransitions.length > 0 && (
                                <div className="admin-order-detail-actions">
                                    {allowedTransitions.map((targetStatus) => (
                                        <button
                                            key={targetStatus}
                                            type="button"
                                            className="admin-management-primary"
                                            disabled={transitioning}
                                            onClick={() => {
                                                setTransitionError("");
                                                setConfirmTarget(targetStatus);
                                            }}
                                        >
                                            {getOrderTransitionActionLabel(targetStatus)}
                                        </button>
                                    ))}
                                </div>
                            )}
                        </aside>
                    </div>
                </>
            )}

            {confirmTarget && order && (
                <div
                    className="admin-management-dialog-backdrop"
                    onMouseDown={(event) => {
                        if (event.target === event.currentTarget) closeConfirm();
                    }}
                >
                    <section
                        className="admin-management-dialog"
                        role="alertdialog"
                        aria-modal="true"
                        aria-labelledby="admin-order-detail-transition-title"
                    >
                        <button
                            type="button"
                            className="admin-management-dialog-close"
                            aria-label="Close"
                            disabled={transitioning}
                            onClick={closeConfirm}
                        >
                            <X size={18} aria-hidden="true" />
                        </button>
                        <h3 id="admin-order-detail-transition-title">
                            {getOrderTransitionActionLabel(confirmTarget)}?
                        </h3>
                        <p>
                            Update this order from{" "}
                            <strong>{formatOrderStatusLabel(order.status)}</strong> to{" "}
                            <strong>{formatOrderStatusLabel(confirmTarget)}</strong>?
                            This change is recorded in the order status history.
                        </p>
                        {transitionError && (
                            <p className="admin-management-error" role="alert">{transitionError}</p>
                        )}
                        <div className="admin-management-dialog-actions">
                            <button
                                type="button"
                                className="admin-management-secondary"
                                disabled={transitioning}
                                onClick={closeConfirm}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="admin-management-primary"
                                disabled={transitioning}
                                onClick={handleConfirmTransition}
                            >
                                {transitioning ? "Updating…" : "Confirm update"}
                            </button>
                        </div>
                    </section>
                </div>
            )}
        </section>
    );
}
