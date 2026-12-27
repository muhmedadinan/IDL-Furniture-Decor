import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import api from "../../../services/api";
import AuthLayout from "../../../layouts/storefront/AuthLayout";
import InputField from "../../../components/common/InputField";
import Button from "../../../components/common/Button";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";

import "./VerifyOTP.css";

function VerifyOTP() {
    const navigate = useNavigate();

    const email = sessionStorage.getItem("registration_email") || "";

    const [otp, setOtp] = useState("");
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(false);
    const verificationInProgress = useRef(false);

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (verificationInProgress.current) return;

        setError("");

        if (!/^\d{6}$/.test(otp)) {
            setError("Please enter a valid 6-digit OTP.");
            return;
        }

        verificationInProgress.current = true;
        setLoading(true);

        try {
            const response = await api.post(
                "accounts/verify-otp/",
                {
                    email,
                    otp,
                }
            );

            if (!response.data?.success) {
                verificationInProgress.current = false;
                notifyError(response.data?.message || "OTP verification failed. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });
                return;
            }

            setError("");
            notifySuccess(
                response.data.message ||
                "Your account has been verified successfully.",
                { position: "top-center", className: "auth-monochrome-toast" },
            );

            sessionStorage.removeItem("registration_email");

            setTimeout(() => {
                navigate("/login");
            }, 1500);

        } catch (error) {
            verificationInProgress.current = false;
            notifyError(
                error.response?.data?.message ||
                error.response?.data?.errors?.otp?.[0] ||
                "OTP verification failed. Please try again.",
                { position: "top-center", className: "auth-monochrome-toast" },
            );
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout
            theme="monochrome"
            title="Verify Your Email"
            subtitle={`Enter the 6-digit OTP sent to ${email}`}
        >
            <form onSubmit={handleSubmit}>

                {!email && (
                    <p className="form-error" role="alert">
                        Registration email not found.
                        Please register again.
                    </p>
                )}

                {error && (
                    <p className="form-error" role="alert">{error}</p>
                )}

                <InputField
                    label="Verification Code"
                    name="otp"
                    type="text"
                    placeholder="Enter 6-digit OTP"
                    value={otp}
                    onChange={(e) =>
                        setOtp(e.target.value.replace(/\D/g, "").slice(0, 6))
                    }
                    required
                />

                <Button
                    type="submit"
                    fullWidth
                    loading={loading}
                    disabled={loading || !email}
                >
                    {loading ? "Verifying..." : "Verify OTP"}
                </Button>

            </form>
        </AuthLayout>
    );
}

export default VerifyOTP;
