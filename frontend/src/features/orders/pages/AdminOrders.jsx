import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, MoreHorizontal, Search, X } from "lucide-react";
import { Link } from "react-router-dom";

import {
    getAdminOrders,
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

const STATUS_FILTER_OPTIONS = [
    ["pending_payment", "Pending payment"],
    ["confirmed", "Confirmed"],
    ["processing", "Processing"],
    ["shipped", "Shipped"],
    ["out_for_delivery", "Out for delivery"],
    ["delivered", "Delivered"],
    ["cancelled", "Cancelled"],
];

export default function AdminOrders() {
    const [orders, setOrders] = useState([]);
    const [queryInput, setQueryInput] = useState("");
    const [search, setSearch] = useState("");
    const [statusFilter, setStatusFilter] = useState("");
    const [page, setPage] = useState(1);
    const [pagination, setPagination] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reload, setReload] = useState(0);
    const [openMenuOrderId, setOpenMenuOrderId] = useState(null);
    const [confirmAction, setConfirmAction] = useState(null);
    const [transitioning, setTransitioning] = useState(false);
    const [transitionError, setTransitionError] = useState("");
    const transitionLock = useRef(false);

    useEffect(() => {
        const normalizedSearch = queryInput.trim();
        if (normalizedSearch === search) return undefined;

        const debounceTimer = window.setTimeout(() => {
            setLoading(true);
            setPage(1);
            setSearch(normalizedSearch);
        }, 300);

        return () => window.clearTimeout(debounceTimer);
    }, [queryInput, search]);

    useEffect(() => {
        const controller = new AbortController();
        getAdminOrders({
            page,
            pageSize: 10,
            search,
            signal: controller.signal,
            ...(statusFilter ? { status: statusFilter } : {}),
        })
            .then((response) => {
                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.orders)) {
                    throw new Error(response?.message || "Orders could not be loaded.");
                }
                setOrders(response.orders);
                setPagination(response);
                setError("");
            })
            .catch((requestError) => {
                if (!controller.signal.aborted) {
                    setError(
                        requestError.response?.data?.message
                        || requestError.message
                        || "Orders could not be loaded.",
                    );
                }
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoading(false);
            });
        return () => controller.abort();
    }, [page, reload, search, statusFilter]);

    useEffect(() => {
        if (openMenuOrderId === null) return undefined;
        const handlePointerDown = (event) => {
            if (!event.target.closest?.(".admin-order-menu-cell")) {
                setOpenMenuOrderId(null);
            }
        };
        const handleKeyDown = (event) => {
            if (event.key === "Escape") setOpenMenuOrderId(null);
        };
        document.addEventListener("mousedown", handlePointerDown);
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("mousedown", handlePointerDown);
            document.removeEventListener("keydown", handleKeyDown);
        };
    }, [openMenuOrderId]);

    const closeConfirmDialog = useCallback(() => {
        if (transitionLock.current) return;
        setConfirmAction(null);
        setTransitionError("");
    }, []);

    useEffect(() => {
        if (!confirmAction) return undefined;
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !transitionLock.current) closeConfirmDialog();
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => document.removeEventListener("keydown", handleKeyDown);
    }, [closeConfirmDialog, confirmAction]);

    const applySearch = (event) => {
        event.preventDefault();
        const normalizedSearch = queryInput.trim();
        if (normalizedSearch !== search) {
            setLoading(true);
            setPage(1);
            setSearch(normalizedSearch);
        }
    };

    const clearSearch = () => {
        setQueryInput("");
        if (search !== "") {
            setLoading(true);
            setPage(1);
            setSearch("");
        }
    };

    const requestStatusChange = (order, targetStatus) => {
        setOpenMenuOrderId(null);
        setTransitionError("");
        setConfirmAction({ order, targetStatus });
    };

    const confirmStatusChange = async () => {
        if (!confirmAction || transitionLock.current) return;
        const { order, targetStatus } = confirmAction;
        transitionLock.current = true;
        setTransitioning(true);
        setTransitionError("");
        try {
            const response = await transitionAdminOrderStatus(order.id, {
                status: targetStatus,
                idempotency_key: createCancellationIdempotencyKey(),
            });
            if (!response?.success || !response.order) {
                throw new Error(response?.message || "Order status could not be updated.");
            }
            setOrders((current) => current.map((row) => (
                row.id === response.order.id ? { ...row, ...response.order } : row
            )));
            setConfirmAction(null);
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

    return (
        <section className="admin-management-page" aria-labelledby="admin-orders-heading">
            <header className="admin-management-heading">
                <div>
                    <h2 id="admin-orders-heading">Orders Management</h2>
                    <p>Review confirmed customer orders and manage their fulfillment status.</p>
                </div>
            </header>

            <form className="admin-management-toolbar" onSubmit={applySearch}>
                <label className="admin-management-search">
                    <Search size={16} aria-hidden="true" />
                    <input
                        type="search"
                        aria-label="Search orders"
                        value={queryInput}
                        onChange={(event) => setQueryInput(event.target.value)}
                        placeholder="Search orders…"
                        autoComplete="off"
                    />
                    {queryInput && (
                        <button
                            type="button"
                            className="admin-management-search-clear"
                            onClick={clearSearch}
                            aria-label="Clear order search"
                        >
                            <X size={15} aria-hidden="true" />
                        </button>
                    )}
                </label>
                <label>
                    <span className="admin-sr-only">Order status</span>
                    <select
                        aria-label="Order status"
                        value={statusFilter}
                        onChange={(event) => {
                            setLoading(true);
                            setPage(1);
                            setStatusFilter(event.target.value);
                        }}
                    >
                        <option value="">All statuses</option>
                        {STATUS_FILTER_OPTIONS.map(([value, text]) => (
                            <option key={value} value={value}>{text}</option>
                        ))}
                    </select>
                </label>
                <button type="submit" className="admin-management-secondary">Search</button>
            </form>

            {loading ? (
                <div className="admin-management-state" role="status">Loading orders…</div>
            ) : error ? (
                <div className="admin-management-state" role="alert">
                    <p>{error}</p>
                    <button
                        type="button"
                        className="admin-management-secondary"
                        onClick={() => {
                            setLoading(true);
                            setReload((value) => value + 1);
                        }}
                    >
                        Try again
                    </button>
                </div>
            ) : orders.length === 0 ? (
                <div className="admin-management-state">
                    <strong>No orders found.</strong>
                    <p>Try another search or filter.</p>
                </div>
            ) : (
                <div className="admin-management-table-wrap">
                    <table className="admin-management-table">
                        <thead>
                            <tr>
                                <th scope="col">Order / Customer</th>
                                <th scope="col">Items</th>
                                <th scope="col">Total</th>
                                <th scope="col">Payment</th>
                                <th scope="col">Status</th>
                                <th scope="col">Placed</th>
                                <th scope="col" aria-label="Actions" />
                            </tr>
                        </thead>
                        <tbody>
                            {orders.map((order, index) => {
                                const isMenuOpen = openMenuOrderId === order.id;
                                const openUp = orders.length > 2 && index >= orders.length - 2;
                                const allowedTransitions = Array.isArray(order.allowed_transitions)
                                    ? order.allowed_transitions
                                    : [];
                                const firstItem = Array.isArray(order.items) && order.items.length > 0 ? order.items[0] : null;
                                const shortOrderId = String(order.order_number || "").slice(0, 8).toUpperCase() || `#${order.id}`;
                                const paymentLabel = order.payment_method === "cod" ? "Cash on Delivery" : formatOrderStatusLabel(order.payment_method);
                                return (
                                    <tr key={order.id}>
                                        <td>
                                            <div className="admin-order-cell-copy">
                                                <strong>{shortOrderId} · {order.customer}</strong>
                                                <small>
                                                    {firstItem ? firstItem.product : "Order item"}
                                                    {order.items?.length > 1 ? ` +${order.items.length - 1} more` : ""}
                                                    {` · ${paymentLabel}`}
                                                </small>
                                            </div>
                                        </td>
                                        <td className="admin-order-nowrap">
                                            {order.item_count} {order.item_count === 1 ? "item" : "items"}
                                        </td>
                                        <td className="admin-order-nowrap">{formatMoney(order.total)}</td>
                                        <td>
                                            <span className="admin-order-status-badge admin-order-payment-badge" style={getPaymentStatusTextStyle(order.payment_status)}>
                                                <span className="admin-order-status-dot" style={getPaymentStatusDotStyle(order.payment_status)} aria-hidden="true" />
                                                {formatOrderStatusLabel(order.payment_status)}
                                            </span>
                                        </td>
                                        <td>
                                            <span className="admin-order-status-badge" style={getOrderStatusTextStyle(order.status)}>
                                                <span className="admin-order-status-dot" style={getOrderStatusDotStyle(order.status)} aria-hidden="true" />
                                                {formatOrderStatusLabel(order.status)}
                                            </span>
                                        </td>
                                        <td className="admin-order-nowrap">{new Date(order.created_at).toLocaleDateString()}</td>
                                        <td className="admin-order-menu-cell">
                                            <button
                                                type="button"
                                                className="admin-order-menu-trigger"
                                                aria-label={`Actions for order ${shortOrderId}`}
                                                aria-haspopup="menu"
                                                aria-expanded={isMenuOpen}
                                                disabled={transitioning}
                                                onClick={() => setOpenMenuOrderId(isMenuOpen ? null : order.id)}
                                            >
                                                <MoreHorizontal size={17} aria-hidden="true" />
                                            </button>
                                            {isMenuOpen && (
                                                <div
                                                    className={`admin-order-menu-dropdown${openUp ? " is-open-up" : ""}`}
                                                    role="menu"
                                                >
                                                    <Link
                                                        className="admin-order-menu-item"
                                                        role="menuitem"
                                                        to={`/admin/orders/${encodeURIComponent(order.id)}`}
                                                        onClick={() => setOpenMenuOrderId(null)}
                                                    >
                                                        <Eye size={14} aria-hidden="true" />
                                                        <span>View Order</span>
                                                    </Link>
                                                    <div className="admin-order-menu-divider" />
                                                    {allowedTransitions.length > 0 ? (
                                                        allowedTransitions.map((targetStatus) => (
                                                            <button
                                                                key={targetStatus}
                                                                type="button"
                                                                role="menuitem"
                                                                className="admin-order-menu-item"
                                                                disabled={transitioning}
                                                                onClick={() => requestStatusChange(order, targetStatus)}
                                                            >
                                                                {getOrderTransitionActionLabel(targetStatus)}
                                                            </button>
                                                        ))
                                                    ) : (
                                                        <p className="admin-order-menu-empty">No further status actions</p>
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
            )}

            {!loading && !error && pagination && (
                <footer className="admin-management-pagination">
                    <span>Showing {orders.length} of {pagination.count} orders</span>
                    <div>
                        <button
                            type="button"
                            disabled={!pagination.previous}
                            onClick={() => {
                                setLoading(true);
                                setPage((value) => value - 1);
                            }}
                        >
                            Previous
                        </button>
                        <span>Page {pagination.page} of {pagination.total_pages}</span>
                        <button
                            type="button"
                            disabled={!pagination.next}
                            onClick={() => {
                                setLoading(true);
                                setPage((value) => value + 1);
                            }}
                        >
                            Next
                        </button>
                    </div>
                </footer>
            )}

            {confirmAction && (
                <div
                    className="admin-management-dialog-backdrop"
                    onMouseDown={(event) => {
                        if (event.target === event.currentTarget) closeConfirmDialog();
                    }}
                >
                    <section
                        className="admin-management-dialog"
                        role="alertdialog"
                        aria-modal="true"
                        aria-labelledby="admin-order-transition-title"
                    >
                        <button
                            type="button"
                            className="admin-management-dialog-close"
                            aria-label="Close"
                            disabled={transitioning}
                            onClick={closeConfirmDialog}
                        >
                            <X size={18} aria-hidden="true" />
                        </button>
                        <h3 id="admin-order-transition-title">
                            {getOrderTransitionActionLabel(confirmAction.targetStatus)}?
                        </h3>
                        <p>
                            Update order{" "}
                            <strong>{String(confirmAction.order.order_number || confirmAction.order.id).slice(0, 8).toUpperCase()}</strong>{" "}
                            from <strong>{formatOrderStatusLabel(confirmAction.order.status)}</strong> to{" "}
                            <strong>{formatOrderStatusLabel(confirmAction.targetStatus)}</strong>?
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
                                onClick={closeConfirmDialog}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="admin-management-primary"
                                disabled={transitioning}
                                onClick={confirmStatusChange}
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
