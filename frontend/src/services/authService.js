import api from "./api.js";

// Customer Login API
export const loginUser = async (formData) => {
    const response = await api.post("accounts/login/", {
        email: formData.email.trim(),
        password: formData.password,
    }, { skipAuth: true });

    return response.data;
};

export const authenticateWithGoogle = async (credential) => {
    const response = await api.post("accounts/google-auth/", { credential }, { skipAuth: true });
    return response.data;
};

export const getGoogleAuthenticationErrorMessage = (error, fallback) => {
    if (error.response?.data?.code === "google_provider_not_supported") {
        return "Google sign-in is available for verified Gmail and Google Workspace accounts. Use email and password to register or sign in with other providers, then connect Google from Account Security if you choose.";
    }
    if (error.response?.status === 409) {
        return "Google sign-in could not be completed. Sign in with your existing method and connect Google from Account Security if needed.";
    }
    if (error.response?.status === 403) {
        return "Google sign-in is unavailable for this account. Please use your existing sign-in method.";
    }
    if (error.response?.status === 503) {
        return "Google sign-in is temporarily unavailable. Please try again later.";
    }
    return fallback;
};

export const getGoogleLinkErrorMessage = (error, fallback) => {
    if (error.response?.status === 409) {
        return "This Google account could not be connected. Please verify the account and try again.";
    }
    if (error.response?.status === 403) {
        return "Google cannot be connected to this account. Sign in with an active customer account and try again.";
    }
    if (error.response?.status === 503) {
        return "Google linking is temporarily unavailable. Please try again later.";
    }
    return fallback;
};

export const getGoogleConnection = async () => (
    await api.get("accounts/google-link/")
).data;

export const connectGoogleAccount = async (credential) => (
    await api.post("accounts/google-link/", { credential })
).data;

// Admin Login API
export const loginAdmin = async (formData) => {
    const response = await api.post("admin/auth/login/", {
        email: formData.email.trim(),
        password: formData.password,
    }, { skipAuth: true });

    return response.data;
};

// Customer Registration API
export const registerUser = async (formData) => {
    const response = await api.post("accounts/register/", {
        full_name: formData.full_name.trim(),
        email: formData.email.trim(),
        password: formData.password,
        confirm_password: formData.confirm_password,
        accept_terms: formData.accept_terms,
    });

    return response.data;
};

// Request a password-reset OTP. The backend returns a generic response to
// avoid revealing whether an email belongs to an account.
export const requestPasswordReset = async (email) => {
    const response = await api.post("accounts/forgot-password/", {
        email: email.trim(),
    });

    return response.data;
};

export const verifyPasswordResetOTP = async ({ email, otp }) => {
    const response = await api.post("accounts/verify-reset-otp/", {
        email: email.trim(),
        otp,
    });

    return response.data;
};

export const resetPassword = async (formData) => {
    const response = await api.post("accounts/reset-password/", {
        email: formData.email.trim(),
        reset_token: formData.reset_token,
        new_password: formData.new_password,
        confirm_password: formData.confirm_password,
    });

    return response.data;
};

