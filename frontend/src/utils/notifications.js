import { toast } from "react-toastify";

export const TOAST_DURATIONS_MS = Object.freeze({
    success: 3000,
    info: 3500,
    warning: 5000,
    error: 6000,
});

export const DEFAULT_TOAST_DURATION_MS = TOAST_DURATIONS_MS.success;
export const TOAST_CONTAINER_OPTIONS = {
    position: "top-right",
    autoClose: TOAST_DURATIONS_MS.success,
    closeOnClick: true,
    closeButton: true,
    newestOnTop: true,
    pauseOnFocusLoss: true,
    pauseOnHover: true,
    theme: "light",
};

let toastSequence = 0;

const TOAST_METHODS = {
    success: "success",
    error: "error",
    warning: "warning",
    info: "info",
};

export function safeNotificationText(message, fallback = "Something went wrong. Please try again.") {
    const text = String(message || "").trim();
    if (!text) return fallback;
    if (/(?:traceback \(most recent call last\)|internal server error|\bat\s+\S+\.jsx?:\d+:\d+)/i.test(text)) {
        return fallback;
    }
    return text.slice(0, 400);
}

export function getToastOptions(type, options = {}) {
    return {
        position: options.position || "top-right",
        autoClose: options.autoClose ?? TOAST_DURATIONS_MS[type] ?? DEFAULT_TOAST_DURATION_MS,
        closeOnClick: true,
        pauseOnHover: true,
        pauseOnFocusLoss: true,
        role: type === "error" || type === "warning" ? "alert" : "status",
        ...options,
        toastId: `notification-${++toastSequence}-${type}`,
    };
}

export function emitToast(type, message, options = {}, toastApi = toast) {
    const text = safeNotificationText(message, "");
    const methodName = TOAST_METHODS[type];
    if (!text || !methodName || typeof toastApi[methodName] !== "function") return null;
    const method = toastApi[methodName];
    return method(text, getToastOptions(type, options));
}

export const notifySuccess = (message, options) => emitToast("success", message, options);
export const notifyError = (message, options) => emitToast("error", message, options);
export const notifyWarning = (message, options) => emitToast("warning", message, options);
export const notifyInfo = (message, options) => emitToast("info", message, options);
