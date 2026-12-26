import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { requestPasswordReset } from "../../../services/authService";
import AuthLayout from "../../../layouts/storefront/AuthLayout";
import InputField from "../../../components/common/InputField";
import Button from "../../../components/common/Button";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";

import "./PasswordReset.css";

function ForgotPassword() {
    const navigate = useNavigate();
    const [email, setEmail] = useState("");
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(false);

    const handleSubmit = async (event) => {
        event.preventDefault();
        setError("");

        const normalizedEmail = email.trim();
        if (!normalizedEmail) {
            setError("Email address is required.");
            return;
        }
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(normalizedEmail)) {
            setError("Enter a valid email address.");
            return;
        }

        setLoading(true);
        try {
            const response = await requestPasswordReset(normalizedEmail);
            sessionStorage.setItem("password_reset_email", normalizedEmail);
            sessionStorage.setItem("password_reset_otp_requested_at", String(Date.now()));
            notifySuccess(response.message || "If an eligible account exists, a reset code has been sent.", { position: "top-center" });
            navigate("/verify-reset-otp", { replace: true });
        } catch (requestError) {
            const data = requestError.response?.data;
            const emailError = data?.errors?.email;
            if (emailError) setError(Array.isArray(emailError) ? emailError[0] : emailError);
            else notifyError(data?.message || "We could not process your request. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout
            theme="monochrome"
            title="Forgot Password?"
            subtitle="Enter your account email and we’ll send a password reset code."
        >
            <form onSubmit={handleSubmit} noValidate>
                {error && <p className="form-error" role="alert">{error}</p>}
                <InputField
                    label="Email Address"
                    name="email"
                    type="email"
                    placeholder="Enter your email"
                    value={email}
                    onChange={(event) => {
                        setEmail(event.target.value);
                        setError("");
                    }}
                    error={error && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) ? error : ""}
                    required
                    autoComplete="email"
                />
                <Button type="submit" fullWidth loading={loading} disabled={loading}>
                    {loading ? "Sending code…" : "Send reset code"}
                </Button>
                <p className="password-reset-back"><Link to="/login">Back to login</Link></p>
            </form>
        </AuthLayout>
    );
}

export default ForgotPassword;
