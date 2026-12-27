import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { resetPassword } from "../../../services/authService";
import AuthLayout from "../../../layouts/storefront/AuthLayout";
import PasswordField from "../../../components/common/PasswordField";
import Button from "../../../components/common/Button";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";

import "./PasswordReset.css";

function ResetPassword() {
    const location = useLocation();
    const navigate = useNavigate();
    const email = location.state?.email || "";
    const resetToken = location.state?.resetToken || "";
    const [formData, setFormData] = useState({ new_password: "", confirm_password: "" });
    const [errors, setErrors] = useState({});
    const [formError, setFormError] = useState("");
    const [loading, setLoading] = useState(false);

    const handleChange = (event) => {
        const { name, value } = event.target;
        setFormData((current) => ({ ...current, [name]: value }));
        setErrors((current) => ({ ...current, [name]: "" }));
        setFormError("");
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        setErrors({});
        setFormError("");

        if (!resetToken || !email) {
            setFormError("Verify a password reset code before setting a new password.");
            return;
        }
        if (formData.new_password.length < 8 || !(/[0-9]|[^A-Za-z0-9]/.test(formData.new_password))) {
            setErrors({ new_password: "Use at least 8 characters and include a number or symbol." });
            return;
        }
        if (formData.new_password !== formData.confirm_password) {
            setErrors({ confirm_password: "Passwords do not match." });
            return;
        }

        setLoading(true);
        try {
            const response = await resetPassword({
                email,
                reset_token: resetToken,
                ...formData,
            });
            setFormData({ new_password: "", confirm_password: "" });
            sessionStorage.removeItem("password_reset_email");
            sessionStorage.removeItem("password_reset_otp_requested_at");
            notifySuccess(response.message || "Password reset successfully. Please log in.", { position: "top-center" });
            navigate("/login", { replace: true });
        } catch (resetError) {
            const data = resetError.response?.data;
            if (data?.errors) {
                const validationErrors = {};
                Object.entries(data.errors).forEach(([field, messages]) => {
                    validationErrors[field] = Array.isArray(messages) ? messages.join(" ") : String(messages);
                });
                setErrors(validationErrors);
            } else {
                notifyError(data?.message || "Password reset failed. Please verify your code and try again.", { position: "top-center", className: "auth-monochrome-toast" });
            }
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout
            theme="monochrome"
            title="Set a New Password"
            subtitle="Choose a new password for your account."
        >
            {!resetToken || !email ? (
                <div className="password-reset-state">
                    <p className="form-error" role="alert">Your password reset authorization is missing or has expired. Verify a new code to continue.</p>
                    <Link to="/forgot-password">Start password reset</Link>
                </div>
            ) : (
                <form onSubmit={handleSubmit} noValidate>
                    {formError && <p className="form-error" role="alert">{formError}</p>}
                    <PasswordField
                        label="New Password"
                        name="new_password"
                        placeholder="Enter a new password"
                        value={formData.new_password}
                        onChange={handleChange}
                        error={errors.new_password}
                        required
                        autoComplete="new-password"
                    />
                    <PasswordField
                        label="Confirm New Password"
                        name="confirm_password"
                        placeholder="Confirm your new password"
                        value={formData.confirm_password}
                        onChange={handleChange}
                        error={errors.confirm_password}
                        required
                        autoComplete="new-password"
                    />
                    {!errors.new_password && <p className="password-reset-hint">At least 8 characters, with a number or symbol.</p>}
                    <Button type="submit" fullWidth loading={loading} disabled={loading}>
                        {loading ? "Updating password…" : "Reset password"}
                    </Button>
                </form>
            )}
        </AuthLayout>
    );
}

export default ResetPassword;
