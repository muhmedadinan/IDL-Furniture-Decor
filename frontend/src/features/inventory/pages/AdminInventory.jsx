import { useState } from "react";
import AdminListPage from "../../../components/admin/AdminListPage.jsx";
import { adjustAdminStock, getAdminInventory } from "../../../services/adminManagementService.js";

export default function AdminInventory() {
    const [target, setTarget] = useState(null);
    const [delta, setDelta] = useState("");
    const [reason, setReason] = useState("");
    const [error, setError] = useState("");
    const [pending, setPending] = useState(false);
    const [reloadKey, setReloadKey] = useState(0);

    const submit = async (event) => {
        event.preventDefault();
        if (pending || !target) return;
        setPending(true);
        setError("");
        try {
            await adjustAdminStock({ product_id: target.id, delta: Number(delta), reason });
            setTarget(null);
            setDelta("");
            setReason("");
            setReloadKey((value) => value + 1);
        } catch (requestError) {
            setError(requestError.response?.data?.message || "Stock could not be adjusted.");
        } finally {
            setPending(false);
        }
    };

    const rows = {
        title: "Inventory Management",
        description: "Monitor sellable stock and record audited stock adjustments.",
        noun: "Inventory items",
        load: getAdminInventory,
        fields: {
            collection: "items",
            columns: ["Item / SKU", "Category", "Physical", "Available", "Status", "Actions"],
        },
        filters: [{
            name: "status",
            label: "Stock status",
            options: [["low_stock", "Low stock"], ["out_of_stock", "Out of stock"]],
        }],
        renderRow: (item) => (
            <tr key={item.id}>
                <td><strong>{item.name}</strong><br /><small>SKU: {item.sku}</small></td>
                <td>{item.category}</td>
                <td>{item.stock_quantity}</td>
                <td>{item.available_stock}</td>
                <td><span className="admin-management-pill">{item.status.replaceAll("_", " ")}</span></td>
                <td>
                    <div className="admin-management-actions">
                        <button type="button" onClick={() => { setTarget(item); setError(""); }}>Adjust stock</button>
                    </div>
                </td>
            </tr>
        ),
    };

    return (
        <>
            <AdminListPage
                key={reloadKey}
                {...rows}
            />
            {target && (
                <div className="admin-management-dialog-backdrop" onMouseDown={(event) => {
                    if (event.target === event.currentTarget && !pending) setTarget(null);
                }}>
                    <section className="admin-management-dialog" role="dialog" aria-modal="true" aria-labelledby="inventory-adjust-title">
                        <h3 id="inventory-adjust-title">Adjust {target.name}</h3>
                        <form onSubmit={submit} className="admin-management-form">
                            <label>
                                Stock change (positive to add, negative to remove)
                                <input type="number" step="1" value={delta} onChange={(event) => setDelta(event.target.value)} required />
                            </label>
                            <label className="wide">
                                Reason
                                <textarea value={reason} onChange={(event) => setReason(event.target.value)} required maxLength={500} />
                            </label>
                            {error && <p className="admin-management-error wide" role="alert">{error}</p>}
                            <div className="admin-management-dialog-actions wide">
                                <button type="button" className="admin-management-secondary" onClick={() => setTarget(null)} disabled={pending}>Cancel</button>
                                <button className="admin-management-primary" disabled={pending}>{pending ? "Saving…" : "Save adjustment"}</button>
                            </div>
                        </form>
                    </section>
                </div>
            )}
        </>
    );
}
