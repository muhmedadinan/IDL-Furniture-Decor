export const SUCCESS_MESSAGE_DURATION_MS = 5000;

export function shouldAutoDismissMessage(type, message, onDismiss) {
    return type === "success" && Boolean(message) && Boolean(onDismiss);
}

export function scheduleSuccessDismissal(onDismiss, timerApi = globalThis) {
    const timer = timerApi.setTimeout(onDismiss, SUCCESS_MESSAGE_DURATION_MS);
    return () => timerApi.clearTimeout(timer);
}
