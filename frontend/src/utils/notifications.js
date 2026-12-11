import { toast } from "react-toastify";

export const DEFAULT_TOAST_DURATION_MS = 5000;

export function safeNotificationText(message, fallback = "Something went wrong. Please try again.") {
    const text = String(message || "").trim();
    if (!text) return fallback;
    if (/(?:traceback \(most recent call last\)|internal server error|\bat\s+\S+\.jsx?:\d+:\d+)/i.test(text)) {
        return fallback;
    }
    return text.slice(0, 400);
}

export function getToastOptions(type, message, options = {}) {
    const text = safeNotificationText(message);
    return {
        toastId: `${type}:${text}`,
        position: options.position || "top-right",
        autoClose: options.autoClose ?? DEFAULT_TOAST_DURATION_MS,
        closeOnClick: true,
        pauseOnHover: true,
        pauseOnFocusLoss: true,
        role: type === "error" ? "alert" : "status",
        ...options,
    };
}

export function emitToast(type, message, options = {}, toastApi = toast) {
    const text = safeNotificationText(message, "");
    if (!text) return null;
    const method = type === "error" ? toastApi.error : toastApi.success;
    return method(text, getToastOptions(type, text, options));
}

export const notifySuccess = (message, options) => emitToast("success", message, options);
export const notifyError = (message, options) => emitToast("error", message, options);
