import { useEffect, useRef } from "react";

import "./GoogleIdentityButton.css";

let googleScriptPromise;

function loadGoogleIdentityScript() {
    if (window.google?.accounts?.id) return Promise.resolve(window.google.accounts.id);
    if (googleScriptPromise) return googleScriptPromise;

    googleScriptPromise = new Promise((resolve, reject) => {
        const existing = document.querySelector('script[data-google-identity="true"]');
        const script = existing || document.createElement("script");
        script.src = "https://accounts.google.com/gsi/client";
        script.async = true;
        script.defer = true;
        script.dataset.googleIdentity = "true";
        script.onload = () => window.google?.accounts?.id
            ? resolve(window.google.accounts.id)
            : reject(new Error("Google sign-in could not be loaded."));
        script.onerror = () => reject(new Error("Google sign-in could not be loaded."));
        if (!existing) document.head.appendChild(script);
    }).catch((error) => {
        googleScriptPromise = null;
        throw error;
    });

    return googleScriptPromise;
}

export default function GoogleIdentityButton({ onCredential, onError, disabled = false }) {
    const containerRef = useRef(null);
    const callbacksRef = useRef({ onCredential, onError });
    const busyRef = useRef(false);
    const disabledRef = useRef(disabled);

    useEffect(() => {
        callbacksRef.current = { onCredential, onError };
        disabledRef.current = disabled;
    }, [disabled, onCredential, onError]);

    useEffect(() => {
        let active = true;
        const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID?.trim();
        if (!clientId) {
            callbacksRef.current.onError?.("Google sign-in is not configured.");
            return undefined;
        }

        loadGoogleIdentityScript().then((identity) => {
            if (!active || !containerRef.current) return;
            identity.initialize({
                client_id: clientId,
                callback: async (response) => {
                    if (!active || disabledRef.current || busyRef.current || !response?.credential) return;
                    busyRef.current = true;
                    try {
                        await callbacksRef.current.onCredential(response.credential);
                    } catch (error) {
                        callbacksRef.current.onError?.(error?.message || "Google sign-in failed. Please try again.");
                    } finally {
                        busyRef.current = false;
                    }
                },
                auto_select: false,
                cancel_on_tap_outside: true,
            });
            identity.renderButton(containerRef.current, {
                type: "standard",
                theme: "outline",
                size: "large",
                text: "continue_with",
                shape: "rectangular",
                width: Math.min(containerRef.current.clientWidth || 360, 360),
                logo_alignment: "left",
            });
        }).catch(() => {
            if (active) callbacksRef.current.onError?.("Google sign-in could not be loaded. Check your connection and try again.");
        });

        return () => { active = false; };
    }, []);

    return <div className={`google-identity-button${disabled ? " is-disabled" : ""}`} aria-busy={disabled} ref={containerRef} />;
}

