import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { requestPasswordReset, verifyPasswordResetOTP } from "../../../services/authService";
import AuthLayout from "../../../layouts/storefront/AuthLayout";
import InputField from "../../../components/common/InputField";
import Button from "../../../components/common/Button";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import { claimEffectNotification } from "../../../utils/notificationEffectGuard.js";

import "./PasswordReset.css";

const RESEND_COOLDOWN_SECONDS = 60;

function getInitialSecondsLeft() {
    const requestedAt = Number(sessionStorage.getItem("password_reset_otp_requested_at"));
    if (!requestedAt) return 0;
    return Math.max(
        0,
        RESEND_COOLDOWN_SECONDS - Math.floor((Date.now() - requestedAt) / 1000)
    );
}

function VerifyResetOTP() {
    const email = sessionStorage.getItem("password_reset_email") || "";
    const location = useLocation();
    const navigate = useNavigate();
    const [otp, setOtp] = useState("");
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(false);
    const [resending, setResending] = useState(false);
    const [secondsLeft, setSecondsLeft] = useState(getInitialSecondsLeft);
    const routeNotificationRef = useRef("");

    useEffect(() => {
        if (secondsLeft <= 0) return undefined;
        const timer = window.setInterval(() => {
            setSecondsLeft((remaining) => Math.max(0, remaining - 1));
        }, 1000);
        return () => window.clearInterval(timer);
    }, [secondsLeft]);

    useEffect(() => {
        const message = location.state?.message;
        if (claimEffectNotification(routeNotificationRef, message)) {
            notifySuccess(message, { position: "top-center" });
        }
    }, [location.state?.message]);

    const handleSubmit = async (event) => {
        event.preventDefault();
        setError("");

        if (!/^\d{6}$/.test(otp)) {
            setError("Enter the 6-digit code from your email.");
            return;
        }

        setLoading(true);
        try {
            const response = await verifyPasswordResetOTP({ email, otp });
            if (!response.reset_token) {
                notifyError("OTP verification did not return a reset authorization. Request a new code.", { position: "top-center", className: "auth-monochrome-toast" });
                return;
            }

            notifySuccess(response.message || "Reset code verified.", { position: "top-center" });
            sessionStorage.removeItem("password_reset_email");
            sessionStorage.removeItem("password_reset_otp_requested_at");
            navigate("/reset-password", {
                replace: true,
                state: { email, resetToken: response.reset_token },
            });
        } catch (verificationError) {
            const data = verificationError.response?.data;
            const otpError = data?.errors?.otp;
            if (otpError) setError(Array.isArray(otpError) ? otpError[0] : otpError);
            else notifyError(data?.message || "OTP verification failed. Please try again.", { position: "top-center", className: "auth-monochrome-toast" });
        } finally {
            setLoading(false);
        }
    };

    const handleResend = async () => {
        setError("");
        setResending(true);
        try {
            const response = await requestPasswordReset(email);
            sessionStorage.setItem("password_reset_otp_requested_at", String(Date.now()));
            setSecondsLeft(RESEND_COOLDOWN_SECONDS);
            setOtp("");
            notifySuccess(response.message || "If an eligible account exists, a new code has been sent.", { position: "top-center" });
        } catch (resendError) {
            const data = resendError.response?.data;
            notifyError(data?.message || "Could not request a new code. Please try again later.", { position: "top-center", className: "auth-monochrome-toast" });
        } finally {
            setResending(false);
        }
    };

    return (
        <AuthLayout
            theme="monochrome"
            title="Verify Reset Code"
            subtitle={email ? `Enter the 6-digit code sent to ${email}.` : "Verify your email to continue."}
        >
            {!email ? (
                <div className="password-reset-state">
                    <p className="form-error" role="alert">Your reset request has expired or is missing. Request a new code to continue.</p>
                    <Link to="/forgot-password">Request a reset code</Link>
                </div>
            ) : (
                <form onSubmit={handleSubmit} noValidate>
                    {error && <p className="form-error" role="alert">{error}</p>}
                    <InputField
                        label="Verification Code"
                        name="otp"
                        type="text"
                        placeholder="Enter 6-digit code"
                        value={otp}
                        onChange={(event) => {
                            setOtp(event.target.value.replace(/\D/g, "").slice(0, 6));
                            setError("");
                        }}
                        error={error && /^\d*$/.test(otp) && otp.length > 0 ? error : ""}
                        required
                        autoComplete="one-time-code"
                    />
                    <Button type="submit" fullWidth loading={loading} disabled={loading || resending}>
                        {loading ? "Verifying…" : "Verify code"}
                    </Button>
                    <div className="password-reset-resend">
                        {secondsLeft > 0 ? (
                            <span>Resend available in {secondsLeft}s</span>
                        ) : (
                            <button type="button" onClick={handleResend} disabled={resending || loading}>
                                {resending ? "Requesting…" : "Resend code"}
                            </button>
                        )}
                    </div>
                    <p className="password-reset-back"><Link to="/forgot-password">Use a different email</Link></p>
                </form>
            )}
        </AuthLayout>
    );
}

export default VerifyResetOTP;
