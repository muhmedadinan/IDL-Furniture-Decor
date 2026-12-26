import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    Download,
    ImageOff,
    Plus,
    Printer,
    RotateCcw,
    Search,
    X,
} from "lucide-react";
import { Link } from "react-router-dom";

import LoadingSpinner from "../../../components/common/LoadingSpinner";
import MainLayout from "../../../layouts/storefront/MainLayout";
import ReturnRequestModal from "../../returns/components/ReturnRequestModal.jsx";
import {
    downloadCustomerOrderInvoicePdf,
    isOrderInvoiceEligible,
    printCustomerOrderInvoicePdf,
} from "../../../services/invoiceService.js";
import { getMyOrders } from "../../../services/orderService.js";
import { returnStatusLabel } from "../../../services/returnService.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import { orderErrorMessage, orderStatusLabel, paymentStatusLabel } from "../../../utils/customerOrders.js";
import "./orders.css";

const ORDERS_PER_PAGE = 10;

const IN_PROGRESS_STATUSES = new Set([
    "pending_payment",
    "confirmed",
    "processing",
    "shipped",
    "out_for_delivery",
]);

const dateFormatter = new Intl.DateTimeFormat("en-US", {
    day: "2-digit",
    month: "short",
    year: "numeric",
});

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatDate = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "Date unavailable" : dateFormatter.format(date);
};

const formatPrice = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "Amount unavailable";
};

const getPaymentMethodLabel = (method) => {
    if (method === "cod") return "Cash on Delivery";
    if (method === "wallet") return "IDL Wallet";
    if (method === "razorpay") return "Razorpay";
    return method ? String(method).replaceAll("_", " ") : "";
};

const getOrderTone = (status) => {
    if (status === "delivered") return "green";
    if (status === "shipped" || status === "out_for_delivery") return "blue";
    if (status === "cancelled" || status === "expired") return "gray";
    return "amber";
};

const getPaymentTone = (paymentStatus) => {
    if (paymentStatus === "paid") return "green";
    if (paymentStatus === "refunded" || paymentStatus === "partially_refunded" || paymentStatus === "refund_pending") return "blue";
    if (paymentStatus === "failed") return "red";
    return "amber";
};

const getPaymentBadgeText = (order) => {
    if (order?.payment_method === "cod" && order?.payment_status === "pending") {
        return "COD Pending";
    }
    return paymentStatusLabel(order?.payment_status);
};

const isReturnedOrRefunded = (order) => (
    Boolean(order?.return_summary?.request)
    || order?.status === "cancelled"
    || order?.status === "expired"
    || order?.payment_status === "refunded"
);

const matchesTab = (order, tab) => {
    if (tab === "in_progress") return IN_PROGRESS_STATUSES.has(order?.status);
    if (tab === "delivered") return order?.status === "delivered" && !isReturnedOrRefunded(order);
    if (tab === "returned") return isReturnedOrRefunded(order);
    return true;
};

const matchesSearch = (order, query) => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return true;
    const orderNumber = String(order?.order_number || "").toLowerCase();
    const orderId = String(order?.id || "").toLowerCase();
    if (orderNumber.includes(normalized) || orderId.includes(normalized)) return true;
    const items = Array.isArray(order?.items) ? order.items : [];
    return items.some((item) => (
        String(item?.product_name_snapshot || "").toLowerCase().includes(normalized)
    ));
};

const getItemsCount = (order) => {
    const items = Array.isArray(order?.items) ? order.items : [];
    if (!items.length) return 0;
    return items.reduce((total, item) => total + (Number(item?.quantity) || 1), 0);
};

const getItemsSummary = (order) => {
    const items = Array.isArray(order?.items) ? order.items : [];
    const methodLabel = getPaymentMethodLabel(order?.payment_method);
    if (!items.length) return methodLabel || "Order details available";
    const first = items[0]?.product_name_snapshot || "Order item";
    const itemSummary = items.length > 1 ? `${first} + ${items.length - 1} more` : first;
    return methodLabel ? `${itemSummary} · ${methodLabel}` : itemSummary;
};

const getDisplayAmount = (order) => (
    order?.final_order_amount_inclusive ?? order?.payable_total_inclusive
);

const getPageNumbers = (currentPage, totalPages) => {
    if (totalPages <= 7) {
        return Array.from({ length: totalPages }, (_, index) => index + 1);
    }
    const pages = new Set([1, totalPages, currentPage - 1, currentPage, currentPage + 1]);
    return [...pages]
        .filter((value) => value >= 1 && value <= totalPages)
        .sort((left, right) => left - right);
};

