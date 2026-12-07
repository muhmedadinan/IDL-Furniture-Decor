import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useAuth } from "../../context/AuthContext";
import { loginAdmin } from "../../services/authService";
import AuthLayout from "../../components/layout/AuthLayout";
import Button from "../../components/common/Button";
import InputField from "../../components/common/InputField";
import PasswordField from "../../components/common/PasswordField";
import LoadingSpinner from "../../components/common/LoadingSpinner";

import "./AdminLogin.css";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function AdminLogin() {
    const navigate = useNavigate();
    const { login, isAuthenticated, loading: authLoading, user } = useAuth();
    const [formData, setFormData] = useState({ email: "", password: "" });
    const [errors, setErrors] = useState({});
    const [formError, setFormError] = useState("");
    const [loading, setLoading] = useState(false);
    const [sessionMessage] = useState(() => {
        const message = sessionStorage.getItem("auth_expired_message") || "";
        sessionStorage.removeItem("auth_expired_message");
        return message;
    });

    useEffect(() => {
        if (!authLoading && isAuthenticated && user?.role === "admin") {
            navigate("/admin/dashboard", { replace: true });
        }
    }, [authLoading, isAuthenticated, navigate, user?.role]);

    const handleChange = (event) => {
        const { name, value } = event.target;
        setFormData((current) => ({ ...current, [name]: value }));
        setErrors((current) => ({ ...current, [name]: "" }));
        setFormError("");
    };

    const validateForm = () => {
        const nextErrors = {};
        const email = formData.email.trim();

        if (!email) {
            nextErrors.email = "Email is required.";
        } else if (!EMAIL_PATTERN.test(email)) {
            nextErrors.email = "Enter a valid email address.";
        }

        if (!formData.password) {
            nextErrors.password = "Password is required.";
        }

        setErrors(nextErrors);
        return Object.keys(nextErrors).length === 0;
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (loading) return;

        setFormError("");
        if (!validateForm()) return;

        setLoading(true);
        try {
            const response = await loginAdmin(formData);

            if (
                !response?.success ||
                response.user?.role !== "admin" ||
                !response.tokens?.access ||
                !response.tokens?.refresh
            ) {
                setFormError(response?.message || "Unable to verify administrator access.");
                return;
            }

            login(response.user, response.tokens);
            navigate("/admin/dashboard", { replace: true });
        } catch (error) {
            const responseData = error.response?.data;

            if (responseData?.errors) {
                const fieldErrors = Object.fromEntries(
                    Object.entries(responseData.errors).map(([field, message]) => [
                        field,
                        Array.isArray(message) ? message[0] : message,
                    ]),
                );
                setErrors(fieldErrors);
            } else if (!error.response) {
                setFormError("Unable to connect. Check your connection and try again.");
            } else {
                setFormError(
                    responseData?.message ||
                    responseData?.detail ||
                    "Admin login failed. Please try again.",
                );
            }
        } finally {
            setLoading(false);
        }
    };

    if (authLoading || (isAuthenticated && user?.role === "admin")) {
        return <LoadingSpinner />;
    }

    return (
        <AuthLayout
            title="Administrator sign in"
            subtitle="Use your administrator account to continue."
        >
            <div className="admin-login-content">
                <p className="admin-login-label">ADMIN PORTAL</p>
                <form onSubmit={handleSubmit} noValidate>
                    {sessionMessage && (
                        <div className="admin-login-error" role="alert">
                            {sessionMessage}
                        </div>
                    )}
                    {formError && (
                        <div className="admin-login-error" role="alert">
                            {formError}
                        </div>
                    )}

                    <InputField
                        label="Email address"
                        name="email"
                        type="email"
                        placeholder="Enter your administrator email"
                        value={formData.email}
                        onChange={handleChange}
                        error={errors.email}
                        required
                        disabled={loading}
                        autoComplete="username"
                    />

                    <PasswordField
                        label="Password"
                        name="password"
                        placeholder="Enter your password"
                        value={formData.password}
                        onChange={handleChange}
                        error={errors.password}
                        required
                        disabled={loading}
                        autoComplete="current-password"
                    />

                    <Button
                        type="submit"
                        fullWidth
                        loading={loading}
                        disabled={loading}
                    >
                        {loading ? "Signing in…" : "Sign in to admin"}
                    </Button>
                </form>

                <p className="admin-login-customer-link">
                    Looking for customer login? <Link to="/login">Go to customer sign in</Link>
                </p>
            </div>
        </AuthLayout>
    );
}
