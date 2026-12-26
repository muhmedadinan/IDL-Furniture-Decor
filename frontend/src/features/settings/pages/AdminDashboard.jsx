import { useEffect, useState } from "react";
import { BarChart3, RotateCcw, TicketPercent, Wallet } from "lucide-react";
import { getAdminDashboard } from "../../../services/adminManagementService.js";
import "./AdminDashboard.css";

const today = new Date();
const defaultEnd = today.toISOString().slice(0, 10);
const defaultStart = new Date(today.getTime() - 29 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);

const formatMoney = (value) => `₹${Number(value || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const formatLabel = (value) => String(value || "—").replaceAll("_", " ");

export default function AdminDashboard() {
    const [startDate, setStartDate] = useState(defaultStart);
    const [endDate, setEndDate] = useState(defaultEnd);
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reloadKey, setReloadKey] = useState(0);

    useEffect(() => {
        let active = true;
        getAdminDashboard({ start_date: startDate, end_date: endDate })
            .then((response) => {
                if (!active) return;
                if (!response?.success) throw new Error(response?.message || "Dashboard data could not be loaded.");
                setData(response);
            })
            .catch((requestError) => {
                if (active) setError(requestError.response?.data?.message || requestError.message || "Dashboard data could not be loaded.");
            })
            .finally(() => {
                if (active) setLoading(false);
            });
        return () => { active = false; };
    }, [startDate, endDate, reloadKey]);

    const summary = data?.summary;
    const summaryCards = [
        { label: "Confirmed Revenue", value: formatMoney(summary?.confirmed_revenue), icon: Wallet, detail: "Within selected dates" },
        { label: "Confirmed Orders", value: summary?.confirmed_orders ?? 0, icon: BarChart3, detail: "Confirmed order count" },
        { label: "Catalog & Promotions", value: `${summary?.products ?? 0} / ${(summary?.active_offers ?? 0) + (summary?.active_coupons ?? 0)}`, icon: TicketPercent, detail: `${summary?.categories ?? 0} categories, ${summary?.active_offers ?? 0} offers, ${summary?.active_coupons ?? 0} coupons` },
        { label: "Inventory & Returns", value: `${summary?.low_stock_products ?? 0} / ${summary?.out_of_stock_products ?? 0}`, icon: RotateCcw, detail: `${summary?.open_refund_requests ?? 0} open refund requests` },
    ];

    return (
        <div className="admin-dashboard">
            <header className="admin-dashboard-header">
                <div><p className="admin-eyebrow">STORE OVERVIEW</p><h2>Admin dashboard</h2></div>
                <form className="admin-dashboard-date-filter" onSubmit={(event) => event.preventDefault()}>
                    <label>From<input type="date" value={startDate} onChange={(event) => { setLoading(true); setError(""); setStartDate(event.target.value); }} /></label>
                    <label>To<input type="date" value={endDate} onChange={(event) => { setLoading(true); setError(""); setEndDate(event.target.value); }} /></label>
                </form>
            </header>

            {loading ? <div className="admin-dashboard-state" role="status">Loading dashboard…</div>
                : error ? <div className="admin-dashboard-state" role="alert"><p>{error}</p><button type="button" onClick={() => { setLoading(true); setError(""); setReloadKey((value) => value + 1); }}>Try again</button></div>
                    : data ? <>
                        <section className="admin-summary-grid" aria-label="Dashboard summary">
                            {summaryCards.map(({ label, value, icon: Icon, detail }) => (
                                <article className="admin-summary-card" key={label}>
                                    <div className="admin-summary-card-top"><span>{label}</span><span className="admin-summary-icon"><Icon size={18} /></span></div>
                                    <strong>{value}</strong><small>{detail}</small>
                                </article>
                            ))}
                        </section>

                        <div className="admin-dashboard-lower-grid">
                            <section className="admin-panel">
                                <div className="admin-section-heading"><div><h3>Recent confirmed orders</h3><p>Latest confirmed and fulfilled orders</p></div></div>
                                {data.recent_orders?.length ? <div className="admin-dashboard-table-wrap"><table className="admin-dashboard-table"><thead><tr><th>Order</th><th>Customer</th><th>Products</th><th>Payment</th><th>Total</th><th>Status</th></tr></thead><tbody>{data.recent_orders.map((order) => <tr key={order.id}><td><strong>{order.order_number}</strong></td><td>{order.customer}</td><td>{order.products.join(", ")}</td><td>{formatLabel(order.payment_method)}</td><td>{formatMoney(order.total)}</td><td>{formatLabel(order.status)}</td></tr>)}</tbody></table></div> : <div className="admin-empty-state">No confirmed orders in this date range.</div>}
                            </section>

                            <section className="admin-panel">
                                <div className="admin-section-heading"><div><h3>Payment methods</h3><p>Confirmed tender revenue</p></div></div>
                                {data.payment_methods?.length ? data.payment_methods.map((method) => <div className="admin-dashboard-progress-row" key={method.method}><div><span>{formatLabel(method.method)}</span><strong>{formatMoney(method.revenue)}</strong></div><small>{Number(method.percentage).toFixed(2)}%</small></div>) : <div className="admin-empty-state">No confirmed payment revenue.</div>}
                            </section>

                            <section className="admin-panel">
                                <div className="admin-section-heading"><div><h3>Inventory alerts</h3><p>Available stock below 5 or at zero</p></div></div>
                                {data.inventory_alerts?.low_stock?.length || data.inventory_alerts?.out_of_stock?.length ? <>
                                    {data.inventory_alerts.out_of_stock.map((item) => <div className="admin-dashboard-alert" key={`out-${item.id}`}><strong>{item.name}</strong><span>Out of stock</span></div>)}
                                    {data.inventory_alerts.low_stock.map((item) => <div className="admin-dashboard-alert" key={`low-${item.id}`}><strong>{item.name}</strong><span>{item.available_stock} available</span></div>)}
                                </> : <div className="admin-empty-state">No inventory alerts.</div>}
                            </section>

                            <section className="admin-panel">
                                <div className="admin-section-heading"><div><h3>Active offers &amp; coupons</h3><p>Current promotions</p></div></div>
                                {[...(data.promotions?.offers || []), ...(data.promotions?.coupons || [])].length ? [...(data.promotions?.offers || []), ...(data.promotions?.coupons || [])].map((item) => <div className="admin-dashboard-alert" key={`${item.discount_type}-${item.id}`}><strong>{item.name}</strong><span>{item.discount_type === "fixed" ? formatMoney(item.discount_value) : `${item.discount_value}%`} · Active</span></div>) : <div className="admin-empty-state">No active promotions.</div>}
                            </section>

                            <section className="admin-panel admin-dashboard-wide-panel">
                                <div className="admin-section-heading"><div><h3>Returns &amp; wallet refunds</h3><p>Recent return requests</p></div></div>
                                {data.refund_requests?.length ? <div className="admin-dashboard-table-wrap"><table className="admin-dashboard-table"><thead><tr><th>Request</th><th>Customer</th><th>Amount</th><th>Return status</th><th>Wallet refund</th></tr></thead><tbody>{data.refund_requests.map((item) => <tr key={item.id}><td>#{item.id}</td><td>{item.customer}</td><td>{formatMoney(item.amount)}</td><td>{formatLabel(item.status)}</td><td>{formatLabel(item.wallet_status)}</td></tr>)}</tbody></table></div> : <div className="admin-empty-state">No recent return requests.</div>}
                            </section>
                        </div>
                    </> : null}
        </div>
    );
}