function OrderCard({
    order,
    expanded,
    onToggleExpand,
    invoiceMenuOpen,
    onToggleInvoiceMenu,
    onCloseInvoiceMenu,
    invoiceBusy,
    onPrintInvoice,
    onDownloadInvoice,
    onRequestReturn,
}) {
    const items = Array.isArray(order.items) ? order.items : [];
    const itemCount = getItemsCount(order);
    const hasInvoiceActions = isOrderInvoiceEligible(order) && (onPrintInvoice || onDownloadInvoice);
    const returnRequest = order.return_summary?.request;
    const isReturnCredited = returnRequest?.status === "approved" && returnRequest?.wallet_credited;
    const statusLabel = isReturnCredited
        ? "Wallet Credited"
        : returnRequest && returnRequest.status !== "rejected"
            ? returnStatusLabel(returnRequest.status)
            : orderStatusLabel(order.status);
    const statusTone = returnRequest && returnRequest.status !== "rejected"
        ? "blue"
        : getOrderTone(order.status);
    const paymentTone = getPaymentTone(order.payment_status);
    const paymentText = getPaymentBadgeText(order);
    const isInProgress = IN_PROGRESS_STATUSES.has(order.status);
    const isDeliveredClean = order.status === "delivered" && !isReturnedOrRefunded(order);

    return (
        <article className="customer-order-card">
            <div className="customer-order-card-top">
                <div className="customer-order-card-cols">
                    <div className="customer-order-col">
                        <span className="customer-order-col-label">ORDER ID</span>
                        <strong className="customer-order-col-value is-mono">
                            {order.order_number || `#${order.id}`}
                        </strong>
                    </div>
                    <div className="customer-order-col">
                        <span className="customer-order-col-label">ORDER PLACED</span>
                        <span className="customer-order-col-value">{formatDate(order.created_at)}</span>
                    </div>
                    {itemCount > 0 && (
                        <div className="customer-order-col">
                            <span className="customer-order-col-label">PRODUCTS</span>
                            <span className="customer-order-col-value">
                                {itemCount} {itemCount === 1 ? "Item" : "Items"}
                            </span>
                        </div>
                    )}
                    <div className="customer-order-col">
                        <span className="customer-order-col-label">TOTAL</span>
                        <strong className="customer-order-col-value is-total">
                            {formatPrice(getDisplayAmount(order))}
                        </strong>
                    </div>
                </div>

                <div className="customer-order-card-badges">
                    <div className="customer-order-badge-group">
                        <span className="customer-order-col-label">PAYMENT</span>
                        <span className={`customer-order-pill is-${paymentTone}`}>
                            <span className="customer-order-pill-dot" aria-hidden="true" />
                            <span>{paymentText}</span>
                        </span>
                    </div>
                    <div className="customer-order-badge-group">
                        <span className="customer-order-col-label">STATUS</span>
                        <span className={`customer-order-pill is-${statusTone}`}>
                            <span className="customer-order-pill-dot" aria-hidden="true" />
                            <span>{statusLabel}</span>
                        </span>
                    </div>
                </div>
            </div>

            <div className="customer-order-card-bottom">
                <p className="customer-order-item-summary">{getItemsSummary(order)}</p>

                <div className="customer-order-card-actions">
                    <div className="customer-order-view-group">
                        <Link className="customer-order-btn-primary" to={`/orders/${order.id}`}>
                            <span>View Order</span>
                        </Link>
                        {items.length > 0 && (
                            <button
                                type="button"
                                className={`customer-order-btn-primary is-caret${expanded ? " is-open" : ""}`}
                                aria-expanded={expanded}
                                aria-label={expanded ? "Hide order items" : "Show order items"}
                                onClick={onToggleExpand}
                            >
                                <ChevronDown size={15} aria-hidden="true" />
                            </button>
                        )}
                    </div>

                    {isInProgress && (
                        <Link className="customer-order-btn-secondary" to={`/orders/${order.id}`}>
                            Track
                        </Link>
                    )}

                    {isDeliveredClean && order.return_summary?.eligible && onRequestReturn ? (
                        <button
                            type="button"
                            className="customer-order-btn-secondary"
                            onClick={() => onRequestReturn(order)}
                        >
                            <RotateCcw size={13} aria-hidden="true" />
                            <span>Return</span>
                        </button>
                    ) : isDeliveredClean ? (
                        <Link className="customer-order-btn-secondary" to="/shop">
                            Buy Again
                        </Link>
                    ) : null}

                    {hasInvoiceActions && (
                        <div className="customer-order-invoice-menu-wrap">
                            <button
                                type="button"
                                className="customer-order-btn-secondary"
                                disabled={Boolean(invoiceBusy)}
                                aria-haspopup="menu"
                                aria-expanded={invoiceMenuOpen}
                                onClick={onToggleInvoiceMenu}
                            >
                                {invoiceBusy === "print"
                                    ? "Preparing…"
                                    : invoiceBusy === "pdf"
                                        ? "Downloading…"
                                        : "Invoice"}
                            </button>
                            {invoiceMenuOpen && (
                                <div className="customer-order-invoice-popover" role="menu">
                                    {onPrintInvoice && (
                                        <button
                                            type="button"
                                            role="menuitem"
                                            onClick={() => {
                                                onCloseInvoiceMenu();
                                                onPrintInvoice(order.id);
                                            }}
                                        >
                                            <Printer size={14} aria-hidden="true" />
                                            <span>Print Invoice</span>
                                        </button>
                                    )}
                                    {onDownloadInvoice && (
                                        <button
                                            type="button"
                                            role="menuitem"
                                            onClick={() => {
                                                onCloseInvoiceMenu();
                                                onDownloadInvoice(order.id);
                                            }}
                                        >
                                            <Download size={14} aria-hidden="true" />
                                            <span>Download PDF</span>
                                        </button>
                                    )}
                                </div>
                            )}
                        </div>
                    )}
                </div>
            </div>

            {expanded && items.length > 0 && (
                <div className="customer-order-card-expanded">
                    <ul>
                        {items.map((item) => (
                            <li key={item.id ?? item.product_name_snapshot}>
                                <span className="customer-order-mini-thumb">
                                    {item.product_image ? (
                                        <img src={item.product_image} alt={item.product_name_snapshot} loading="lazy" />
                                    ) : (
                                        <ImageOff size={15} aria-hidden="true" />
                                    )}
                                </span>
                                <span className="customer-order-mini-copy">
                                    <strong>{item.product_name_snapshot}</strong>
                                    <small>Qty {item.quantity}</small>
                                </span>
                                <strong className="customer-order-mini-price">
                                    {formatPrice(item.line_total_inclusive)}
                                </strong>
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </article>
    );
}

export function MyOrdersContent({
    orders = [],
    loading,
    error,
    onRetry,
    invoiceBusyMap = {},
    onPrintInvoice,
    onDownloadInvoice,
    onRequestReturn,
}) {
    const [activeTab, setActiveTab] = useState("all");
    const [searchQuery, setSearchQuery] = useState("");
    const [page, setPage] = useState(1);
    const [expandedIds, setExpandedIds] = useState(() => new Set());
    const [openInvoiceId, setOpenInvoiceId] = useState(null);
    const listContainerRef = useRef(null);

    useEffect(() => {
        if (openInvoiceId === null) return undefined;
        const handleClickOutside = (event) => {
            if (!event.target.closest?.(".customer-order-invoice-menu-wrap")) {
                setOpenInvoiceId(null);
            }
        };
        const handleKeyDown = (event) => {
            if (event.key === "Escape") setOpenInvoiceId(null);
        };
        document.addEventListener("mousedown", handleClickOutside);
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("mousedown", handleClickOutside);
            document.removeEventListener("keydown", handleKeyDown);
        };
    }, [openInvoiceId]);

    const tabCounts = useMemo(() => ({
        all: orders.length,
        in_progress: orders.filter((order) => matchesTab(order, "in_progress")).length,
        delivered: orders.filter((order) => matchesTab(order, "delivered")).length,
        returned: orders.filter((order) => matchesTab(order, "returned")).length,
    }), [orders]);

    const filteredOrders = useMemo(() => (
        orders.filter((order) => matchesTab(order, activeTab) && matchesSearch(order, searchQuery))
    ), [orders, activeTab, searchQuery]);

    const totalPages = Math.max(1, Math.ceil(filteredOrders.length / ORDERS_PER_PAGE));
    const safePage = Math.min(page, totalPages);
    const startIndex = (safePage - 1) * ORDERS_PER_PAGE;
    const pagedOrders = filteredOrders.slice(startIndex, startIndex + ORDERS_PER_PAGE);
    const rangeStart = filteredOrders.length ? startIndex + 1 : 0;
    const rangeEnd = Math.min(startIndex + ORDERS_PER_PAGE, filteredOrders.length);
    const pageNumbers = getPageNumbers(safePage, totalPages);

    const toggleExpand = (orderId) => {
        setExpandedIds((current) => {
            const next = new Set(current);
            if (next.has(orderId)) next.delete(orderId);
            else next.add(orderId);
            return next;
        });
    };

    if (loading) {
        return (
            <div className="customer-orders-loading">
                <LoadingSpinner message="Loading your orders…" />
            </div>
        );
    }

    if (error) {
        return (
            <section className="customer-orders-message" role="alert">
                <p>{error}</p>
                <button type="button" onClick={onRetry}>Try again</button>
            </section>
        );
    }

    if (!orders.length) {
        return (
            <section className="customer-orders-empty" role="status">
                <h2>No orders yet</h2>
                <p>Orders you place will appear here.</p>
                <Link to="/shop">Browse the collection</Link>
            </section>
        );
    }

    const tabs = [
        ["all", "All", tabCounts.all],
        ["in_progress", "In Progress", tabCounts.in_progress],
        ["delivered", "Delivered", tabCounts.delivered],
        ["returned", "Returned", tabCounts.returned],
    ];

    return (
        <div ref={listContainerRef}>
            <div className="customer-orders-toolbar">
                <div className="customer-orders-tabs" role="tablist" aria-label="Filter orders by status">
                    {tabs.map(([key, label, count]) => (
                        <button
                            key={key}
                            type="button"
                            role="tab"
                            aria-selected={activeTab === key}
                            className={`customer-orders-tab${activeTab === key ? " is-active" : ""}`}
                            onClick={() => {
                                setActiveTab(key);
                                setPage(1);
                                setOpenInvoiceId(null);
                            }}
                        >
                            {label} ({count})
                        </button>
                    ))}
                </div>

                <label className="customer-orders-search">
                    <Search size={15} aria-hidden="true" />
                    <input
                        type="search"
                        value={searchQuery}
                        onChange={(event) => {
                            setSearchQuery(event.target.value);
                            setPage(1);
                        }}
                        placeholder="Search order ID or item..."
                        aria-label="Search order ID or item"
                        autoComplete="off"
                    />
                    {searchQuery && (
                        <button
                            type="button"
                            className="customer-orders-search-clear"
                            aria-label="Clear order search"
                            onClick={() => {
                                setSearchQuery("");
                                setPage(1);
                            }}
                        >
                            <X size={14} aria-hidden="true" />
                        </button>
                    )}
                </label>
            </div>

            {!filteredOrders.length ? (
                <section className="customer-orders-empty" role="status">
                    <h2>No matching orders</h2>
                    <p>Try another filter tab or search term.</p>
                    <button
                        type="button"
                        className="customer-order-btn-secondary"
                        onClick={() => {
                            setActiveTab("all");
                            setSearchQuery("");
                            setPage(1);
                        }}
                    >
                        Reset filters
                    </button>
                </section>
            ) : (
                <>
                    <div className="customer-orders-list">
                        {pagedOrders.map((order) => (
                            <OrderCard
                                key={order.id}
                                order={order}
                                expanded={expandedIds.has(order.id)}
                                onToggleExpand={() => toggleExpand(order.id)}
                                invoiceMenuOpen={openInvoiceId === order.id}
                                onToggleInvoiceMenu={() => setOpenInvoiceId((current) => (
                                    current === order.id ? null : order.id
                                ))}
                                onCloseInvoiceMenu={() => setOpenInvoiceId(null)}
                                invoiceBusy={invoiceBusyMap[order.id]}
                                onPrintInvoice={onPrintInvoice}
                                onDownloadInvoice={onDownloadInvoice}
                                onRequestReturn={onRequestReturn}
                            />
                        ))}
                    </div>

                    <footer className="customer-orders-pagination">
                        <span className="customer-orders-pagination-count">
                            Showing {rangeStart}–{rangeEnd} of {filteredOrders.length} {filteredOrders.length === 1 ? "order" : "orders"}
                        </span>
                        {totalPages > 1 && (
                            <nav className="customer-orders-page-nav" aria-label="Order pages">
                                <button
                                    type="button"
                                    className="customer-orders-page-btn"
                                    disabled={safePage <= 1}
                                    onClick={() => setPage((value) => Math.max(1, value - 1))}
                                >
                                    <ChevronLeft size={14} aria-hidden="true" />
                                    <span>Prev</span>
                                </button>
                                {pageNumbers.map((pageNum, index) => (
                                    <span key={pageNum} className="customer-orders-page-group">
                                        {index > 0 && pageNum - pageNumbers[index - 1] > 1 && (
                                            <span className="customer-orders-page-ellipsis" aria-hidden="true">…</span>
                                        )}
                                        <button
                                            type="button"
                                            className={`customer-orders-page-num${pageNum === safePage ? " is-active" : ""}`}
                                            aria-current={pageNum === safePage ? "page" : undefined}
                                            onClick={() => setPage(pageNum)}
                                        >
                                            {pageNum}
                                        </button>
                                    </span>
                                ))}
                                <button
                                    type="button"
                                    className="customer-orders-page-btn"
                                    disabled={safePage >= totalPages}
                                    onClick={() => setPage((value) => Math.min(totalPages, value + 1))}
                                >
                                    <span>Next</span>
                                    <ChevronRight size={14} aria-hidden="true" />
                                </button>
                            </nav>
                        )}
                    </footer>
                </>
            )}
        </div>
    );
}

export default function MyOrdersPage() {
    const [orders, setOrders] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [invoiceBusyMap, setInvoiceBusyMap] = useState({});
    const [returnTargetOrder, setReturnTargetOrder] = useState(null);

    const handlePrintInvoice = useCallback(async (orderId) => {
        setInvoiceBusyMap((current) => ({ ...current, [orderId]: "print" }));
        try {
            await printCustomerOrderInvoicePdf(orderId);
        } catch (invoiceError) {
            notifyError(invoiceError?.message || "Invoice could not be opened for printing.");
        } finally {
            setInvoiceBusyMap((current) => {
                const next = { ...current };
                delete next[orderId];
                return next;
            });
        }
    }, []);

    const handleDownloadInvoice = useCallback(async (orderId) => {
        setInvoiceBusyMap((current) => ({ ...current, [orderId]: "pdf" }));
        try {
            const filename = await downloadCustomerOrderInvoicePdf(orderId);
            notifySuccess(`Downloaded ${filename}`);
        } catch (invoiceError) {
            notifyError(invoiceError?.message || "Invoice PDF could not be downloaded.");
        } finally {
            setInvoiceBusyMap((current) => {
                const next = { ...current };
                delete next[orderId];
                return next;
            });
        }
    }, []);

    const loadOrders = useCallback(async () => {
        setLoading(true);
        setError("");
        try {
            setOrders(await getMyOrders());
        } catch (requestError) {
            setError(orderErrorMessage(requestError, "Your orders could not be loaded."));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        let active = true;
        getMyOrders()
            .then((result) => { if (active) setOrders(result); })
            .catch((requestError) => {
                if (active) setError(orderErrorMessage(requestError, "Your orders could not be loaded."));
            })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, []);

    return (
        <MainLayout>
            <main className="customer-orders-page" aria-busy={loading}>
                <nav className="customer-orders-breadcrumb" aria-label="Breadcrumb">
                    <Link to="/">Storefront</Link>
                    <ChevronRight size={13} aria-hidden="true" />
                    <span aria-current="page">Orders</span>
                </nav>

                <header className="customer-orders-heading">
                    <div>
                        <h1>Your Orders</h1>
                        <p>Track deliveries, download GST invoices, and manage returns.</p>
                    </div>
                    <Link className="customer-orders-continue-btn" to="/shop">
                        <Plus size={15} aria-hidden="true" />
                        <span>Continue Shopping</span>
                    </Link>
                </header>

                <MyOrdersContent
                    orders={orders}
                    loading={loading}
                    error={error}
                    onRetry={loadOrders}
                    invoiceBusyMap={invoiceBusyMap}
                    onPrintInvoice={handlePrintInvoice}
                    onDownloadInvoice={handleDownloadInvoice}
                    onRequestReturn={setReturnTargetOrder}
                />
            </main>
            {returnTargetOrder && (
                <ReturnRequestModal
                    order={returnTargetOrder}
                    onClose={() => setReturnTargetOrder(null)}
                    onSubmitted={async () => {
                        setReturnTargetOrder(null);
                        await loadOrders();
                    }}
                />
            )}
        </MainLayout>
    );
}
