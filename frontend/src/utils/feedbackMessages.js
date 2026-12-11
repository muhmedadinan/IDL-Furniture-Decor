import { TOAST_DURATIONS_MS } from "./notifications.js";

export const SUCCESS_MESSAGE_DURATION_MS = TOAST_DURATIONS_MS.success;

export function shouldAutoDismissMessage(type, message, onDismiss) {
    return type === "success" && Boolean(message) && Boolean(onDismiss);
}

export function scheduleSuccessDismissal(onDismiss, timerApi = globalThis) {
    const timer = timerApi.setTimeout(onDismiss, SUCCESS_MESSAGE_DURATION_MS);
    return () => timerApi.clearTimeout(timer);
}
