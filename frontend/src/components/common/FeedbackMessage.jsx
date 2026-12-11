import { useEffect, useEffectEvent, useRef } from "react";
import { X } from "lucide-react";

import {
    scheduleSuccessDismissal,
    shouldAutoDismissMessage,
} from "../../utils/feedbackMessages.js";
import { notifySuccess } from "../../utils/notifications.js";
import { claimEffectNotification } from "../../utils/notificationEffectGuard.js";

function FeedbackMessage({
    type,
    message,
    as: Element = "p",
    className = "",
    onDismiss,
    dismissible = false,
    autoDismiss = true,
}) {
    const messageVersion = useRef(0);
    const notifiedSuccessRef = useRef("");
    const dismissMessage = useEffectEvent(() => onDismiss?.());
    const shouldAutoDismiss = autoDismiss && shouldAutoDismissMessage(type, message, onDismiss);

    useEffect(() => {
        if (!shouldAutoDismiss) return undefined;
        const version = ++messageVersion.current;
        const cancel = scheduleSuccessDismissal(() => {
            if (messageVersion.current === version) dismissMessage();
        });
        return () => {
            messageVersion.current += 1;
            cancel();
        };
    }, [message, shouldAutoDismiss, type]);

    useEffect(() => {
        if (!claimEffectNotification(notifiedSuccessRef, type === "success" ? message : "")) return;
        notifySuccess(message, {
            position: className.includes("form-success") ? "top-center" : "top-right",
        });
    }, [className, message, type]);

    if (!message) return null;
    if (type === "success") return null;

    const isError = type === "error";
    return (
        <Element
            className={`feedback-message feedback-message--${isError ? "error" : "success"} ${className}`.trim()}
            role={isError ? "alert" : "status"}
            aria-live={isError ? "assertive" : "polite"}
            aria-atomic="true"
        >
            <span className="feedback-message-text">{message}</span>
            {dismissible && onDismiss && (
                <button
                    className="feedback-message-dismiss"
                    type="button"
                    onClick={onDismiss}
                    aria-label="Dismiss message"
                >
                    <X aria-hidden="true" />
                </button>
            )}
        </Element>
    );
}

export default FeedbackMessage;
