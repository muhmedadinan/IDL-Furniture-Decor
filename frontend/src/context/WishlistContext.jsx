import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "./AuthContext";
import { WishlistContext } from "./WishlistContext.js";
import { getAuthSessionVersion } from "../services/authSession.js";
import {
    getWishlistItemsAfterCartAddition,
    subscribeToCartProductAdded,
} from "../utils/cartWishlistSync.js";
import { notifyError, notifySuccess } from "../utils/notifications.js";
import {
    addWishlistItem as addWishlistItemRequest,
    getWishlist,
    removeWishlistItem as removeWishlistItemRequest,
} from "../services/wishlistService.js";

const getErrorMessage = (error) => {
    const data = error.response?.data;
    const fieldErrors = data?.errors
        ? Object.values(data.errors).flat().filter(Boolean).join(" ")
        : "";
    return fieldErrors || data?.message || data?.detail || error.message || "Wishlist request failed.";
};

export function WishlistProvider({ children }) {
    const { isAuthenticated, user } = useAuth();
    const customerId = isAuthenticated && user?.role === "customer" ? user.id : null;
    const sessionKey = customerId === null
        ? null
        : `${customerId}:${getAuthSessionVersion()}`;
    const [itemsState, setItemsState] = useState({ sessionKey: null, items: [] });
    const [loadState, setLoadState] = useState({ sessionKey: null, loading: false });
    const [errorState, setErrorState] = useState({ sessionKey: null, message: "" });
    const [mutationState, setMutationState] = useState({
        sessionKey: null,
        itemId: null,
        mutating: false,
    });
    const activeSession = useRef(sessionKey);
    const requestVersion = useRef(0);
    const mutationLock = useRef(null);

    const items = useMemo(() => (
        sessionKey && itemsState.sessionKey === sessionKey ? itemsState.items : []
    ), [sessionKey, itemsState]);
    const loading = sessionKey
        ? loadState.sessionKey === sessionKey ? loadState.loading : true
        : false;
    const error = sessionKey && errorState.sessionKey === sessionKey
        ? errorState.message
        : "";
    const mutating = Boolean(
        sessionKey
        && mutationState.sessionKey === sessionKey
        && mutationState.mutating,
    );
    const mutatingItemId = mutating ? mutationState.itemId : null;

    const loadWishlist = useCallback(async () => {
        if (!sessionKey || activeSession.current !== sessionKey) return null;

        const requestSessionKey = sessionKey;
        const requestAtStart = ++requestVersion.current;
        const isCurrentRequest = () => (
            activeSession.current === requestSessionKey
            && requestAtStart === requestVersion.current
        );
        setLoadState({ sessionKey: requestSessionKey, loading: true });
        setErrorState({ sessionKey: requestSessionKey, message: "" });

        try {
            const response = await getWishlist();
            if (!response?.success || !response.wishlist || !Array.isArray(response.wishlist.items)) {
                throw new Error(response?.message || "The wishlist response was invalid.");
            }
            if (isCurrentRequest()) {
                setItemsState({
                    sessionKey: requestSessionKey,
                    items: response.wishlist.items,
                });
            }
            return response.wishlist.items;
        } catch (requestError) {
            if (isCurrentRequest()) {
                setErrorState({
                    sessionKey: requestSessionKey,
                    message: getErrorMessage(requestError),
                });
            }
            throw requestError;
        } finally {
            if (isCurrentRequest()) {
                setLoadState({ sessionKey: requestSessionKey, loading: false });
            }
        }
    }, [sessionKey]);

    useEffect(() => {
        activeSession.current = sessionKey;
        requestVersion.current += 1;
        const requestTimer = window.setTimeout(() => {
            if (activeSession.current !== sessionKey) return;

            setItemsState({ sessionKey, items: [] });
            setErrorState({ sessionKey, message: "" });
            setMutationState({ sessionKey, itemId: null, mutating: false });
            setLoadState({ sessionKey, loading: Boolean(sessionKey) });

            if (sessionKey) loadWishlist().catch(() => {});
        }, 0);

        return () => {
            window.clearTimeout(requestTimer);
            requestVersion.current += 1;
            if (activeSession.current === sessionKey) activeSession.current = null;
        };
    }, [sessionKey, loadWishlist]);

    useEffect(() => {
        if (!sessionKey) return undefined;

        return subscribeToCartProductAdded((event) => {
            const { productId, sessionKey: eventSessionKey } = event.detail || {};
            if (
                activeSession.current !== sessionKey
                || eventSessionKey !== sessionKey
                || !Number.isSafeInteger(Number(productId))
                || Number(productId) < 1
            ) return;

            requestVersion.current += 1;
            setItemsState((current) => (
                current.sessionKey === sessionKey
                    ? {
                        sessionKey,
                        items: getWishlistItemsAfterCartAddition(
                            current.items,
                            productId,
                            sessionKey,
                            eventSessionKey,
                        ),
                    }
                    : current
            ));
            setLoadState((current) => (
                current.sessionKey === sessionKey
                    ? { sessionKey, loading: false }
                    : current
            ));
        });
    }, [sessionKey]);

    const runMutation = useCallback(async (itemId, request, updateItems) => {
        if (
            !sessionKey
            || activeSession.current !== sessionKey
            || mutationLock.current === sessionKey
        ) return null;

        const mutationSessionKey = sessionKey;
        const requestAtStart = ++requestVersion.current;
        const isCurrentRequest = () => (
            activeSession.current === mutationSessionKey
            && requestAtStart === requestVersion.current
        );
        mutationLock.current = mutationSessionKey;
        setMutationState({ sessionKey: mutationSessionKey, itemId, mutating: true });
        setErrorState({ sessionKey: mutationSessionKey, message: "" });

        try {
            const response = await request();
            if (!response?.success) {
                throw new Error(response?.message || "The wishlist request was unsuccessful.");
            }
            notifySuccess(response.message || (itemId === null ? "Added to wishlist." : "Removed from wishlist."));
            if (isCurrentRequest()) {
                setItemsState((current) => {
                    if (current.sessionKey !== mutationSessionKey) return current;
                    return {
                        sessionKey: mutationSessionKey,
                        items: updateItems(current.items, response),
                    };
                });
            }
            return response;
        } catch (requestError) {
            if (isCurrentRequest()) {
                notifyError(getErrorMessage(requestError));
            }
            throw requestError;
        } finally {
            if (mutationLock.current === mutationSessionKey) mutationLock.current = null;
            if (activeSession.current === mutationSessionKey) {
                setMutationState({
                    sessionKey: mutationSessionKey,
                    itemId: null,
                    mutating: false,
                });
                setLoadState((current) => (
                    current.sessionKey === mutationSessionKey
                        ? { sessionKey: mutationSessionKey, loading: false }
                        : current
                ));
            }
        }
    }, [sessionKey]);

    const addItem = useCallback((productId) => runMutation(
        null,
        async () => {
            const response = await addWishlistItemRequest(productId);
            if (!response?.item?.id) {
                throw new Error(response?.message || "The wishlist response did not include an item.");
            }
            return response;
        },
        (currentItems, response) => {
            const returnedItem = response.item;
            const existingIndex = currentItems.findIndex(
                (item) => item.id === returnedItem.id || item.product_id === returnedItem.product_id,
            );
            if (existingIndex === -1) return [returnedItem, ...currentItems];
            return currentItems.map((item, index) => (
                index === existingIndex ? returnedItem : item
            ));
        },
    ), [runMutation]);

    const removeItem = useCallback((itemId) => runMutation(
        itemId,
        () => removeWishlistItemRequest(itemId),
        (currentItems) => currentItems.filter((item) => item.id !== itemId),
    ), [runMutation]);

    const clearError = useCallback(() => {
        if (sessionKey) setErrorState({ sessionKey, message: "" });
    }, [sessionKey]);

    const itemCount = items.length;
    const value = useMemo(() => ({
        items,
        loading,
        error,
        itemCount,
        mutating,
        mutatingItemId,
        loadWishlist,
        addItem,
        removeItem,
        clearError,
    }), [
        items,
        loading,
        error,
        itemCount,
        mutating,
        mutatingItemId,
        loadWishlist,
        addItem,
        removeItem,
        clearError,
    ]);

    return <WishlistContext.Provider value={value}>{children}</WishlistContext.Provider>;
}
