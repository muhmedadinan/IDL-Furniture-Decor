import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../../context/AuthContext";

import { authenticateWithGoogle, getGoogleAuthenticationErrorMessage, registerUser } from "../../../services/authService";

import AuthLayout from "../../../layouts/storefront/AuthLayout";
import InputField from "../../../components/common/InputField";
import PasswordField from "../../../components/common/PasswordField";
import Button from "../../../components/common/Button";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import GoogleIdentityButton from "../../../components/common/GoogleIdentityButton";


import "./Register.css";

function Register() {

    // Navigation hook: must be inside the component
    const navigate = useNavigate();
    const { login } = useAuth();

    // Registration form state
    const [formData, setFormData] = useState({
        full_name: "",
        email: "",
        password: "",
        confirm_password: "",
        accept_terms: false,
    });

    // Error and loading states
    const [errors, setErrors] = useState({});
    const [loading, setLoading] = useState(false);
    const registrationInProgress = useRef(false);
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
            notifySuccess(response.message || "Google sign-in successful.", { position: "top-center" });
            navigate("/", { replace: true });
        } catch (error) {
            notifyError(getGoogleAuthenticationErrorMessage(error, "Google registration failed. Please try again or register with email and password."), { position: "top-center", className: "auth-monochrome-toast" });
        } finally {
            googleRequestRef.current = false;
            setGoogleLoading(false);
        }
    };

    // Handle input changes
    const handleChange = (e) => {
        const { name, value, type, checked } = e.target;

        setFormData((prev) => ({
            ...prev,
            [name]: type === "checkbox" ? checked : value,
        }));

        setErrors((prev) => ({
            ...prev,
            [name]: "",
        }));
    };

    // Handle registration form submission
    const handleSubmit = async (e) => {
        e.preventDefault();
        if (registrationInProgress.current) return;

        registrationInProgress.current = true;
        setErrors({});

        setLoading(true);

        try {

            // Send registration data to Django backend
            const response = await registerUser(formData);
            if (!response.success || !response.email) {
                throw new Error("The registration response was incomplete.");
            }

            // Store registered email for OTP verification
            sessionStorage.setItem(
                "registration_email",
                response.email
            );

            notifySuccess(
                response.message ||
                "Registration successful. OTP sent to your email.",
                { position: "top-center" },
            );

            // Navigate to OTP verification page
            navigate("/verify-otp");

        } catch (error) {
            registrationInProgress.current = false;

            const responseData = error.response?.data;

            if (responseData?.errors) {

                const backendErrors = {};

                Object.entries(responseData.errors).forEach(
                    ([field, messages]) => {
                        backendErrors[field] = Array.isArray(messages)
                            ? messages.join(" ")
                            : String(messages);
                    }
                );

                setErrors(backendErrors);

            } else notifyError(responseData?.message || "Registration failed. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });

        } finally {
            setLoading(false);
        }

    }

    return (
        <AuthLayout
            theme="monochrome"
            variant="split"
            title="Create your account"
            subtitle="Save curated pieces, track deliveries, and manage custom orders."
        >
            <div className="auth-google-section">
                <GoogleIdentityButton
                    onCredential={handleGoogleCredential}
                    onError={(message) => notifyError(message, { position: "top-center", className: "auth-monochrome-toast" })}
                    disabled={googleLoading}
                />
                <div className="auth-or-divider" aria-hidden="true">OR</div>
            </div>
            <form onSubmit={handleSubmit}>
                {errors.general && (
                    <p className="form-error" role="alert">
                        {errors.general}
                    </p>
                )}

                <InputField
                    label="Full Name"
                    name="full_name"
                    type="text"
                    placeholder="Meera Krishnan"
                    value={formData.full_name}
                    onChange={handleChange}
                    error={errors.full_name}
                    required
                    autoComplete="name"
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
                    name="password"
                    placeholder="Minimum 8 characters"
                    value={formData.password}
                    onChange={handleChange}
                    error={errors.password}
                    required
                    autoComplete="new-password"
                />

                <PasswordField
                    label="Confirm Password"
                    name="confirm_password"
                    placeholder="Re-enter your password"
                    value={formData.confirm_password}
                    onChange={handleChange}
                    error={errors.confirm_password}
                    required
                    autoComplete="new-password"
                />

                <div className="terms-group">
                    <label className="terms-label">
                        <input
                            type="checkbox"
                            name="accept_terms"
                            checked={formData.accept_terms}
                            onChange={handleChange}
                            required
                        />
                        <span>
                            I agree to the Terms of Service and
                            Privacy Policy.
                        </span>
                    </label>
                    {errors.accept_terms && (
                        <p className="field-error" role="alert">
                            {errors.accept_terms}
                        </p>
                    )}
                </div>

                <Button
                    type="submit"
                    variant="primary"
                    fullWidth
                    loading={loading}
                    disabled={loading}
                >
                    {loading ? "Creating Account..." : "Create Account"}
                </Button>

                <p className="register-link">
                    Already have an account?{" "}
                    <Link to="/login">
                        Sign in
                    </Link>
                </p>
            </form>
        </AuthLayout>
    );
}

export default Register;
