import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { registerUser } from "../../services/authService";

import AuthLayout from "../../components/layout/AuthLayout";
import InputField from "../../components/common/InputField";
import PasswordField from "../../components/common/PasswordField";
import Button from "../../components/common/Button";


import "./Register.css";

function Register() {

    // Navigation hook: must be inside the component
    const navigate = useNavigate();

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
    const [successMessage, setSuccessMessage] = useState("");
    const registrationInProgress = useRef(false);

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
        setSuccessMessage("");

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

            setSuccessMessage(
                response.message ||
                "Registration successful. OTP sent to your email."
            );

            // Navigate to OTP verification page
            navigate("/verify-otp");

        } catch (error) {
            registrationInProgress.current = false;

            const responseData = error.response?.data;

            // Display actual backend error in browser console
            console.error("Registration API Error:", responseData);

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

            } else {

                setErrors({
                    general:
                        responseData?.message ||
                        "Registration failed. Please try again.",
                });
            }

        } finally {
            setLoading(false);
        }

    }

    return (
        <AuthLayout
            title="Create Account"
            subtitle="Create your IDL Furniture & Decor account"
        >
            <form onSubmit={handleSubmit}>
                {errors.general && (
                    <p className="form-error" role="alert">
                        {errors.general}
                    </p>
                )}

                {successMessage && (
                    <p className="form-success" role="status">
                        {successMessage}
                    </p>
                )}

                <InputField
                    label="Full Name"
                    name="full_name"
                    type="text"
                    placeholder="Enter your full name"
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
                    placeholder="Enter your email"
                    value={formData.email}
                    onChange={handleChange}
                    error={errors.email}
                    required
                    autoComplete="email"
                />

                <PasswordField
                    label="Password"
                    name="password"
                    placeholder="Create a password"
                    value={formData.password}
                    onChange={handleChange}
                    error={errors.password}
                    required
                    autoComplete="new-password"
                />

                <PasswordField
                    label="Confirm Password"
                    name="confirm_password"
                    placeholder="Confirm your password"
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
            </form>
        </AuthLayout>
    );
}

export default Register;
