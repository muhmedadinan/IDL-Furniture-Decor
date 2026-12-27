import { useCallback, useEffect, useState } from "react";
import MainLayout from "../../../layouts/storefront/MainLayout";
import Button from "../../../components/common/Button";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError } from "../../../utils/notifications.js";
import { INDIAN_STATES, isKnownIndianState } from "../../../utils/indianStates.js";
import { createAddress, deleteAddress, getAddresses, setDefaultAddress, updateAddress } from "../../../services/accountService";
import "../../profile/pages/account.css";

const blankAddress = { full_name: "", phone_number: "", address_type: "home", address_line_1: "", address_line_2: "", city: "", state: "", postal_code: "", country: "India" };
const fields = [["full_name", "Full name"], ["phone_number", "Phone number"], ["address_line_1", "Address line 1"], ["address_line_2", "Address line 2 (optional)"], ["city", "City"], ["state", "State"], ["postal_code", "Postal code"], ["country", "Country"]];

export default function Addresses() {
    const [addresses, setAddresses] = useState([]);
    const [form, setForm] = useState(null);
    const [editingId, setEditingId] = useState(null);
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const fetchAddresses = useCallback(async () => {
        try {
            const data = await getAddresses();
            return { addresses: data.addresses || [], error: "" };
        } catch (err) {
            return {
                addresses: null,
                error: err.response?.data?.message || "Could not load your addresses.",
            };
        }
    }, []);
    const refreshAddresses = useCallback(async () => {
        const result = await fetchAddresses();
        if (result.addresses !== null) setAddresses(result.addresses);
        if (result.error) setError(result.error);
        setLoading(false);
    }, [fetchAddresses]);
    useEffect(() => {
        let active = true;
        fetchAddresses().then((result) => {
            if (!active) return;
            if (result.addresses !== null) setAddresses(result.addresses);
            if (result.error) setError(result.error);
            setLoading(false);
        });
        return () => { active = false; };
    }, [fetchAddresses]);

    const startEdit = (address) => {
        setEditingId(address.id);
        setForm(Object.fromEntries(Object.keys(blankAddress).map((key) => [key, address[key] ?? ""])));
        setError(""); setNotice("");
    };
    const submit = async (event) => {
        event.preventDefault(); setSaving(true); setError(""); setNotice("");
        try {
            const result = editingId ? await updateAddress(editingId, form) : await createAddress(form);
            setNotice(result.message || "Address saved."); setForm(null); setEditingId(null); await refreshAddresses();
        } catch (err) {
            const errors = err.response?.data?.errors;
            if (errors) setError(Object.values(errors).flat()[0]);
            else notifyError(err.response?.data?.message || "Could not save this address.");
        } finally { setSaving(false); }
    };
    const action = async (callback, successText) => {
        setError(""); setNotice("");
        try { const result = await callback(); setNotice(result.message || successText); await refreshAddresses(); }
        catch (err) { notifyError(err.response?.data?.message || "That address action failed."); }
    };

    return <MainLayout><main className="account-page account-addresses-page">
        <div className="account-heading"><div><p className="account-eyebrow">MY ACCOUNT</p><h1>Saved addresses</h1><p>Manage the addresses you use for delivery.</p></div>{!form && <Button onClick={() => { setForm({ ...blankAddress }); setEditingId(null); setError(""); }}>Add address</Button>}</div>
        {error && <p className="account-alert" role="alert">{error}</p>}
        <FeedbackMessage
            type="success"
            message={notice}
            className="account-success"
            onDismiss={() => setNotice("")}
        />
        {form && <form className="account-card address-form" onSubmit={submit}><h2>{editingId ? "Edit address" : "New address"}</h2><div className="address-fields">{fields.map(([name, label]) => name === "state" ? (
            <label key={name}>
                {label}
                <select
                    name="state"
                    value={isKnownIndianState(form.state) ? form.state : ""}
                    onChange={(event) => setForm({ ...form, state: event.target.value })}
                    required
                >
                    <option value="">Select state or union territory…</option>
                    {INDIAN_STATES.map((item) => (
                        <option key={item.code} value={item.name}>
                            {item.name}
                        </option>
                    ))}
                </select>
                {form.state && !isKnownIndianState(form.state) && (
                    <small className="account-field-hint">
                        Current saved value &ldquo;{form.state}&rdquo; is invalid. Please select a valid state.
                    </small>
                )}
            </label>
        ) : <label key={name} className={name.startsWith("address_line") ? "address-field-wide" : ""}>{label}<input name={name} value={form[name]} onChange={(event) => setForm({ ...form, [name]: event.target.value })} required={name !== "address_line_2"} /></label>)}<label>Address type<select value={form.address_type} onChange={(event) => setForm({ ...form, address_type: event.target.value })}><option value="home">Home</option><option value="work">Work</option><option value="other">Other</option></select></label></div><div className="account-form-actions"><button className="account-button account-button-secondary" type="button" onClick={() => setForm(null)}>Cancel</button><Button type="submit" loading={saving} disabled={saving}>{saving ? "Saving…" : "Save address"}</Button></div></form>}
        {loading ? <p>Loading your addresses…</p> : addresses.length === 0 && !form ? <section className="account-card address-empty"><h2>No saved addresses yet</h2><p>Add an address to make delivery details easier to manage.</p><Button onClick={() => setForm({ ...blankAddress })}>Add your first address</Button></section> : <div className="address-list">{addresses.map((address) => <article className="account-card address-card" key={address.id}><div className="address-card-heading"><div><span className="address-type">{address.address_type}</span>{address.is_default && <span className="default-badge">Default</span>}</div><strong>{address.full_name}</strong></div><p>{address.address_line_1}{address.address_line_2 ? `, ${address.address_line_2}` : ""}<br />{address.city}, {address.state} {address.postal_code}<br />{address.country}</p><p>{address.phone_number}</p><div className="address-actions"><button type="button" onClick={() => startEdit(address)}>Edit</button>{!address.is_default && <button type="button" onClick={() => action(() => setDefaultAddress(address.id), "Default address updated.")}>Set as default</button>}<button type="button" className="address-delete" onClick={() => action(() => deleteAddress(address.id), "Address deleted.")}>Delete</button></div></article>)}</div>}
    </main></MainLayout>;
}
