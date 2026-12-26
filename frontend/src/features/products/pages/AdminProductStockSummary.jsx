import { Package } from "lucide-react";

function formatStockTotal(value) {
    if (!Number.isSafeInteger(value) || value < 0) return "Unavailable";
    return new Intl.NumberFormat("en-IN").format(value);
}

export default function AdminProductStockSummary({ totalStock, loading, error }) {
    const value = error ? "Unavailable" : formatStockTotal(totalStock);
    const description = error
        ? "Stock total could not be loaded."
        : loading
            ? "Updating stock total…"
            : "Units across all non-deleted products";

    return (
        <section
            className={`admin-products-stock-summary${error ? " has-error" : ""}`}
            aria-labelledby="admin-products-stock-summary-title"
            aria-busy={loading}
        >
            <div className="admin-products-stock-summary-copy">
                <span id="admin-products-stock-summary-title">Total Stock</span>
                <strong aria-live="polite">{loading && totalStock === null && !error ? "Loading…" : value}</strong>
                <small>{description}</small>
            </div>
            <span className="admin-products-stock-summary-icon" aria-hidden="true">
                <Package size={18} />
            </span>
        </section>
    );
}
