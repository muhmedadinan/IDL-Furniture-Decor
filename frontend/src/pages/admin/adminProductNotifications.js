export function notifyProductCreationOutcome({
    success,
    message,
    successHandledRef,
    notify,
}) {
    const text = String(message || "").trim();
    if (!text || typeof notify !== "function") return false;

    if (success) {
        if (!successHandledRef || successHandledRef.current) return false;
        successHandledRef.current = true;
    }

    notify(text);
    return true;
}

export function notifyProductDeletionOutcome({
    success,
    message,
    notifySuccess,
    notifyError,
}) {
    const text = String(message || "").trim();
    if (!text) return false;

    const notify = success ? notifySuccess : notifyError;
    if (typeof notify !== "function") return false;

    notify(text);
    return true;
}
