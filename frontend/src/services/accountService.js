import api from "./api";

export const getProfile = async () => (await api.get("accounts/profile/")).data;
export const updateProfile = async (data) => (await api.patch("accounts/profile/", data)).data;
export const getAddresses = async () => (await api.get("accounts/addresses/")).data;
export const createAddress = async (data) => (await api.post("accounts/addresses/", data)).data;
export const updateAddress = async (id, data) => (await api.patch(`accounts/addresses/${id}/`, data)).data;
export const deleteAddress = async (id) => (await api.delete(`accounts/addresses/${id}/`)).data;
export const setDefaultAddress = async (id) => (await api.patch(`accounts/addresses/${id}/set-default/`)).data;
export const requestEmailChange = async (newEmail) => (await api.post("accounts/change-email/", { new_email: newEmail.trim() })).data;
export const verifyEmailChange = async (otp) => (await api.post("accounts/verify-email-change/", { otp })).data;
export const changePassword = async (data) => (await api.post("accounts/change-password/", data)).data;
export const uploadProfileImage = async (file) => {
    const formData = new FormData();
    formData.append("profile_image", file);

    return (await api.post("accounts/profile/image/", formData, {
        // Let the browser set the multipart boundary for this FormData request.
        headers: { "Content-Type": undefined },
    })).data;
};
export const deleteProfileImage = async () => (await api.delete("accounts/profile/image/")).data;
