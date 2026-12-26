import { useEffect, useRef, useState } from "react";
import Button from "../../../components/common/Button";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import InputField from "../../../components/common/InputField";
import PasswordField from "../../../components/common/PasswordField";
import { useAuth } from "../../../context/AuthContext";
import { changePassword, requestEmailChange, verifyEmailChange } from "../../../services/accountService";
import { connectGoogleAccount, getGoogleConnection, getGoogleLinkErrorMessage } from "../../../services/authService";
import GoogleIdentityButton from "../../../components/common/GoogleIdentityButton";
import { notifyError } from "../../../utils/notifications.js";

const initialPassword = { old_password: "", new_password: "", confirm_password: "" };

function getApiError(error, fallback) {
    const data = error.response?.data;
    if (data?.errors) {
        const firstError = Object.values(data.errors).flat()[0];
        if (firstError) return String(firstError);
    }
    return data?.message || fallback;
}

function AccountSecuritySettings({ currentEmail, onEmailChanged }) {
    const { updateUser } = useAuth();
    const [newEmail, setNewEmail] = useState("");
    const [pendingEmail, setPendingEmail] = useState("");
    const [otp, setOtp] = useState("");
    const [emailLoading, setEmailLoading] = useState(false);
    const [verifyingEmail, setVerifyingEmail] = useState(false);
    const [resendSeconds, setResendSeconds] = useState(0);
    const [passwordData, setPasswordData] = useState(initialPassword);
    const [passwordLoading, setPasswordLoading] = useState(false);
    const [statusMessage, setStatusMessage] = useState(null);
    const [googleConnected, setGoogleConnected] = useState(null);
    const [googleLoading, setGoogleLoading] = useState(false);
    const googleRequestInProgress = useRef(false);
    const emailVerificationInProgress = useRef(false);
    const passwordChangeInProgress = useRef(false);

    useEffect(() => {
        if (resendSeconds <= 0) return undefined;
        const timer = window.setInterval(() => {
            setResendSeconds((remaining) => Math.max(0, remaining - 1));
        }, 1000);
        return () => window.clearInterval(timer);
    }, [resendSeconds]);

    useEffect(() => {
        let active = true;
        getGoogleConnection()
            .then((response) => { if (active) setGoogleConnected(Boolean(response.connected)); })
            .catch(() => { if (active) setGoogleConnected(false); });
        return () => { active = false; };
    }, []);

    const handleGoogleLink = async (credential) => {
        if (googleRequestInProgress.current) return;
        googleRequestInProgress.current = true;
        setGoogleLoading(true);
        try {
            const response = await connectGoogleAccount(credential);
            setGoogleConnected(true);
            setStatusMessage({ type: "success", text: response.message || "Google account connected successfully." });
        } catch (error) {
            const message = getGoogleLinkErrorMessage(error, "Could not connect the Google account. Please try again.");
            setStatusMessage({ type: "error", text: message });
            notifyError(message);
        } finally {
            googleRequestInProgress.current = false;
            setGoogleLoading(false);
        }
    };

    const handleEmailRequest = async (event) => {
        event.preventDefault();
        setStatusMessage(null);
        const normalizedEmail = newEmail.trim().toLowerCase();
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(normalizedEmail)) {
            setStatusMessage({ type: "error", text: "Enter a valid email address." });
            return;
        }
        if (normalizedEmail === currentEmail?.toLowerCase()) {
            setStatusMessage({ type: "error", text: "This is already your current email address." });
            return;
        }

        setEmailLoading(true);
        try {
            const response = await requestEmailChange(normalizedEmail);
            setPendingEmail(normalizedEmail);
            setOtp("");
            setResendSeconds(60);
            setStatusMessage({ type: "success", text: response.message });
        } catch (error) {
            if (error.response?.data?.errors) {
                setStatusMessage({ type: "error", text: getApiError(error, "Could not request an email change.") });
            } else notifyError(getApiError(error, "Could not request an email change."));
        } finally {
            setEmailLoading(false);
        }
    };

    const handleEmailResend = async () => {
        setStatusMessage(null);
        setEmailLoading(true);
        try {
            const response = await requestEmailChange(pendingEmail);
            setOtp("");
            setResendSeconds(60);
            setStatusMessage({ type: "success", text: response.message });
        } catch (error) {
            notifyError(getApiError(error, "Could not send another verification code."));
        } finally {
            setEmailLoading(false);
        }
    };

    const handleEmailVerify = async (event) => {
        event.preventDefault();
        if (emailVerificationInProgress.current) return;
        setStatusMessage(null);
        if (!/^\d{6}$/.test(otp)) {
            setStatusMessage({ type: "error", text: "Enter the 6-digit verification code." });
            return;
        }

        emailVerificationInProgress.current = true;
        setVerifyingEmail(true);
        try {
            const response = await verifyEmailChange(otp);
            updateUser(response.user);
            onEmailChanged(response.user);
            setPendingEmail("");
            setNewEmail("");
            setOtp("");
            setStatusMessage({ type: "success", text: response.message || "Email address updated successfully." });
        } catch (error) {
            emailVerificationInProgress.current = false;
            if (error.response?.data?.errors) {
                setStatusMessage({ type: "error", text: getApiError(error, "Email verification failed. Request a new code and try again.") });
            } else notifyError(getApiError(error, "Email verification failed. Request a new code and try again."));
        } finally {
            setVerifyingEmail(false);
        }
    };

    const handlePasswordChange = async (event) => {
        event.preventDefault();
        if (passwordChangeInProgress.current) return;
        setStatusMessage(null);
        if (!passwordData.old_password || !passwordData.new_password || !passwordData.confirm_password) {
            setStatusMessage({ type: "error", text: "Complete all password fields." });
            return;
        }
        if (passwordData.new_password !== passwordData.confirm_password) {
            setStatusMessage({ type: "error", text: "New password and confirmation do not match." });
            return;
        }

        passwordChangeInProgress.current = true;
        setPasswordLoading(true);
        try {
            const response = await changePassword(passwordData);
            setPasswordData(initialPassword);
            setStatusMessage({ type: "success", text: response.message || "Password changed successfully." });
        } catch (error) {
            passwordChangeInProgress.current = false;
            if (error.response?.data?.errors) {
                setStatusMessage({ type: "error", text: getApiError(error, "Could not change your password.") });
            } else notifyError(getApiError(error, "Could not change your password."));
        } finally {
            setPasswordLoading(false);
            passwordChangeInProgress.current = false;
        }
    };

    return (
        <section className="account-security" id="account-security">
            <div className="account-heading">
                <div>
                    <p className="account-eyebrow">SECURITY</p>
                    <h2>Account security</h2>
                    <p>Change the email address or password for your account.</p>
                </div>
            </div>

            {statusMessage && (
                <FeedbackMessage
                    type={statusMessage.type}
                    message={statusMessage.text}
                    className={statusMessage.type === "error" ? "account-alert" : "account-success"}
                    onDismiss={statusMessage.type === "success" ? () => setStatusMessage(null) : undefined}
                />
            )}

            <div className="account-security-grid">
                <section className="account-card security-card google-connection-card">
                    <h3>Connect Google</h3>
                    {googleConnected === null ? (
                        <p className="security-note">Checking connection status…</p>
                    ) : googleConnected ? (
                        <p className="security-note" role="status">A Google account is connected to your profile.</p>
                    ) : (
                        <>
                            <p className="security-note">Connect a Google account to use it when signing in.</p>
                            <GoogleIdentityButton
                                onCredential={handleGoogleLink}
                                onError={(message) => notifyError(message)}
                                disabled={googleLoading || googleConnected === null}
                            />
                        </>
                    )}
                </section>
                <section className="account-card security-card">
                    <h3>Change email</h3>
                    <p>Your current email is <strong>{currentEmail}</strong>.</p>
                    {!pendingEmail ? (
                        <form className="security-form" onSubmit={handleEmailRequest}>
                            <InputField
                                label="New email address"
                                name="new_email"
                                type="email"
                                placeholder="Enter your new email"
                                value={newEmail}
                                onChange={(event) => setNewEmail(event.target.value)}
                                required
                                autoComplete="email"
                            />
                            <Button type="submit" loading={emailLoading} disabled={emailLoading}>
                                {emailLoading ? "Sending code…" : "Send verification code"}
                            </Button>
                        </form>
                    ) : (
                        <form className="security-form" onSubmit={handleEmailVerify}>
                            <p className="security-note">A code was sent to <strong>{pendingEmail}</strong>.</p>
                            <InputField
                                label="Verification code"
                                name="email_otp"
                                type="text"
                                placeholder="Enter 6-digit code"
                                value={otp}
                                onChange={(event) => setOtp(event.target.value.replace(/\D/g, "").slice(0, 6))}
                                required
                                autoComplete="one-time-code"
                            />
                            <Button type="submit" loading={verifyingEmail} disabled={verifyingEmail || emailLoading}>
                                {verifyingEmail ? "Verifying…" : "Verify new email"}
                            </Button>
                            <div className="security-form-links">
                                {resendSeconds > 0 ? (
                                    <span>Resend available in {resendSeconds}s</span>
                                ) : (
                                    <button type="button" onClick={handleEmailResend} disabled={emailLoading || verifyingEmail}>
                                        {emailLoading ? "Sending…" : "Resend code"}
                                    </button>
                                )}
                                <button type="button" onClick={() => { emailVerificationInProgress.current = false; setPendingEmail(""); setOtp(""); setStatusMessage(null); }}>
                                    Cancel
                                </button>
                            </div>
                        </form>
                    )}
                </section>

                <section className="account-card security-card">
                    <h3>Change password</h3>
                    <form className="security-form" onSubmit={handlePasswordChange} noValidate>
                        <PasswordField
                            label="Current password"
                            name="old_password"
                            value={passwordData.old_password}
                            onChange={(event) => setPasswordData({ ...passwordData, old_password: event.target.value })}
                            required
                            autoComplete="current-password"
                        />
                        <PasswordField
                            label="New password"
                            name="new_password"
                            value={passwordData.new_password}
                            onChange={(event) => setPasswordData({ ...passwordData, new_password: event.target.value })}
                            required
                            autoComplete="new-password"
                        />
                        <PasswordField
                            label="Confirm new password"
                            name="confirm_password"
                            value={passwordData.confirm_password}
                            onChange={(event) => setPasswordData({ ...passwordData, confirm_password: event.target.value })}
                            required
                            autoComplete="new-password"
                        />
                        <Button type="submit" loading={passwordLoading} disabled={passwordLoading}>
                            {passwordLoading ? "Updating password…" : "Update password"}
                        </Button>
                    </form>
                </section>
            </div>
        </section>
    );
}

export default AccountSecuritySettings;
