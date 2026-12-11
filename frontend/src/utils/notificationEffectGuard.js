export function claimEffectNotification(ref, message) {
    const text = String(message || "").trim();
    if (!text) {
        ref.current = "";
        return false;
    }
    if (ref.current === text) return false;
    ref.current = text;
    return true;
}
