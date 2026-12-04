import api from "./api";

// Customer Login API
export const loginUser = async (formData) => {
    const response = await api.post("accounts/login/", {
        email: formData.email.trim(),
        password: formData.password,
    }, { skipAuth: true });

    return response.data;
};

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

