import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import LoadingSpinner from "../../components/common/LoadingSpinner";
import MainLayout from "../../components/layout/MainLayout";
import { getMyOrders } from "../../services/orderService.js";
import { orderErrorMessage, orderStatusLabel, paymentStatusLabel } from "../../utils/customerOrders.js";
import "./orders.css";

const dateFormatter = new Intl.DateTimeFormat("en-IN", {
    day: "numeric",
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

export function MyOrdersContent({ orders, loading, error, onRetry }) {
    if (loading) return <div className="customer-orders-loading"><LoadingSpinner message="Loading your orders…" /></div>;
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
    return (
        <div className="customer-orders-list">
            {orders.map((order) => (
                <article className="customer-order-card" key={order.id}>
                    <div className="customer-order-card-heading">
                        <div>
                            <p>Order number</p>
                            <h2>{order.order_number || `#${order.id}`}</h2>
                        </div>
                        <strong>{formatPrice(order.payable_total_inclusive)}</strong>
                    </div>
                    <div className="customer-order-card-meta">
                        <span>Placed {formatDate(order.created_at)}</span>
                        <span className="customer-order-status">{orderStatusLabel(order.status)}</span>
                        <span>Payment: {paymentStatusLabel(order.payment_status)}</span>
                    </div>
                    <Link className="customer-order-details-link" to={`/orders/${order.id}`}>
                        View order details
                    </Link>
                </article>
            ))}
        </div>
    );
}

export default function MyOrdersPage() {
    const [orders, setOrders] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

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
                <header className="customer-orders-heading">
                    <p className="customer-orders-eyebrow">MY ACCOUNT</p>
                    <h1>My Orders</h1>
                    <p>Review your purchases and their latest status.</p>
                </header>

                <MyOrdersContent orders={orders} loading={loading} error={error} onRetry={loadOrders} />
            </main>
        </MainLayout>
    );
}
