import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "./AuthContext";
import { CartContext } from "./CartContext.js";
import { getAuthSessionVersion } from "../services/authSession.js";
import {
    addCartItem as addCartItemRequest,
    clearCart as clearCartRequest,
    getCart,
    removeCartItem as removeCartItemRequest,
    updateCartItem as updateCartItemRequest,
} from "../services/cartService";

const getErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error.message || "Cart request failed.";
};

export function CartProvider({ children }) {
    const { isAuthenticated, user } = useAuth();
    const customerId = isAuthenticated && user?.role === "customer" ? user.id : null;
    const sessionKey = customerId === null
        ? null
        : `${customerId}:${getAuthSessionVersion()}`;
    const [cartState, setCartState] = useState({ sessionKey: null, cart: null });
    const [loadState, setLoadState] = useState(() => ({
        sessionKey,
        loading: Boolean(sessionKey),
    }));
    const [errorState, setErrorState] = useState({ sessionKey: null, message: "" });
    const [noticeState, setNoticeState] = useState({ sessionKey: null, message: "" });
    const [mutationState, setMutationState] = useState({ sessionKey: null, mutating: false });
    const mutationLock = useRef(false);
    const requestVersion = useRef(0);

    const cart = sessionKey && cartState.sessionKey === sessionKey ? cartState.cart : null;
    const loading = sessionKey
        ? loadState.sessionKey === sessionKey ? loadState.loading : true
        : false;
    const error = sessionKey && errorState.sessionKey === sessionKey ? errorState.message : "";
    const notice = sessionKey && noticeState.sessionKey === sessionKey ? noticeState.message : "";
    const mutating = Boolean(
        sessionKey
        && mutationState.sessionKey === sessionKey
        && mutationState.mutating,
    );

    const loadCart = useCallback(async (signal) => {
        if (!sessionKey) return null;

        const requestSessionKey = sessionKey;
        const requestAtStart = ++requestVersion.current;
        setLoadState({ sessionKey: requestSessionKey, loading: true });
        setErrorState({ sessionKey: requestSessionKey, message: "" });

        try {
            const response = await getCart(signal ? { signal } : {});
            if (!response?.success || !response.cart || !Array.isArray(response.cart.items)) {
                throw new Error(response?.message || "The cart response was invalid.");
            }
            if (requestAtStart === requestVersion.current) {
                setCartState({ sessionKey: requestSessionKey, cart: response.cart });
            }
            return response.cart;
        } catch (requestError) {
            if (
                requestAtStart === requestVersion.current
                && requestError.name !== "CanceledError"
                && requestError.code !== "ERR_CANCELED"
            ) {
                setErrorState({
                    sessionKey: requestSessionKey,
                    message: getErrorMessage(requestError),
                });
            }
            throw requestError;
        } finally {
            if (requestAtStart === requestVersion.current) {
                setLoadState({ sessionKey: requestSessionKey, loading: false });
            }
        }
    }, [sessionKey]);

    useEffect(() => {
        if (!sessionKey) {
            requestVersion.current += 1;
            return undefined;
        }

        const controller = new AbortController();
        requestVersion.current += 1;
        const requestTimer = window.setTimeout(() => {
            loadCart(controller.signal).catch(() => {});
        }, 0);
        return () => {
            window.clearTimeout(requestTimer);
            controller.abort();
            requestVersion.current += 1;
        };
    }, [sessionKey, loadCart]);

    useEffect(() => {
        if (!notice || !sessionKey) return undefined;
        const noticeSessionKey = sessionKey;
        const timer = window.setTimeout(() => {
            setNoticeState((current) => (
                current.sessionKey === noticeSessionKey
                    ? { sessionKey: noticeSessionKey, message: "" }
                    : current
            ));
        }, 3500);
        return () => window.clearTimeout(timer);
    }, [notice, sessionKey]);

    const runMutation = useCallback(async (request, successMessage) => {
        if (mutationLock.current || !sessionKey) return null;

        const mutationSessionKey = sessionKey;
        mutationLock.current = true;
        requestVersion.current += 1;
        setMutationState({ sessionKey: mutationSessionKey, mutating: true });
        setErrorState({ sessionKey: mutationSessionKey, message: "" });
        setNoticeState({ sessionKey: mutationSessionKey, message: "" });

        try {
            const response = await request();
            if (!response?.success || !response.cart || !Array.isArray(response.cart.items)) {
                throw new Error(response?.message || "The cart response was invalid.");
            }
            setCartState({ sessionKey: mutationSessionKey, cart: response.cart });
            setNoticeState({
                sessionKey: mutationSessionKey,
                message: response.message || successMessage,
            });
            return response;
        } catch (requestError) {
            setErrorState({
                sessionKey: mutationSessionKey,
                message: getErrorMessage(requestError),
            });
            throw requestError;
        } finally {
            mutationLock.current = false;
            setMutationState({ sessionKey: mutationSessionKey, mutating: false });
            setLoadState((current) => (
                current.sessionKey === mutationSessionKey
                    ? { sessionKey: mutationSessionKey, loading: false }
                    : current
            ));
        }
    }, [sessionKey]);

    const addItem = useCallback((productId, quantity = 1) => (
        runMutation(() => addCartItemRequest(productId, quantity), "Added to cart.")
    ), [runMutation]);
    const updateItemQuantity = useCallback((itemId, quantity) => (
        runMutation(() => updateCartItemRequest(itemId, quantity), "Cart quantity updated.")
    ), [runMutation]);
    const removeItem = useCallback((itemId) => (
        runMutation(() => removeCartItemRequest(itemId), "Item removed from cart.")
    ), [runMutation]);
    const clearItems = useCallback(() => (
        runMutation(clearCartRequest, "Cart cleared.")
    ), [runMutation]);
    const refreshCart = useCallback(() => loadCart(), [loadCart]);
    const dismissNotice = useCallback(() => {
        if (sessionKey) setNoticeState({ sessionKey, message: "" });
    }, [sessionKey]);
    const clearError = useCallback(() => {
        if (sessionKey) setErrorState({ sessionKey, message: "" });
    }, [sessionKey]);

    const itemCount = useMemo(
        () => (cart?.items || []).reduce((count, item) => count + Number(item.quantity || 0), 0),
        [cart],
    );

    const value = useMemo(() => ({
        cart,
        itemCount,
        loading,
        mutating,
        error,
        notice,
        refreshCart,
        addItem,
        updateItemQuantity,
        removeItem,
        clearItems,
        dismissNotice,
        clearError,
    }), [
        cart,
        itemCount,
        loading,
        mutating,
        error,
        notice,
        refreshCart,
        addItem,
        updateItemQuantity,
        removeItem,
        clearItems,
        dismissNotice,
        clearError,
    ]);

    return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}
