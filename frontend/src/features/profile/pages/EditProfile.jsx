import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import MainLayout from "../../../layouts/storefront/MainLayout";
import Button from "../../../components/common/Button";
import { getProfile, updateProfile } from "../../../services/accountService";
import { useAuth } from "../../../context/AuthContext";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import "./account.css";

export default function EditProfile() {
    const navigate = useNavigate();
    const { updateUser } = useAuth();
    const [fullName, setFullName] = useState("");
    const [email, setEmail] = useState("");
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState("");

    useEffect(() => {
        let active = true;
        getProfile().then(({ user }) => { if (active) { setFullName(user.full_name || ""); setEmail(user.email || ""); } })
            .catch((err) => { if (active) setError(err.response?.data?.message || "Could not load your profile."); })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, []);

    const submit = async (event) => {
        event.preventDefault(); setError("");
        if (fullName.trim().split(/\s+/).length < 2) { setError("Enter your first and last name."); return; }
        setSaving(true);
        try {
            const result = await updateProfile({ full_name: fullName.trim() });
            updateUser(result.user);
            notifySuccess(result.message || "Profile updated.");
            navigate("/profile", { replace: true });
        } catch (err) {
            const errors = err.response?.data?.errors;
            if (errors?.full_name) setError(errors.full_name[0]);
            else notifyError(err.response?.data?.message || "Could not update your profile.");
        } finally { setSaving(false); }
    };

    return <MainLayout><main className="account-page account-form-page">
        <Link className="account-back" to="/profile">← Back to profile</Link>
        <div className="account-heading"><div><p className="account-eyebrow">MY ACCOUNT</p><h1>Edit profile</h1><p>Update the name associated with your account.</p></div></div>
        {loading ? <p>Loading your profile…</p> : <form className="account-card account-form" onSubmit={submit}>
            {error && <p className="account-alert" role="alert">{error}</p>}
            <label htmlFor="full_name">Full name</label><input id="full_name" name="full_name" autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
            <label htmlFor="email">Email address</label><input id="email" value={email} disabled readOnly /><small>Email changes can be requested from account settings.</small>
            <div className="account-form-actions"><Link className="account-button account-button-secondary" to="/profile">Cancel</Link><Button type="submit" loading={saving} disabled={saving}>{saving ? "Saving…" : "Save changes"}</Button></div>
        </form>}
    </main></MainLayout>;
}
