import { useCallback, useEffect, useState } from "react";
import { X } from "lucide-react";
import AdminListPage from "../../../components/admin/AdminListPage.jsx";
import { createAdminCoupon, createAdminOffer, deleteAdminCoupon, deleteAdminOffer, getAdminCoupons, getAdminOffers, updateAdminCoupon, updateAdminOffer } from "../../../services/adminManagementService.js";
import {
    buildPromotionPayload,
    formatDateTimeLocalInput,
    formatPromotionCurrency,
    formatPromotionDateTime,
    renderOfferTargetsCell,
} from "./AdminPromotionPage.helpers.jsx";

const blankCoupon = { code: "", discount_type: "fixed", discount_value: "300.00", is_active: true, valid_from: "", valid_until: "" };
const blankOffer = { name: "", description: "", discount_type: "percentage", discount_value: "", eligible_product_ids: "", eligible_category_ids: "", starts_at: "", ends_at: "", is_active: true };

const PROMOTION_PRICING_GUIDANCE = "Only one best eligible active Offer applies; Offers do not stack. Product discount is applied before Offer discount. Coupon eligibility uses the post-Offer product subtotal. Shipping and Wallet are calculated separately by checkout.";

export default function AdminPromotionPage({ kind }) {
    const coupon = kind === "coupon";
    const title = coupon ? "Coupons Management" : "Offers Management";
    const noun = coupon ? "Coupons" : "Offers";
    const key = coupon ? "coupons" : "offers";
    const [editing, setEditing] = useState(undefined);
    const [deleting, setDeleting] = useState(null);
    const [form, setForm] = useState(coupon ? blankCoupon : blankOffer);
    const [error, setError] = useState("");
    const [pending, setPending] = useState(false);
    const [reload, setReload] = useState(0);
    const closeEditor = useCallback(() => {
        if (pending) return;
        setEditing(undefined);
        setError("");
        setForm(coupon ? { ...blankCoupon } : { ...blankOffer });
    }, [coupon, pending]);
    const closeDelete = useCallback(() => {
        if (pending) return;
        setDeleting(null);
        setError("");
    }, [pending]);
    useEffect(() => {
        if (editing === undefined && !deleting) return undefined;
        const handleKeyDown = (event) => {
            if (event.key !== "Escape" || pending) return;
            if (deleting) closeDelete();
            else closeEditor();
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => document.removeEventListener("keydown", handleKeyDown);
    }, [closeDelete, closeEditor, deleting, editing, pending]);
    const open = (row = null) => {
        setEditing(row);
        setError("");
        const safeProducts = Array.isArray(row?.eligible_product_ids)
            ? row.eligible_product_ids
            : Array.isArray(row?.eligible_products)
                ? row.eligible_products
                : [];
        const safeCategories = Array.isArray(row?.eligible_category_ids)
            ? row.eligible_category_ids
            : Array.isArray(row?.eligible_categories)
                ? row.eligible_categories
                : [];
        setForm(row ? (coupon
            ? {
                code: row.code ?? "",
                discount_type: row.discount_type ?? "fixed",
                discount_value: row.discount_value ?? "300.00",
                is_active: Boolean(row.is_active),
                valid_from: formatDateTimeLocalInput(row.valid_from),
                valid_until: formatDateTimeLocalInput(row.valid_until),
            }
            : {
                name: row.name ?? "",
                description: row.description ?? "",
                discount_type: row.discount_type ?? "percentage",
                discount_value: row.discount_value ?? "",
                eligible_product_ids: safeProducts.map((item) => typeof item === "object" && item !== null ? item.id : item).join(", "),
                eligible_category_ids: safeCategories.map((item) => typeof item === "object" && item !== null ? item.id : item).join(", "),
                starts_at: formatDateTimeLocalInput(row.starts_at),
                ends_at: formatDateTimeLocalInput(row.ends_at),
                is_active: Boolean(row.is_active),
            })
            : (coupon ? { ...blankCoupon } : { ...blankOffer }));
    };
    const field = (name, value) => setForm((old) => ({ ...old, [name]: value }));
    const save = async (event) => {
        event.preventDefault();
        if (pending) return;
        setPending(true);
        setError("");
        try {
            const payload = buildPromotionPayload({ coupon, form, editing });
            if (editing) await (coupon ? updateAdminCoupon : updateAdminOffer)(editing.id, payload);
            else await (coupon ? createAdminCoupon : createAdminOffer)(payload);
            setEditing(undefined);
            setError("");
            setForm(coupon ? { ...blankCoupon } : { ...blankOffer });
            setReload((value) => value + 1);
        } catch (requestError) {
            const errors = requestError?.response?.data?.errors;
            setError(
                errors
                    ? Object.values(errors).flat().join(" ")
                    : requestError?.response?.data?.message
                        || requestError?.message
                        || "The promotion could not be saved.",
            );
        } finally {
            setPending(false);
        }
    };
    const remove = async () => { if (pending || !deleting) return; setPending(true); setError(""); try { await (coupon ? deleteAdminCoupon : deleteAdminOffer)(deleting.id); setDeleting(null); setReload((value) => value + 1); } catch (requestError) { setError(requestError.response?.data?.message || "The promotion could not be deleted."); } finally { setPending(false); } };
    const rows = coupon ? {
        title, description: `Manage the approved ₹300 and 10% coupon offers. ${PROMOTION_PRICING_GUIDANCE}`, noun,
        load: getAdminCoupons, fields: { collection: key, columns: ["Coupon", "Type", "Discount", "Validity", "Status", "Actions"] },
        filters: [{ name: "status", label: "Status", options: [["active", "Active"], ["inactive", "Inactive"], ["scheduled", "Scheduled"], ["expired", "Expired"]] }],
        renderRow: (row) => <tr key={row.id}><td><strong>{row.code}</strong></td><td>{row.discount_type}</td><td>{row.discount_type === "fixed" ? `${formatPromotionCurrency("300.00")} off` : "10.00% off"}</td><td>{formatPromotionDateTime(row.valid_from, "Any start")} – {formatPromotionDateTime(row.valid_until, "No end")}</td><td><span className="admin-management-pill">{row.status}</span></td><td><div className="admin-management-actions"><button type="button" onClick={() => open(row)}>Edit</button><button type="button" onClick={() => { setError(""); setDeleting(row); }}>Delete</button></div></td></tr>,
    } : {
        title, description: `Manage product and category offers with explicit dates. ${PROMOTION_PRICING_GUIDANCE}`, noun,
        load: getAdminOffers, fields: { collection: key, columns: ["Offer", "Target", "Type", "Discount", "Dates", "Status", "Actions"] },
        filters: [{ name: "status", label: "Status", options: [["active", "Active"], ["inactive", "Inactive"], ["scheduled", "Scheduled"], ["expired", "Expired"]] }],
        renderRow: (row) => <tr key={row.id}><td><strong>{row.name}</strong></td><td>{renderOfferTargetsCell(row)}</td><td>{row.discount_type}</td><td>{row.discount_type === "fixed" ? formatPromotionCurrency(row.discount_value) : `${Number.isFinite(Number(row.discount_value)) ? Number(row.discount_value).toFixed(2) : "0.00"}%`}</td><td>{formatPromotionDateTime(row.starts_at)} – {formatPromotionDateTime(row.ends_at)}</td><td><span className="admin-management-pill">{row.status}</span></td><td><div className="admin-management-actions"><button type="button" onClick={() => open(row)}>Edit</button><button type="button" onClick={() => { setError(""); setDeleting(row); }}>Delete</button></div></td></tr>,
    };
    return <>
        <AdminListPage key={reload} {...rows} createLabel={`Create ${coupon ? "Coupon" : "Offer"}`} onCreate={() => open()} />
        {editing !== undefined && <div className="admin-management-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeEditor(); }}><section className="admin-management-dialog" role="dialog" aria-modal="true" aria-labelledby="promotion-form-title"><button type="button" className="admin-management-dialog-close" aria-label="Close" disabled={pending} onClick={closeEditor}><X size={18} aria-hidden="true" /></button><h3 id="promotion-form-title">{editing ? "Edit" : "Create"} {coupon ? "Coupon" : "Offer"}</h3><p className="admin-management-guidance">{PROMOTION_PRICING_GUIDANCE}</p><form className="admin-management-form" onSubmit={save}>
            {coupon ? <>
                <label>Coupon code<input value={form.code} onChange={(event) => field("code", event.target.value)} required maxLength={64} /></label>
                <label>Discount type<select value={form.discount_type} onChange={(event) => field("discount_type", event.target.value)}><option value="fixed">Flat ₹300</option><option value="percentage">10%</option></select></label>
                <label>Valid from<input type="datetime-local" value={form.valid_from} onChange={(event) => field("valid_from", event.target.value)} /></label>
                <label>Valid until<input type="datetime-local" value={form.valid_until} onChange={(event) => field("valid_until", event.target.value)} /></label>
                <label className="wide"><span><input type="checkbox" checked={form.is_active} onChange={(event) => field("is_active", event.target.checked)} /> Active</span></label>
            </> : <>
                <label>Offer name<input value={form.name} onChange={(event) => field("name", event.target.value)} required maxLength={120} /></label>
                <label>Discount type<select value={form.discount_type} onChange={(event) => field("discount_type", event.target.value)}><option value="percentage">Percentage</option><option value="fixed">Fixed amount</option></select></label>
                <label>Discount value<input type="number" min="0.01" max={form.discount_type === "percentage" ? "99" : undefined} step="0.01" value={form.discount_value} onChange={(event) => field("discount_value", event.target.value)} required /></label>
                <label>Start date<input type="datetime-local" value={form.starts_at} onChange={(event) => field("starts_at", event.target.value)} required /></label>
                <label>End date<input type="datetime-local" value={form.ends_at} onChange={(event) => field("ends_at", event.target.value)} required /></label>
                <label>Product IDs (comma separated)<input value={form.eligible_product_ids} onChange={(event) => field("eligible_product_ids", event.target.value)} /></label>
                <label>Category IDs (comma separated)<input value={form.eligible_category_ids} onChange={(event) => field("eligible_category_ids", event.target.value)} /></label>
                <label className="wide">Description<textarea value={form.description} onChange={(event) => field("description", event.target.value)} maxLength={2000} /></label>
                <label className="wide"><span><input type="checkbox" checked={form.is_active} onChange={(event) => field("is_active", event.target.checked)} /> Active</span></label>
            </>}
            {error && <p className="admin-management-error wide" role="alert">{error}</p>}
            <div className="admin-management-dialog-actions wide"><button type="button" className="admin-management-secondary" disabled={pending} onClick={closeEditor}>Cancel</button><button className="admin-management-primary" disabled={pending}>{pending ? "Saving…" : "Save changes"}</button></div>
        </form></section></div>}
        {deleting && <div className="admin-management-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeDelete(); }}><section className="admin-management-dialog" role="alertdialog" aria-modal="true" aria-labelledby="promotion-delete-title"><button type="button" className="admin-management-dialog-close" aria-label="Close" disabled={pending} onClick={closeDelete}><X size={18} aria-hidden="true" /></button><h3 id="promotion-delete-title">Delete {coupon ? deleting.code : deleting.name}?</h3><p>This promotion will be removed from the management list.</p>{error && <p className="admin-management-error" role="alert">{error}</p>}<div className="admin-management-dialog-actions"><button type="button" className="admin-management-secondary" disabled={pending} onClick={closeDelete}>Keep</button><button type="button" className="admin-management-primary" disabled={pending} onClick={remove}>{pending ? "Deleting…" : "Delete"}</button></div></section></div>}
    </>;
}
