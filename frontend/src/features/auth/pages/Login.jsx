import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { authenticateWithGoogle, getGoogleAuthenticationErrorMessage, loginUser } from "../../../services/authService";
import { useAuth } from "../../../context/AuthContext";
import { getSafeLoginDestination } from "../../../utils/loginRedirect.js";

import AuthLayout from "../../../layouts/storefront/AuthLayout";
import InputField from "../../../components/common/InputField";
import PasswordField from "../../../components/common/PasswordField";
import Button from "../../../components/common/Button";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import { claimEffectNotification } from "../../../utils/notificationEffectGuard.js";
import GoogleIdentityButton from "../../../components/common/GoogleIdentityButton";

import "./Login.css";

const Login = () => {
    const navigate = useNavigate();
    const location = useLocation();

    // Get centralized login function from AuthContext
    const { login } = useAuth();
    const [sessionMessage] = useState(() => {
        const message = sessionStorage.getItem("auth_expired_message") || "";
        sessionStorage.removeItem("auth_expired_message");
        return message;
    });
    const sessionNotificationRef = useRef("");

    const [formData, setFormData] = useState({
        email: "",
        password: "",
    });

    const [errors, setErrors] = useState({});
    const [loading, setLoading] = useState(false);
    const [successMessage, setSuccessMessage] = useState(location.state?.successMessage || "");
    const [googleLoading, setGoogleLoading] = useState(false);
    const googleRequestRef = useRef(false);

    const handleGoogleCredential = async (credential) => {
        if (googleRequestRef.current) return;
        googleRequestRef.current = true;
        setGoogleLoading(true);
        try {
            const response = await authenticateWithGoogle(credential);
            if (response.requires_email_verification) {
                sessionStorage.setItem("registration_email", response.email);
                notifySuccess(response.message, { position: "top-center" });
                navigate("/verify-otp", { replace: true });
                return;
            }
            login(response.user, response.tokens);
            notifySuccess(response.message || "Welcome back.", { position: "top-center" });
            navigate(getSafeLoginDestination(location.state?.from), { replace: true });
        } catch (error) {
            notifyError(getGoogleAuthenticationErrorMessage(error, "Google sign-in failed. Please try again or use email and password."), { position: "top-center", className: "auth-monochrome-toast" });
        } finally {
            googleRequestRef.current = false;
            setGoogleLoading(false);
        }
    };

    // Handle input changes
    const handleChange = (e) => {
        const { name, value } = e.target;

        setFormData((prev) => ({
            ...prev,
            [name]: value,
        }));

        setErrors((prev) => ({
            ...prev,
            [name]: "",
        }));

    };

    // Basic frontend validation
    const validateForm = () => {
        const newErrors = {};

        if (!formData.email.trim()) {
            newErrors.email = "Email is required.";
        }

        if (!formData.password) {
            newErrors.password = "Password is required.";
        }

        setErrors(newErrors);

        return Object.keys(newErrors).length === 0;
    };

    // Handle customer login
    const handleSubmit = async (e) => {
        e.preventDefault();

        setSuccessMessage("");

        if (!validateForm()) {
            return;
        }

        setLoading(true);

        try {
            const response = await loginUser(formData);

            // Store user and tokens through AuthContext
            login(response.user, response.tokens);
            notifySuccess(response.message || "Welcome back.", { position: "top-center" });

            // Redirect after successful login
            navigate(getSafeLoginDestination(location.state?.from), { replace: true });

        } catch (error) {
            const responseData = error.response?.data;

            if (responseData?.errors) {
                const fieldErrors = responseData.errors;
                setErrors(fieldErrors);
                if (!fieldErrors.email && !fieldErrors.password) {
                    notifyError(responseData.message || "Login failed. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });
                }
            } else {
                notifyError(responseData?.message || "Login failed. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });
            }
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        if (claimEffectNotification(sessionNotificationRef, sessionMessage)) {
            notifyError(sessionMessage, { position: "top-center", className: "auth-monochrome-toast" });
        }
    }, [sessionMessage]);

    return (
        <AuthLayout
            theme="monochrome"
            variant="split"
            title="Welcome back"
            subtitle="Sign in to view saved rooms, track deliveries, and manage custom orders."
        >
            <div className="auth-google-section">
                <GoogleIdentityButton
                    onCredential={handleGoogleCredential}
                    onError={(message) => notifyError(message, { position: "top-center", className: "auth-monochrome-toast" })}
                    disabled={googleLoading}
                />
                <div className="auth-or-divider" aria-hidden="true">OR</div>
            </div>
            <form onSubmit={handleSubmit} noValidate>

                <FeedbackMessage
                    as="div"
                    type="success"
                    message={successMessage}
                    className="form-success"
                    onDismiss={() => setSuccessMessage("")}
                />

                <InputField
                    label="Email Address"
                    name="email"
                    type="email"
                    placeholder="meera@example.in"
                    value={formData.email}
                    onChange={handleChange}
                    error={errors.email}
                    required
                    autoComplete="email"
                />

                <PasswordField
                    label="Password"
                    labelAction={
                        <Link className="auth-forgot-link" to="/forgot-password">
                            Forgot password?
                        </Link>
                    }
                    name="password"
                    placeholder="Enter your password"
                    value={formData.password}
                    onChange={handleChange}
                    error={errors.password}
                    required
                    autoComplete="current-password"
                />

                <Button
                    type="submit"
                    fullWidth
                    loading={loading}
                    disabled={loading}
                >
                    {loading ? "Signing in..." : "Sign In"}
                </Button>

                <p className="register-link">
                    New to IDL?{" "}
                    <Link to="/register">
                        Create account
                    </Link>
                </p>

            </form>
        </AuthLayout>
    );
};

export default Login;
