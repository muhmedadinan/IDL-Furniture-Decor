import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, ImageOff } from "lucide-react";

import CouponSection from "../../../components/common/CouponSection.jsx";
import LoadingSpinner from "../../../components/common/LoadingSpinner";
import MainLayout from "../../../layouts/storefront/MainLayout";
import { useCart } from "../../../context/CartContext.js";
import { getCustomerProduct } from "../../../services/customerProductService.js";
import {
    clearBuyNowSelection,
    getBuyNowSelection,
} from "../../../utils/buyNow.js";
import {
    cancelCheckoutIntent,
    clearPersistedCheckoutAttempt,
    createCheckoutIntent,
    createCheckoutOrder,
    createRazorpayOrderForIntent,
    getPersistedCheckoutAttempt,
    getCheckoutAddresses,
    getCheckoutAttemptStatus,
    getCheckoutShipping,
    isCheckoutAttemptScopeCurrent,
    persistRecoveredCheckoutIntentId,
    verifyRazorpayIntentPayment,
} from "../../../services/checkoutService.js";
import {
    clearSavedCouponCode,
    couponErrorMessage,
    getSavedCouponCode,
    previewCoupon,
    saveCouponCode,
} from "../../../services/couponService.js";
import { getWalletSummary } from "../../../services/walletService.js";
import {
    buildRazorpayCheckoutOptions,
    createPaymentSessionGuard,
    loadRazorpayCheckoutSdk,
    validateRazorpayCheckoutOrder,
} from "../../../utils/razorpayCheckout.js";
import {
    checkoutCreationConfirmation,
    checkoutErrorMessage,
    checkoutTotalPaise,
    checkoutWalletContributionError,
    decimalToPaise,
    initialAddressId,
    isCodEligible,
    isValidCheckoutOrderId,
    submitCheckoutOnce,
    walletCanCoverCheckout,
} from "../../../utils/checkout.js";
import "./CheckoutPage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

const formatPrice = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "Price unavailable";
};

export const parseWalletContributionPaise = (value) => {
    const text = String(value ?? "").trim();
    if (!text) return { amountPaise: 0, error: "" };
    if (!/^\d+(?:\.\d{1,2})?$/.test(text)) {
        return { amountPaise: null, error: "Enter a valid Wallet amount with up to two decimal places." };
    }
    const [whole, fraction = ""] = text.split(".");
    const amountPaise = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
    if (!Number.isSafeInteger(amountPaise)) {
        return { amountPaise: null, error: "Enter a valid Wallet amount." };
    }
    return { amountPaise, error: "" };
};

export const isActiveCheckoutIntent = (intent) => intent?.status === "active";

const getImageUrl = (value) => {
    if (!value) return "";
    try {
        if (/^https?:\/\//i.test(value)) return new URL(value).href;
        const apiBaseUrl = import.meta.env.VITE_API_BASE_URL;
        return apiBaseUrl ? new URL(value, `${new URL(apiBaseUrl).origin}/`).href : value;
    } catch {
        return "";
    }
};

const checkoutSubmissionError = (error) => {
    const message = checkoutErrorMessage(error);
    if (
        error?.response?.status === 409
        && /active checkout.*(?:address|cart)|checkout address or cart has changed/i.test(message)
    ) {
        return `${message} No Order was created, and the active checkout Intent remains in place.`;
    }
    return message;
};

const checkoutRecoveryErrorMessage = (error) => {
    const statusCode = error?.response?.status;
    if (!error?.response) {
        return "Unable to reach the server to verify your saved checkout. Your attempt was kept; check your connection and retry recovery.";
    }
    if (statusCode === 401) {
        return "Your session expired while checking your saved checkout. Sign in again and retry recovery.";
    }
    if (statusCode === 403) {
        return "Access to check your saved checkout was denied. Sign in with the customer account used for checkout and retry recovery.";
    }
    if (statusCode >= 500) {
        return "The server encountered an error while checking your saved checkout. Your attempt was kept; retry recovery in a moment.";
    }
    const detail = checkoutErrorMessage(error);
    return `${detail} Your attempt was kept; retry recovery before starting another checkout.`;
};

const runIntentRazorpayCheckout = async (intent) => {
    const orderResponse = await createRazorpayOrderForIntent(intent.id);
    if (!orderResponse?.success || !orderResponse.checkout) {
        throw new Error(orderResponse?.message || "Secure payment could not be prepared.");
    }
    const checkout = validateRazorpayCheckoutOrder(orderResponse.checkout);
    const Razorpay = await loadRazorpayCheckoutSdk();

    return new Promise((resolve) => {
        const finishSession = createPaymentSessionGuard();
        const closeOnce = (result) => {
            if (finishSession()) resolve(result);
        };
        const checkoutWindow = new Razorpay(buildRazorpayCheckoutOptions(
            checkout,
            { id: `Checkout Intent ${intent.id}` },
            {
                onSuccess: async (paymentDetails) => {
                    if (!finishSession()) return;
                    try {
                        const result = await verifyRazorpayIntentPayment(intent.id, paymentDetails);
                        if (result?.success && isValidCheckoutOrderId(result.order?.id)) {
                            resolve({ type: "order", order: result.order });
                        } else if (result?.success && result.disposition === "wallet_credited") {
                            resolve({
                                type: "wallet-compensation",
                                intentTerminal: true,
                                message: "Payment was captured, but no Order was created. The verified amount was credited to your Wallet because the items could not be fulfilled.",
                            });
                        } else if (result?.success && result.disposition === "reconciliation_required") {
                            resolve({
                                type: "reconciliation",
                                message: "Payment requires reconciliation. No Order was confirmed; keep this checkout attempt and do not submit another payment.",
                            });
                        } else if (result?.success && result.disposition === "inventory_committed") {
                            resolve({
                                type: "pending",
                                intentTerminal: true,
                                message: "Payment was verified and fulfilment completed, but Order details were not returned. Check My Orders for the confirmed Order.",
                            });
                        } else {
                            resolve({
                                type: "pending",
                                message: result?.message || "Payment verification is not final yet. Your checkout attempt is still available; do not start another payment.",
                            });
                        }
                    } catch (error) {
                        resolve({ type: "error", error });
                    }
                },
                onDismiss: () => closeOnce({
                    type: "dismissed",
                    message: "Payment was cancelled. You can try again. Your checkout Intent remains active and the cart was not changed.",
                }),
            },
        ));
        checkoutWindow.on("payment.failed", () => closeOnce({
            type: "failed",
            message: "Payment failed. Please try again. Your checkout Intent remains active; retry payment from this checkout.",
        }));
        checkoutWindow.open();
    });
};

export default function CheckoutPage() {
    const location = useLocation();
    const navigate = useNavigate();
    const { cart, loading: cartLoading, error: cartError, refreshCart } = useCart();
    const isBuyNowQuery = new URLSearchParams(location.search || "").get("mode") === "buy-now";
    const [buyNowSelection] = useState(() => (isBuyNowQuery ? getBuyNowSelection() : null));
    const isBuyNowMode = isBuyNowQuery;
    const buyNowRequestKey = isBuyNowMode && buyNowSelection?.slug
        ? `${buyNowSelection.productId ?? ""}:${buyNowSelection.slug}`
        : "";
    const [buyNowState, setBuyNowState] = useState({ key: "", product: null, error: "" });
    const buyNowProduct = buyNowRequestKey && buyNowState.key === buyNowRequestKey
        ? buyNowState.product
        : null;
    const buyNowLoading = Boolean(buyNowRequestKey) && buyNowState.key !== buyNowRequestKey;
    const buyNowError = !isBuyNowMode
        ? ""
        : !buyNowSelection?.slug
            ? "No Buy Now product is selected. Choose a product from the shop to continue."
            : (buyNowState.key === buyNowRequestKey ? buyNowState.error : "");
    const [addresses, setAddresses] = useState([]);
    const [selectedAddressId, setSelectedAddressId] = useState("");
    const [shipping, setShipping] = useState(null);
    const [addressesLoading, setAddressesLoading] = useState(true);
    const [shippingLoading, setShippingLoading] = useState(true);
    const [addressesError, setAddressesError] = useState("");
    const [shippingError, setShippingError] = useState("");
    const [submitError, setSubmitError] = useState("");
    const [paymentMethod, setPaymentMethod] = useState("razorpay");
    const [walletSummary, setWalletSummary] = useState(null);
    const [walletLoading, setWalletLoading] = useState(true);
    const [walletError, setWalletError] = useState("");
    const [walletRetryKey, setWalletRetryKey] = useState(0);
    const [walletContributionInput, setWalletContributionInput] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const [activeIntent, setActiveIntent] = useState(null);
    const [recoveryStatus, setRecoveryStatus] = useState("checking");
    const [recoveryMessage, setRecoveryMessage] = useState("");
    const [recoveryRetryKey, setRecoveryRetryKey] = useState(0);
    const [cancellingIntent, setCancellingIntent] = useState(false);
    const [cancelMessage, setCancelMessage] = useState("");
    const [createdOrder, setCreatedOrder] = useState(null);
    const [appliedCoupon, setAppliedCoupon] = useState(null);
    const [recoveredCouponCode, setRecoveredCouponCode] = useState("");
    const [savedCouponCode, setSavedCouponCode] = useState(() => getSavedCouponCode());
    const [manualCouponApplying, setManualCouponApplying] = useState(false);
    const [autoCouponResolvedKey, setAutoCouponResolvedKey] = useState("");
    const [couponError, setCouponError] = useState("");
    const [couponMessage, setCouponMessage] = useState("");
    const submissionLock = useRef(false);
    const cancellationLock = useRef(false);
    const isBuyNowModeRef = useRef(isBuyNowMode);
    const couponContextKeyRef = useRef("");
    const resolvedAutoPreviewKeyRef = useRef("");
    const hasActiveIntent = isActiveCheckoutIntent(activeIntent);

    const persistCouponCode = useCallback((code) => {
        const normalized = typeof code === "string" ? code.trim().toUpperCase() : "";
        saveCouponCode(normalized);
        setSavedCouponCode(normalized);
    }, []);

    const removeSavedCouponCode = useCallback(() => {
        clearSavedCouponCode();
        setSavedCouponCode("");
        resolvedAutoPreviewKeyRef.current = "";
        setAutoCouponResolvedKey("");
    }, []);

    useEffect(() => {
        isBuyNowModeRef.current = isBuyNowMode;
    }, [isBuyNowMode]);

    const loadAddresses = useCallback(async () => {
        setAddressesLoading(true);
        setAddressesError("");
        try {
            const result = await getCheckoutAddresses();
            setAddresses(result);
            setSelectedAddressId((current) => current || initialAddressId(result));
        } catch (error) {
            setAddressesError(checkoutErrorMessage(error));
        } finally {
            setAddressesLoading(false);
        }
    }, []);

    const loadShipping = useCallback(async () => {
        setShippingLoading(true);
        setShippingError("");
        try {
            setShipping(await getCheckoutShipping());
        } catch (error) {
            setShippingError(checkoutErrorMessage(error));
        } finally {
            setShippingLoading(false);
        }
    }, []);

    useEffect(() => {
        if (!buyNowRequestKey || !buyNowSelection?.slug) return undefined;
        const controller = new AbortController();
        let active = true;
        getCustomerProduct(buyNowSelection.slug, { signal: controller.signal })
            .then((response) => {
                if (!active) return;
                if (!response?.success || !response.product || Number(response.product.id) !== Number(buyNowSelection.productId)) {
                    throw new Error(response?.message || "The selected Buy Now product could not be loaded.");
                }
                setBuyNowState({ key: buyNowRequestKey, product: response.product, error: "" });
            })
            .catch((error) => {
                if (!active || controller.signal.aborted) return;
                setBuyNowState({ key: buyNowRequestKey, product: null, error: checkoutErrorMessage(error) });
            });
        return () => {
            active = false;
            controller.abort();
        };
    }, [buyNowRequestKey, buyNowSelection?.productId, buyNowSelection?.slug]);

    useEffect(() => {
        let active = true;
        getCheckoutAddresses()
            .then((result) => {
                if (!active) return;
                setAddresses(result);
                setSelectedAddressId((current) => current || initialAddressId(result));
            })
            .catch((error) => {
                if (active) setAddressesError(checkoutErrorMessage(error));
            })
            .finally(() => {
                if (active) setAddressesLoading(false);
            });
        getCheckoutShipping()
            .then((amount) => {
                if (active) setShipping(amount);
            })
            .catch((error) => {
                if (active) setShippingError(checkoutErrorMessage(error));
            })
            .finally(() => {
                if (active) setShippingLoading(false);
            });
        getWalletSummary()
            .then((response) => {
                if (!active) return;
                if (!response?.success || !response.wallet) {
                    throw new Error(response?.message || "Wallet balance could not be loaded.");
                }
                setWalletSummary(response.wallet);
                setWalletError("");
            })
            .catch((error) => {
                if (active) setWalletError(checkoutErrorMessage(error));
            })
            .finally(() => {
                if (active) setWalletLoading(false);
            });
        return () => { active = false; };
    }, [walletRetryKey]);

    useEffect(() => {
        let active = true;
        Promise.resolve().then(async () => {
            if (!active) return;
            let savedAttempt;
            try {
                savedAttempt = getPersistedCheckoutAttempt();
            } catch (error) {
                if (!active) return;
                setRecoveryStatus("blocked");
                setRecoveryMessage(checkoutErrorMessage(error));
                return;
            }
            if (!savedAttempt) {
                setRecoveryStatus("none");
                setRecoveryMessage("");
                return;
            }

            setRecoveryStatus("checking");
            setRecoveryMessage("");
            setSelectedAddressId(String(savedAttempt.request.deliveryAddressId));
            setPaymentMethod(savedAttempt.request.paymentMethod);
            setWalletContributionInput(savedAttempt.request.walletAmountInclusive || "");
            setRecoveredCouponCode(savedAttempt.request.couponCode || "");

            try {
                const response = await getCheckoutAttemptStatus(savedAttempt.idempotencyKey);
                if (!active) return;
                if (!isCheckoutAttemptScopeCurrent(savedAttempt)) {
                    setRecoveryStatus("blocked");
                    setRecoveryMessage("Your signed-in account changed during checkout recovery. Retry recovery for the current account.");
                    return;
                }
                const latestAttempt = getPersistedCheckoutAttempt();
                if (latestAttempt && latestAttempt.idempotencyKey !== savedAttempt.idempotencyKey) {
                    setRecoveryStatus("blocked");
                    setRecoveryMessage("A newer checkout attempt replaced the saved attempt. Retry recovery before continuing.");
                    return;
                }
                if (response?.success !== true || typeof response.state !== "string") {
                    setRecoveryStatus("blocked");
                    setRecoveryMessage(response?.message || "We received an unexpected response while checking your saved checkout. Your attempt was kept; retry recovery before starting another checkout.");
                    return;
                }

                if (response.state === "order_created") {
                    if (!isValidCheckoutOrderId(response.order?.id)) {
                        setRecoveryStatus("blocked");
                        setRecoveryMessage("An order was reported for this checkout, but its details were incomplete. Your attempt was kept; retry recovery or check My Orders.");
                        return;
                    }
                    try {
                        clearPersistedCheckoutAttempt(savedAttempt.idempotencyKey);
                    } catch {
                        // The Order is confirmed on the server; still complete recovery navigation.
                    }
                    clearSavedCouponCode();
                    setSavedCouponCode("");
                    if (isBuyNowModeRef.current) clearBuyNowSelection();
                    setAppliedCoupon(null);
                    setRecoveredCouponCode("");
                    setRecoveryStatus("completed");
                    setCreatedOrder(response.order);
                    navigate(`/orders/${response.order.id}`, {
                        replace: true,
                        state: { orderCreated: true },
                    });
                    if (!isBuyNowModeRef.current) refreshCart().catch(() => {});
                    return;
                }
                if (response.state === "wallet_credited") {
                    let cleared = false;
                    try {
                        cleared = clearPersistedCheckoutAttempt(savedAttempt.idempotencyKey);
                    } catch {
                        cleared = false;
                    }
                    if (!cleared && latestAttempt?.idempotencyKey === savedAttempt.idempotencyKey) {
                        setRecoveryStatus("blocked");
                        setRecoveryMessage("Your captured payment was credited to your Wallet, but the saved attempt could not be cleared from browser storage. Retry recovery or enable browser storage.");
                        return;
                    }
                    clearSavedCouponCode();
                    setSavedCouponCode("");
                    if (isBuyNowModeRef.current) clearBuyNowSelection();
                    setAppliedCoupon(null);
                    setRecoveredCouponCode("");
                    setActiveIntent(null);
                    setRecoveryStatus("completed");
                    setRecoveryMessage(response.message || "Your captured payment was credited to your Wallet. No Order was created.");
                    return;
                }
                if (response.state === "active_intent") {
                    const intentId = Number(response.intent?.id);
                    if (
                        !latestAttempt
                        || latestAttempt.idempotencyKey !== savedAttempt.idempotencyKey
                        || !Number.isSafeInteger(intentId)
                        || intentId <= 0
                        || response.intent?.status !== "active"
                    ) {
                        setRecoveryStatus("blocked");
                        setRecoveryMessage("The saved checkout changed while recovery was running. Retry recovery before starting another checkout.");
                        return;
                    }
                    let intentIdPersisted = false;
                    try {
                        intentIdPersisted = persistRecoveredCheckoutIntentId(
                            savedAttempt.idempotencyKey,
                            intentId,
                        );
                    } catch {
                        intentIdPersisted = false;
                    }
                    if (!intentIdPersisted) {
                        setRecoveryStatus("blocked");
                        setRecoveryMessage("The active checkout was found, but its saved attempt could not be updated. Retry recovery before starting another checkout.");
                        return;
                    }
                    setActiveIntent(response.intent);
                    setRecoveryStatus("active");
                    setRecoveryMessage("");
                    return;
                }
                if (
                    response.state === "not_found"
                    || response.state === "expired"
                    || response.state === "stock_unavailable"
                ) {
                    let cleared = false;
                    try {
                        cleared = clearPersistedCheckoutAttempt(savedAttempt.idempotencyKey);
                    } catch {
                        cleared = false;
                    }
                    if (!cleared && latestAttempt?.idempotencyKey === savedAttempt.idempotencyKey) {
                        setRecoveryStatus("blocked");
                        setRecoveryMessage("The saved checkout is no longer active, but browser storage could not be cleared. Enable browser storage and retry recovery.");
                        return;
                    }
                    setActiveIntent(null);
                    setRecoveredCouponCode("");
                    setRecoveryStatus("none");
                    if (response.state === "expired") {
                        setRecoveryMessage(response.message || "The saved checkout was already cancelled. You can start a new checkout.");
                    } else if (response.state === "stock_unavailable") {
                        setRecoveryMessage(response.message || "Stock was unavailable before payment completed. No Order was created. Review your cart and start a new checkout.");
                    } else {
                        setRecoveryMessage("Your previous checkout attempt was not created. You can review your details and start a new checkout.");
                    }
                    return;
                }
                if (response.state === "reconciliation_required") {
                    setActiveIntent(null);
                    setRecoveryStatus("blocked");
                    setRecoveryMessage(response.message || "This payment needs reconciliation. Do not start another checkout; retry recovery or contact support.");
                    return;
                }
                setRecoveryStatus("blocked");
                setRecoveryMessage(response.message || "We could not confirm the saved checkout outcome. Your attempt was kept; retry recovery before starting another checkout.");
            } catch (error) {
                if (!active) return;
                if (!isCheckoutAttemptScopeCurrent(savedAttempt)) {
                    setRecoveryStatus("blocked");
                    setRecoveryMessage("Your signed-in account changed during checkout recovery. Retry recovery for the current account.");
                    return;
                }
                setRecoveryStatus("blocked");
                setRecoveryMessage(checkoutRecoveryErrorMessage(error));
            }
        });
        return () => { active = false; };
    }, [navigate, recoveryRetryKey, refreshCart]);

    const buyNowItems = useMemo(() => {
        if (!isBuyNowMode || !buyNowSelection || !buyNowProduct) return [];
        const unitPrice = Number(buyNowProduct.final_price ?? buyNowProduct.selling_price ?? buyNowProduct.price);
        const baseSellingPrice = Number(buyNowProduct.selling_price ?? buyNowProduct.price);
        const origPrice = Number(buyNowProduct.price);
        const qty = Number(buyNowSelection.quantity);
        if (!Number.isFinite(unitPrice) || !Number.isSafeInteger(qty) || qty <= 0) return [];
        const offerUnitDiscount = Number(buyNowProduct.active_offer?.discount_amount ?? 0);
        const offerDiscountTotal = Number.isFinite(offerUnitDiscount) && offerUnitDiscount > 0
            ? offerUnitDiscount * qty
            : Math.max(baseSellingPrice - unitPrice, 0) * qty;
        return [{
            id: `buy-now-${buyNowProduct.id}`,
            product: buyNowProduct,
            unit_price: unitPrice.toFixed(2),
            final_price: unitPrice.toFixed(2),
            base_selling_price: Number.isFinite(baseSellingPrice) ? baseSellingPrice.toFixed(2) : unitPrice.toFixed(2),
            original_unit_price: Number.isFinite(origPrice) ? origPrice.toFixed(2) : unitPrice.toFixed(2),
            offer_discount_total: offerDiscountTotal.toFixed(2),
            active_offer: buyNowProduct.active_offer || null,
            quantity: qty,
            item_subtotal: (unitPrice * qty).toFixed(2),
        }];
    }, [buyNowProduct, buyNowSelection, isBuyNowMode]);
    const buyNowRequestItem = useMemo(() => (
        isBuyNowMode && buyNowSelection
            ? { productId: buyNowSelection.productId, quantity: buyNowSelection.quantity }
            : null
    ), [buyNowSelection, isBuyNowMode]);
    const items = isBuyNowMode ? buyNowItems : (Array.isArray(cart?.items) ? cart.items : []);
    const subtotal = isBuyNowMode
        ? (buyNowItems.length === 1 ? buyNowItems[0].item_subtotal : null)
        : cart?.total;
    const hasCartItems = items.length > 0;
    const hasIntentSnapshot = Boolean(
        hasActiveIntent
        && Number.isSafeInteger(activeIntent?.id)
        && activeIntent.id > 0
        && typeof activeIntent?.status === "string"
        && activeIntent.status.trim() !== ""
        && typeof activeIntent?.payment_method === "string"
        && activeIntent.payment_method.trim() !== ""
        && decimalToPaise(activeIntent?.items_subtotal_inclusive) !== null
        && typeof activeIntent?.coupon_code_snapshot === "string"
        && decimalToPaise(activeIntent?.coupon_discount_inclusive) !== null
        && decimalToPaise(activeIntent?.shipping_amount_inclusive) !== null
        && decimalToPaise(activeIntent?.wallet_amount_inclusive) !== null
        && decimalToPaise(activeIntent?.razorpay_amount_inclusive) !== null
        && typeof activeIntent?.currency === "string"
        && activeIntent.currency.trim() !== "",
    );
    const hasIncompleteActiveIntent = hasActiveIntent && !hasIntentSnapshot;

    const cartItemsForSignature = Array.isArray(cart?.items) ? cart.items : null;
    const cartOriginalSubtotal = cart?.original_subtotal ?? "";
    const cartProductDiscountTotal = cart?.product_discount_total ?? "";
    const cartOfferDiscountTotal = cart?.offer_discount_total ?? "";
    const buyNowProductId = buyNowRequestItem?.productId ?? "";
    const buyNowQuantity = buyNowRequestItem?.quantity ?? "";
    const couponContextKey = useMemo(() => {
        if (isBuyNowMode) {
            return `buy-now:${buyNowProductId}:${buyNowQuantity}:${subtotal ?? ""}`;
        }
        const itemSignature = (cartItemsForSignature || [])
            .map((item) => {
                const productIdentity = item?.product?.id ?? item?.product_id ?? `missing:${item?.id ?? ""}`;
                return `${String(productIdentity)}:${String(item?.quantity ?? "")}`;
            })
            .sort()
            .join(",");
        return [
            "cart",
            itemSignature,
            String(cartOriginalSubtotal),
            String(cartProductDiscountTotal),
            String(cartOfferDiscountTotal),
            String(subtotal ?? ""),
        ].join("|");
    }, [
        buyNowProductId,
        buyNowQuantity,
        cartItemsForSignature,
        cartOfferDiscountTotal,
        cartOriginalSubtotal,
        cartProductDiscountTotal,
        isBuyNowMode,
        subtotal,
    ]);
    const canAutoPreviewCoupon = Boolean(
        (isBuyNowMode || cart)
        && hasCartItems
        && !hasActiveIntent
        && recoveryStatus !== "checking"
        && recoveryStatus !== "blocked",
    );
    const autoPreviewContextKey = canAutoPreviewCoupon ? couponContextKey : "";
    const autoPreviewRequestKey = autoPreviewContextKey && savedCouponCode
        ? `${autoPreviewContextKey}::${savedCouponCode}`
        : "";
    const autoCouponApplying = Boolean(
        autoPreviewRequestKey
        && autoCouponResolvedKey !== autoPreviewRequestKey
        && !manualCouponApplying
        && !(appliedCoupon && appliedCoupon.contextKey === couponContextKey),
    );
    const couponApplying = manualCouponApplying || autoCouponApplying;

    useEffect(() => {
        couponContextKeyRef.current = autoPreviewContextKey;
    }, [autoPreviewContextKey]);

    useEffect(() => {
        if (!autoPreviewRequestKey || !savedCouponCode) {
            return undefined;
        }
        if (resolvedAutoPreviewKeyRef.current === autoPreviewRequestKey) {
            return undefined;
        }

        const controller = new AbortController();
        let active = true;
        previewCoupon(savedCouponCode, { signal: controller.signal }, buyNowRequestItem)
            .then((response) => {
                if (!active) return;
                if (!response?.success || !response.coupon?.code) {
                    throw new Error(response?.message || "Coupon could not be validated.");
                }
                setAppliedCoupon({
                    code: response.coupon.code,
                    discountAmount: response.coupon.discount_amount,
                    summary: response.summary,
                    cartTotal: subtotal,
                    contextKey: autoPreviewContextKey,
                });
                setCouponError("");
            })
            .catch((requestError) => {
                if (
                    !active
                    || requestError?.name === "CanceledError"
                    || requestError?.code === "ERR_CANCELED"
                ) return;
                removeSavedCouponCode();
                setAppliedCoupon(null);
                setCouponMessage("");
                setCouponError(couponErrorMessage(requestError));
            })
            .finally(() => {
                if (active) {
                    resolvedAutoPreviewKeyRef.current = autoPreviewRequestKey;
                    setAutoCouponResolvedKey(autoPreviewRequestKey);
                }
            });
        return () => {
            active = false;
            controller.abort();
        };
    }, [
        autoPreviewContextKey,
        autoPreviewRequestKey,
        buyNowRequestItem,
        removeSavedCouponCode,
        savedCouponCode,
        subtotal,
    ]);

    const handleApplyCoupon = async (code) => {
        if (couponApplying || hasActiveIntent || recoveryStatus === "checking" || recoveryStatus === "blocked") {
            return false;
        }
        const requestContextKey = autoPreviewContextKey;
        const requestSubtotal = subtotal;
        setManualCouponApplying(true);
        setCouponError("");
        setCouponMessage("");
        try {
            const response = await previewCoupon(code, {}, buyNowRequestItem);
            if (!response?.success || !response.coupon?.code) {
                throw new Error(response?.message || "Coupon could not be applied.");
            }
            const normalizedCode = response.coupon.code.trim().toUpperCase();
            const isContextCurrent = couponContextKeyRef.current === requestContextKey;
            if (!isContextCurrent) {
                if (!couponContextKeyRef.current) {
                    setCouponMessage("Your checkout changed while applying this coupon. Review your checkout and apply it again.");
                    return false;
                }
                persistCouponCode(normalizedCode);
                setCouponError("");
                setCouponMessage(`Your cart changed. Re-checking coupon ${normalizedCode} for your updated total.`);
                return true;
            }
            persistCouponCode(normalizedCode);
            const resolvedKey = `${requestContextKey}::${normalizedCode}`;
            resolvedAutoPreviewKeyRef.current = resolvedKey;
            setAppliedCoupon({
                code: response.coupon.code,
                discountAmount: response.coupon.discount_amount,
                summary: response.summary,
                cartTotal: requestSubtotal,
                contextKey: requestContextKey,
            });
            setAutoCouponResolvedKey(resolvedKey);
            setCouponMessage(response.message || `Coupon ${response.coupon.code} applied.`);
            return true;
        } catch (requestError) {
            if (couponContextKeyRef.current === requestContextKey) {
                setCouponError(couponErrorMessage(requestError));
            }
            return false;
        } finally {
            setManualCouponApplying(false);
        }
    };

    const handleRemoveCoupon = () => {
        if (hasActiveIntent || recoveryStatus === "checking" || recoveryStatus === "blocked") return;
        removeSavedCouponCode();
        setAppliedCoupon(null);
        setCouponError("");
        setCouponMessage("Coupon removed.");
    };

    const validAppliedCoupon = !hasActiveIntent
        && appliedCoupon
        && appliedCoupon.contextKey === couponContextKey
        ? appliedCoupon
        : null;
    const summaryCoupon = hasIntentSnapshot
        ? (activeIntent.coupon_code_snapshot
            ? {
                code: activeIntent.coupon_code_snapshot,
                discountAmount: activeIntent.coupon_discount_inclusive,
            }
            : null)
        : (hasActiveIntent && recoveredCouponCode
            ? { code: recoveredCouponCode, discountAmount: "" }
            : validAppliedCoupon);
    const buyNowOriginalSubtotal = isBuyNowMode && buyNowItems.length === 1
        ? (Number(buyNowItems[0].original_unit_price) * buyNowItems[0].quantity).toFixed(2)
        : null;
    const buyNowProductDiscount = isBuyNowMode && buyNowItems.length === 1 && buyNowOriginalSubtotal !== null
        ? Math.max(Number(buyNowOriginalSubtotal) - (Number(buyNowItems[0].base_selling_price) * buyNowItems[0].quantity), 0)
        : 0;
    const buyNowOfferDiscount = isBuyNowMode && buyNowItems.length === 1
        ? Number(buyNowItems[0].offer_discount_total ?? 0)
        : 0;
    const summaryOriginalSubtotal = !hasIntentSnapshot
        ? (isBuyNowMode
            ? (validAppliedCoupon?.summary?.original_product_subtotal ?? buyNowOriginalSubtotal ?? subtotal)
            : (cart?.original_subtotal ?? validAppliedCoupon?.summary?.original_product_subtotal ?? subtotal))
        : activeIntent.items_subtotal_inclusive;
    const summaryProductDiscount = !hasIntentSnapshot
        ? (isBuyNowMode
            ? Number(validAppliedCoupon?.summary?.product_discount_total ?? buyNowProductDiscount)
            : Number(cart?.product_discount_total ?? validAppliedCoupon?.summary?.product_discount_total ?? 0))
        : 0;
    const hasSummaryProductDiscount = Number.isFinite(summaryProductDiscount) && summaryProductDiscount > 0;
    const summaryOfferDiscount = !hasIntentSnapshot
        ? (isBuyNowMode
            ? Number(validAppliedCoupon?.summary?.offer_discount_total ?? buyNowOfferDiscount)
            : Number(cart?.offer_discount_total ?? validAppliedCoupon?.summary?.offer_discount_total ?? 0))
        : 0;
    const hasSummaryOfferDiscount = Number.isFinite(summaryOfferDiscount) && summaryOfferDiscount > 0;
    const summaryShipping = hasIntentSnapshot
        ? activeIntent.shipping_amount_inclusive
        : (validAppliedCoupon?.summary?.shipping_amount_inclusive ?? shipping);
    const intentItemsSubtotal = hasIntentSnapshot ? activeIntent.items_subtotal_inclusive : null;
    const intentShippingAmount = hasIntentSnapshot ? activeIntent.shipping_amount_inclusive : null;
    const intentCouponDiscount = hasIntentSnapshot ? activeIntent.coupon_discount_inclusive : null;
    const previewEstimatedTotalBeforeWallet = validAppliedCoupon?.summary?.estimated_total_before_wallet;
    const totalPaise = useMemo(() => {
        if (hasIntentSnapshot) {
            const base = checkoutTotalPaise(
                intentItemsSubtotal,
                intentShippingAmount,
            );
            const discount = decimalToPaise(intentCouponDiscount) || 0;
            return base === null ? null : Math.max(base - discount, 0);
        }
        if (previewEstimatedTotalBeforeWallet !== undefined) {
            return decimalToPaise(previewEstimatedTotalBeforeWallet);
        }
        return checkoutTotalPaise(subtotal, shipping);
    }, [
        hasIntentSnapshot,
        intentCouponDiscount,
        intentItemsSubtotal,
        intentShippingAmount,
        previewEstimatedTotalBeforeWallet,
        shipping,
        subtotal,
    ]);
    const walletContribution = useMemo(
        () => parseWalletContributionPaise(walletContributionInput),
        [walletContributionInput],
    );
    const walletAvailablePaise = useMemo(
        () => parseWalletContributionPaise(walletSummary?.available_balance).amountPaise,
        [walletSummary?.available_balance],
    );
    const walletOnlyEligible = Boolean(
        walletSummary
        && !walletLoading
        && !walletError
        && walletCanCoverCheckout(walletSummary.available_balance, totalPaise),
    );
    const walletContributionError = checkoutWalletContributionError({
        paymentMethod,
        contributionPaise: walletContribution.amountPaise,
        contributionError: walletContribution.error,
        totalPaise,
        availableBalancePaise: walletAvailablePaise,
        walletLoaded: Boolean(walletSummary) && !walletLoading && !walletError,
        hasActiveIntent,
    });
    const appliedWalletContributionPaise = walletContributionError ? 0 : walletContribution.amountPaise || 0;
    const codPayablePaise = totalPaise === null
        ? null
        : Math.max(totalPaise - appliedWalletContributionPaise, 0);
    const codEligible = isCodEligible(codPayablePaise);
    const razorpayPayablePaise = totalPaise === null || walletContributionError
        ? totalPaise
        : Math.max(totalPaise - appliedWalletContributionPaise, 0);
    const unavailableItems = items.some((item) => (
        !item.product || item.product.availability === "out_of_stock"
    ));
    const selectedAddress = addresses.find((address) => String(address.id) === selectedAddressId);
    const confirmation = createdOrder ? checkoutCreationConfirmation(createdOrder) : null;
    const canSubmit = Boolean(
        selectedAddressId
        && paymentMethod
        && !addressesLoading
        && !shippingLoading
        && !shippingError
        && shipping !== null
        && totalPaise !== null
        && !unavailableItems
        && !submitting
        && !cancellingIntent
        && !createdOrder,
    )
        && (paymentMethod !== "cod" || codEligible)
        && (paymentMethod !== "wallet" || walletOnlyEligible)
        && recoveryStatus !== "checking"
        && recoveryStatus !== "blocked"
        && !(hasActiveIntent && paymentMethod === "cod")
        && !hasIncompleteActiveIntent
        && !walletContributionError;

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (recoveryStatus === "checking" || recoveryStatus === "blocked") {
            setSubmitError("Resolve the saved checkout attempt before starting another checkout.");
            return;
        }
        if (paymentMethod === "wallet" && !walletOnlyEligible) {
            setSubmitError("Your available Wallet balance does not cover the full estimated total. Refresh your Wallet balance or choose another payment method.");
            return;
        }
        if (walletContributionError) {
            setSubmitError(walletContributionError);
            return;
        }
        if (paymentMethod === "cod" && !codEligible) {
            setSubmitError("Cash on Delivery is available only for orders with a payable amount of ₹10,000 or less after Wallet contribution.");
            return;
        }
        if (hasActiveIntent && paymentMethod === "cod") {
            setSubmitError("Cancel the active Razorpay checkout using Back to Checkout before changing payment methods.");
            return;
        }
        if (!canSubmit || submissionLock.current || cancellationLock.current) return;
        setSubmitError("");
        setCancelMessage("");
        setSubmitting(true);
        try {
            const outcome = await submitCheckoutOnce(submissionLock, async () => {
                const checkoutRequest = {
                    deliveryAddressId: selectedAddressId,
                    paymentMethod,
                };
                if (buyNowRequestItem) {
                    checkoutRequest.buyNowItem = buyNowRequestItem;
                }
                if (validAppliedCoupon?.code) {
                    checkoutRequest.couponCode = validAppliedCoupon.code;
                }
                if (["razorpay", "cod"].includes(paymentMethod) && walletContribution.amountPaise > 0) {
                    checkoutRequest.walletAmountInclusive = (walletContribution.amountPaise / 100).toFixed(2);
                    if (paymentMethod === "cod" && !buyNowRequestItem) {
                        checkoutRequest.cartSnapshot = items.map((item) => ({
                            productId: item.product?.id,
                            quantity: item.quantity,
                        }));
                    }
                } else if (paymentMethod === "wallet" && totalPaise !== null) {
                    checkoutRequest.walletAmountInclusive = (totalPaise / 100).toFixed(2);
                }
                const response = paymentMethod === "razorpay"
                    ? await createCheckoutIntent(checkoutRequest)
                    : await createCheckoutOrder(checkoutRequest);
                if (response?.success && response.disposition === "wallet_credited") {
                    return {
                        type: "wallet-compensation",
                        message: response.message
                            || "Your captured payment was credited to your Wallet. No Order was created.",
                    };
                }
                if (response?.success && response.order?.id) {
                    return { type: "order", order: response.order };
                }
                if (!response?.success) {
                    throw new Error(response?.message || "Checkout could not be started.");
                }
                if (!response.intent?.id) {
                    throw new Error(response?.message || "The backend did not return a Checkout Intent.");
                }
                if (response.intent.status === "active") setActiveIntent(response.intent);
                if (paymentMethod === "wallet") {
                    return {
                        type: "pending",
                        message: response.message
                            || "Wallet checkout is not confirmed yet. No Order was created and Razorpay was not started. Retry this saved checkout before starting another attempt.",
                    };
                }
                return runIntentRazorpayCheckout(response.intent);
            });
            if (!outcome) return;
            if (outcome.intentTerminal) setActiveIntent(null);
            if (outcome.type === "order" && isValidCheckoutOrderId(outcome.order?.id)) {
                removeSavedCouponCode();
                if (isBuyNowMode) clearBuyNowSelection();
                setAppliedCoupon(null);
                setRecoveredCouponCode("");
                setCreatedOrder(outcome.order);
                navigate(`/orders/${outcome.order.id}`, {
                    replace: true,
                    state: { orderCreated: true },
                });
                if (!isBuyNowMode) {
                    refreshCart().catch(() => {
                        // The Order is durable; a failed cart refresh must not imply otherwise.
                    });
                }
                return;
            }
            if (outcome.type === "wallet-compensation") {
                removeSavedCouponCode();
                if (isBuyNowMode) clearBuyNowSelection();
                setAppliedCoupon(null);
                setRecoveredCouponCode("");
            }
            if (outcome.type === "dismissed" || outcome.type === "failed") {
                const couponToKeep = validAppliedCoupon?.code || recoveredCouponCode || savedCouponCode || getSavedCouponCode();
                if (couponToKeep) persistCouponCode(couponToKeep);
            }
            if (outcome.type === "error") throw outcome.error;
            setSubmitError(outcome.message || "No Order was created. Your checkout attempt remains available.");
        } catch (error) {
            setSubmitError(checkoutSubmissionError(error));
        } finally {
            setSubmitting(false);
        }
    };

    const handleBackToCheckout = async () => {
        if (!activeIntent?.id || cancellationLock.current || submissionLock.current) return;
        const couponToKeep = (
            activeIntent.coupon_code_snapshot
            || recoveredCouponCode
            || validAppliedCoupon?.code
            || getSavedCouponCode()
        );
        cancellationLock.current = true;
        setCancellingIntent(true);
        setSubmitError("");
        setCancelMessage("");
        try {
            const response = await cancelCheckoutIntent(activeIntent.id);
            const cancellationConfirmed = (
                response?.success === true
                && String(response.intent?.id) === String(activeIntent.id)
                && response.intent?.status === "expired"
            );
            if (!cancellationConfirmed) {
                setSubmitError("We could not confirm that checkout was cancelled. Your saved attempt was kept; retry cancellation or resume this checkout.");
                return;
            }
            if (couponToKeep) persistCouponCode(couponToKeep);
            setActiveIntent(null);
            setRecoveredCouponCode("");
            setRecoveryStatus("none");
            setRecoveryMessage("");
            setCancelMessage("Checkout was cancelled. Your coupon, Wallet amount, and payment method were preserved so you can edit them and try again.");
        } catch {
            setSubmitError("We could not confirm that checkout was cancelled. Your saved attempt was kept; retry cancellation or resume this checkout.");
        } finally {
            cancellationLock.current = false;
            setCancellingIntent(false);
        }
    };

    if (!isBuyNowMode && !cartLoading && cart && items.length === 0 && !createdOrder) {
        return <Navigate to="/cart" replace />;
    }

    const cartUnavailable = !isBuyNowMode && cart && items.some((item) => !item.product);
    const itemHasNoStock = items.some((item) => item.product?.availability === "out_of_stock");

    return (
        <MainLayout>
            <main className="customer-checkout-page" aria-busy={cartLoading || buyNowLoading || submitting}>
                <header className="customer-checkout-heading">
                    <Link className="customer-checkout-back-to-cart" to={isBuyNowMode ? "/shop" : "/cart"}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        <span>{isBuyNowMode ? "Back to Shop" : "Back to Cart"}</span>
                    </Link>
                    <p className="customer-checkout-eyebrow">IDL FURNITURE &amp; DECOR</p>
                    <h1>{isBuyNowMode ? "Buy Now Checkout" : "Checkout"}</h1>
                    <p>{isBuyNowMode
                        ? "Confirm your delivery details for this single item. Your Cart remains unchanged."
                        : "Confirm your delivery details and payment method."}</p>
                </header>

                {createdOrder ? (
                    <section className="customer-checkout-result" role="status">
                        <h2>{confirmation.title}</h2>
                        <p>{confirmation.message}</p>
                        {createdOrder.order_number && <p>Order number: <strong>{createdOrder.order_number}</strong></p>}
                        <p>Order total: <strong>{formatPrice(createdOrder.payable_total_inclusive)}</strong></p>
                        <p>Shipping snapshot: {formatPrice(createdOrder.shipping_amount_inclusive)}</p>
                        <Link to="/shop">Continue shopping</Link>
                    </section>
                ) : isBuyNowMode && buyNowLoading ? (
                    <div className="customer-checkout-loading"><LoadingSpinner message="Loading Buy Now product…" /></div>
                ) : isBuyNowMode && (buyNowError || buyNowItems.length === 0) ? (
                    <section className="customer-checkout-alert" role="alert">
                        <p>{buyNowError || "Your Buy Now selection is unavailable."}</p>
                        {hasActiveIntent && (
                            <div className="customer-checkout-active-intent" role="status">
                                <p>
                                    Checkout Intent #{activeIntent.id} is still active. Cancel this checkout using Back to Checkout before starting a new checkout.
                                </p>
                                <button
                                    className="customer-checkout-back-button"
                                    type="button"
                                    onClick={handleBackToCheckout}
                                    disabled={cancellingIntent || submitting}
                                >
                                    {cancellingIntent ? "Cancelling checkout…" : "Back to Checkout"}
                                </button>
                            </div>
                        )}
                        {!hasActiveIntent && recoveryStatus === "blocked" && (
                            <div className="customer-checkout-inline-error" role="alert">
                                <p>{recoveryMessage}</p>
                                <button
                                    className="customer-checkout-retry"
                                    type="button"
                                    onClick={() => {
                                        setRecoveryStatus("checking");
                                        setRecoveryMessage("");
                                        setRecoveryRetryKey((value) => value + 1);
                                    }}
                                    disabled={submitting || cancellingIntent}
                                >Retry checkout recovery</button>
                            </div>
                        )}
                        {submitError && <p className="customer-checkout-inline-error" role="alert">{submitError}</p>}
                        {cancelMessage && <p className="customer-checkout-cancel-status" role="status">{cancelMessage}</p>}
                        <Link to="/shop">Return to Shop</Link>
                    </section>
                ) : !isBuyNowMode && cartLoading && !cart ? (
                    <div className="customer-checkout-loading"><LoadingSpinner message="Loading your cart…" /></div>
                ) : !isBuyNowMode && !cart ? (
                    <section className="customer-checkout-alert" role="alert">
                        <p>{cartError || "Your cart could not be loaded."}</p>
                        <button type="button" onClick={() => refreshCart().catch(() => {})}>Try again</button>
                    </section>
                ) : (
                    <form className="customer-checkout-layout" onSubmit={handleSubmit}>
                        <div className="customer-checkout-main">
                            <section className="customer-checkout-card" aria-labelledby="checkout-address-title">
                                <div className="customer-checkout-section-heading">
                                    <span>01</span><h2 id="checkout-address-title">Delivery address</h2>
                                </div>
                                {addressesLoading ? <p role="status">Loading saved addresses…</p> : addressesError ? (
                                    <div className="customer-checkout-alert" role="alert">
                                        <p>{addressesError}</p>
                                        <button type="button" onClick={() => loadAddresses()}>Try again</button>
                                    </div>
                                ) : addresses.length === 0 ? (
                                    <div className="customer-checkout-empty-address">
                                        <p>You need a saved address before placing an order.</p>
                                        <Link to="/addresses">Add an address</Link>
                                    </div>
                                ) : (
                                    <div className="customer-checkout-addresses">
                                        {addresses.map((address) => (
                                            <label
                                                className={`customer-checkout-address${selectedAddressId === String(address.id) ? " is-selected" : ""}`}
                                                key={address.id}
                                            >
                                                <input
                                                    type="radio"
                                                    name="delivery-address"
                                                    value={address.id}
                                                    checked={selectedAddressId === String(address.id)}
                                                    onChange={() => setSelectedAddressId(String(address.id))}
                                                />
                                                <span className="customer-checkout-address-copy">
                                                    <strong>{address.full_name}</strong>
                                                    {address.is_default && <span className="customer-checkout-default">Default</span>}
                                                    <span>{address.address_line_1}{address.address_line_2 ? `, ${address.address_line_2}` : ""}</span>
                                                    <span>{address.city}, {address.state} {address.postal_code}</span>
                                                    <span>{address.country} · {address.phone_number}</span>
                                                </span>
                                            </label>
                                        ))}
                                        <Link className="customer-checkout-manage-addresses" to="/addresses">Add or edit saved addresses</Link>
                                    </div>
                                )}
                            </section>

                            <section className="customer-checkout-card" aria-labelledby="checkout-items-title">
                                <div className="customer-checkout-section-heading">
                                    <span>02</span><h2 id="checkout-items-title">Order summary</h2>
                                </div>
                                {hasIntentSnapshot ? (
                                    <div className="customer-checkout-active-intent" role="status">
                                        <p>
                                            Order items are locked to Checkout Intent #{activeIntent.id}. Individual item lines and Offer snapshots are not returned by the checkout intent API, so current cart or Buy Now prices are not shown here.
                                        </p>
                                        <p>
                                            Use the Payment summary for the locked checkout totals, or cancel this checkout using Back to Checkout before changing items.
                                        </p>
                                    </div>
                                ) : hasIncompleteActiveIntent ? (
                                    <div className="customer-checkout-active-intent" role="status">
                                        <p>
                                            Checkout Intent #{activeIntent.id} is active ({activeIntent.status}), but its locked item snapshot was not included in this recovery response.
                                        </p>
                                        <p>
                                            Current cart or Buy Now items and prices are hidden so they are not confused with your locked checkout. Cancel this checkout using Back to Checkout or retry recovery before starting another checkout.
                                        </p>
                                    </div>
                                ) : (
                                    <>
                                        {isBuyNowMode && (
                                            <p className="customer-checkout-buy-now-note" role="status">
                                                Buy Now checkout — only this item will be ordered. Your Cart items remain unchanged.
                                            </p>
                                        )}
                                        <div className="customer-checkout-items">
                                            {items.map((item) => {
                                                const product = item.product || {};
                                                const images = Array.isArray(product.images) ? product.images : [];
                                                const image = images.find((candidate) => candidate.is_primary) || images[0];
                                                const imageUrl = getImageUrl(image?.image);
                                                return (
                                                    <article className="customer-checkout-item" key={item.id}>
                                                        <div className="customer-checkout-item-image">
                                                            {imageUrl
                                                                ? <img src={imageUrl} alt={image?.alt_text || product.name || "Product"} />
                                                                : <ImageOff aria-label="Product image unavailable" />}
                                                        </div>
                                                        <div className="customer-checkout-item-copy">
                                                            <h3>{product.name || "Product unavailable"}</h3>
                                                            <p>Quantity: {item.quantity}</p>
                                                            <p>{formatPrice(item.final_price ?? item.unit_price)} each · GST-inclusive</p>
                                                            {item.active_offer?.name && (
                                                                <p>
                                                                    Offer: <strong>{item.active_offer.name}</strong>
                                                                    {Number(item.offer_discount_total ?? 0) > 0
                                                                        ? ` (−${formatPrice(item.offer_discount_total)})`
                                                                        : ""}
                                                                </p>
                                                            )}
                                                        </div>
                                                        <strong>{formatPrice(item.item_subtotal)}</strong>
                                                    </article>
                                                );
                                            })}
                                        </div>
                                        {cartUnavailable && <p className="customer-checkout-inline-error" role="alert">A cart item is no longer available. Return to your cart to remove it.</p>}
                                        {itemHasNoStock && <p className="customer-checkout-inline-error" role="alert">An item is currently out of stock. Return to your cart to review it.</p>}
                                    </>
                                )}
                            </section>

                            <section className="customer-checkout-card" aria-labelledby="checkout-payment-title">
                                <div className="customer-checkout-section-heading">
                                    <span>03</span><h2 id="checkout-payment-title">Payment method</h2>
                                </div>
                                <div className="customer-checkout-payment-options">
                                    <label className={`customer-checkout-payment-option${paymentMethod === "cod" ? " is-selected" : ""}${!codEligible ? " is-disabled" : ""}`}>
                                        <input
                                            type="radio"
                                            name="payment-method"
                                            value="cod"
                                            checked={paymentMethod === "cod"}
                                            disabled={!codEligible || hasActiveIntent || recoveryStatus === "checking" || recoveryStatus === "blocked"}
                                            onChange={() => {
                                                if (!hasActiveIntent && codEligible) setPaymentMethod("cod");
                                            }}
                                        />
                                        <span><strong>Cash on Delivery</strong><small>{codEligible
                                            ? "Pay the remaining amount when your order is delivered."
                                            : "Cash on Delivery is available only for orders with a payable amount of ₹10,000 or less after Wallet contribution."}</small></span>
                                    </label>
                                    <label className={`customer-checkout-payment-option${paymentMethod === "wallet" ? " is-selected" : ""}${!walletOnlyEligible ? " is-disabled" : ""}`}>
                                        <input
                                            type="radio"
                                            name="payment-method"
                                            value="wallet"
                                            checked={paymentMethod === "wallet"}
                                            disabled={!walletOnlyEligible || hasActiveIntent || recoveryStatus === "checking" || recoveryStatus === "blocked"}
                                            onChange={() => {
                                                if (!hasActiveIntent && recoveryStatus !== "checking" && recoveryStatus !== "blocked" && walletOnlyEligible) {
                                                    setPaymentMethod("wallet");
                                                }
                                            }}
                                        />
                                        <span><strong>Pay fully with Wallet</strong><small>{hasIncompleteActiveIntent
                                            ? "Cancel the active checkout using Back to Checkout to review verified totals and Wallet eligibility."
                                            : walletOnlyEligible
                                                ? `Available Wallet balance covers ${formatPrice(totalPaise / 100)}.`
                                                : walletLoading
                                                    ? "Checking available Wallet balance…"
                                                    : walletError
                                                        ? "Wallet balance is unavailable. Retry loading it before choosing Wallet."
                                                        : `Available Wallet balance must cover the full ${totalPaise === null ? "checkout amount" : formatPrice(totalPaise / 100)}.`}</small></span>
                                    </label>
                                    <label className={`customer-checkout-payment-option${paymentMethod === "razorpay" ? " is-selected" : ""}`}>
                                        <input
                                            type="radio"
                                            name="payment-method"
                                            value="razorpay"
                                            checked={paymentMethod === "razorpay"}
                                            disabled={hasActiveIntent || recoveryStatus === "checking" || recoveryStatus === "blocked"}
                                            onChange={() => {
                                                if (!hasActiveIntent) setPaymentMethod("razorpay");
                                            }}
                                        />
                                        <span><strong>Razorpay Online Payment</strong><small>Payment is verified before your Order is created and stock is committed.</small></span>
                                    </label>
                                </div>
                                {paymentMethod !== "wallet" && (
                                    <section className="customer-checkout-wallet" aria-labelledby="checkout-wallet-heading">
                                        <div className="customer-checkout-wallet-heading">
                                            <div>
                                                <h3 id="checkout-wallet-heading">Use your Wallet</h3>
                                                <p>Available balance accounts for active checkout holds.</p>
                                            </div>
                                        </div>
                                        {walletLoading ? (
                                            <p role="status">Loading Wallet balance…</p>
                                        ) : walletError ? (
                                            <div className="customer-checkout-wallet-error" role="alert">
                                                <p>{walletError}</p>
                                                <button
                                                    type="button"
                                                    onClick={() => {
                                                        setWalletLoading(true);
                                                        setWalletError("");
                                                        setWalletRetryKey((value) => value + 1);
                                                    }}
                                                >Retry Wallet balance</button>
                                            </div>
                                        ) : walletSummary ? (
                                            <>
                                                <div className="customer-checkout-wallet-balances">
                                                    <span>Total balance <strong>{formatPrice(walletSummary.balance)}</strong></span>
                                                    <span>Available balance <strong>{formatPrice(walletSummary.available_balance)}</strong></span>
                                                </div>
                                                {(["razorpay", "cod"].includes(paymentMethod)) && <label className="customer-checkout-wallet-input">
                                                    <span>Wallet contribution {paymentMethod === "cod" ? "toward COD (optional)" : "(optional)"}</span>
                                                    <span className="customer-checkout-wallet-input-control">
                                                        <span aria-hidden="true">₹</span>
                                                        <input
                                                            type="text"
                                                            inputMode="decimal"
                                                            autoComplete="off"
                                                            value={walletContributionInput}
                                                            onChange={(event) => setWalletContributionInput(event.target.value)}
                                                            aria-invalid={Boolean(walletContributionError)}
                                                            aria-describedby="checkout-wallet-contribution-help checkout-wallet-contribution-error"
                                                            disabled={submitting || cancellingIntent || hasActiveIntent}
                                                        />
                                                    </span>
                                                </label>}
                                                {paymentMethod === "razorpay" ? <p id="checkout-wallet-contribution-help" className="customer-checkout-wallet-help">
                                                    Your Wallet amount is held while Razorpay payment is pending and debited only if the Order is created.
                                                </p> : <p id="checkout-wallet-contribution-help" className="customer-checkout-wallet-help">
                                                    The backend validates available Wallet funds and debits this amount atomically with Order creation and stock commitment.
                                                </p>}
                                                {(["razorpay", "cod"].includes(paymentMethod)) && walletContributionError && (
                                                    <p id="checkout-wallet-contribution-error" className="customer-checkout-inline-error" role="alert">
                                                        {walletContributionError}
                                                    </p>
                                                )}
                                            </>
                                        ) : null}
                                    </section>
                                )}
                            </section>
                        </div>

                        <aside className="customer-checkout-summary" aria-label="Payable summary">
                            <h2>Payment summary</h2>
                            {hasIncompleteActiveIntent ? (
                                <div className="customer-checkout-active-intent" role="status">
                                    <p>
                                        An existing checkout session (Checkout Intent #{activeIntent.id}, status: {activeIntent.status}) needs recovery or cancellation before starting another checkout.
                                    </p>
                                    <p>
                                        Locked pricing, coupon discount, and payable totals were not returned in this recovery response, so current cart prices are not shown here.
                                    </p>
                                </div>
                            ) : (
                                <>
                                    <div className="customer-checkout-summary-row">
                                        <span>{hasIntentSnapshot ? "Discounted product subtotal (after product & offer discounts)" : "Product subtotal (GST-inclusive)"}</span>
                                        <strong>{formatPrice(summaryOriginalSubtotal)}</strong>
                                    </div>
                                    {hasSummaryProductDiscount && (
                                        <div className="customer-checkout-summary-row is-discount">
                                            <span>Product discount</span>
                                            <strong>−{formatPrice(summaryProductDiscount)}</strong>
                                        </div>
                                    )}
                                    {hasSummaryOfferDiscount && (
                                        <div className="customer-checkout-summary-row is-discount">
                                            <span>Offer discount</span>
                                            <strong>−{formatPrice(summaryOfferDiscount)}</strong>
                                        </div>
                                    )}
                                    {summaryCoupon && (
                                        <div className="customer-checkout-summary-row is-discount">
                                            <span>Coupon ({summaryCoupon.code})</span>
                                            <strong>{summaryCoupon.discountAmount ? `−${formatPrice(summaryCoupon.discountAmount)}` : "Applied"}</strong>
                                        </div>
                                    )}
                                    <div className="customer-checkout-summary-row">
                                        <span>Shipping (GST-inclusive)</span>
                                        <strong>{!hasIntentSnapshot && shippingLoading ? "Loading…" : !hasIntentSnapshot && shippingError ? "Unavailable" : formatPrice(summaryShipping)}</strong>
                                    </div>
                                    <CouponSection
                                        appliedCoupon={summaryCoupon}
                                        applying={couponApplying}
                                        disabled={hasActiveIntent || submitting || cancellingIntent || recoveryStatus === "checking" || recoveryStatus === "blocked"}
                                        disabledNote={hasActiveIntent
                                            ? "Cancel the active checkout using Back to Checkout before changing your coupon."
                                            : ""}
                                        error={couponError}
                                        message={couponMessage}
                                        onApply={handleApplyCoupon}
                                        onRemove={handleRemoveCoupon}
                                        onClearFeedback={() => {
                                            setCouponError("");
                                            setCouponMessage("");
                                        }}
                                    />
                                    <div className="customer-checkout-summary-row">
                                        <span>{hasIntentSnapshot ? "Total before Wallet" : "Estimated total before Wallet"}</span>
                                        <strong>{totalPaise === null ? "Unavailable" : formatPrice(totalPaise / 100)}</strong>
                                    </div>
                                    {hasIntentSnapshot && Number(activeIntent.wallet_amount_inclusive) > 0 ? (
                                        <div className="customer-checkout-summary-row is-discount">
                                            <span>Wallet amount held</span>
                                            <strong>−{formatPrice(activeIntent.wallet_amount_inclusive)}</strong>
                                        </div>
                                    ) : (["razorpay", "cod"].includes(paymentMethod)) && walletContribution.amountPaise > 0 && !walletContributionError && (
                                        <div className="customer-checkout-summary-row is-discount">
                                            <span>Estimated Wallet contribution</span>
                                            <strong>−{formatPrice(walletContribution.amountPaise / 100)}</strong>
                                        </div>
                                    )}
                                    {hasIntentSnapshot ? (
                                        <div className="customer-checkout-grand-total">
                                            <span>{activeIntent.payment_method === "wallet" ? "Amount payable from Wallet" : "Estimated Razorpay payable"}</span>
                                            <strong>{formatPrice(activeIntent.payment_method === "wallet" ? activeIntent.wallet_amount_inclusive : activeIntent.razorpay_amount_inclusive)}</strong>
                                        </div>
                                    ) : paymentMethod === "razorpay" ? (
                                        <div className="customer-checkout-grand-total"><span>Estimated Razorpay payable</span><strong>{razorpayPayablePaise === null ? "Unavailable" : formatPrice(razorpayPayablePaise / 100)}</strong></div>
                                    ) : paymentMethod === "wallet" ? (
                                        <div className="customer-checkout-grand-total"><span>Estimated amount payable from Wallet</span><strong>{totalPaise === null ? "Unavailable" : formatPrice(totalPaise / 100)}</strong></div>
                                    ) : paymentMethod === "cod" && !walletContributionError ? (
                                        <div className="customer-checkout-grand-total"><span>Estimated COD payable after Wallet</span><strong>{codPayablePaise === null ? "Unavailable" : formatPrice(codPayablePaise / 100)}</strong></div>
                                    ) : (
                                        <div className="customer-checkout-grand-total"><span>Total payable</span><strong>{totalPaise === null ? "Unavailable" : formatPrice(totalPaise / 100)}</strong></div>
                                    )}
                                    <p className="customer-checkout-wallet-help">Estimates only. Final prices and Wallet availability are validated by the server.</p>
                                </>
                            )}
                            {shippingError && <p className="customer-checkout-inline-error" role="alert">{shippingError}</p>}
                            {shippingError && <button className="customer-checkout-retry" type="button" onClick={() => loadShipping()}>Retry shipping lookup</button>}
                            {submitError && <p className="customer-checkout-inline-error" role="alert">{submitError}</p>}
                            {cancelMessage && <p className="customer-checkout-cancel-status" role="status">{cancelMessage}</p>}
                            {recoveryStatus === "checking" && <p role="status">Checking your saved checkout before allowing a new attempt…</p>}
                            {recoveryMessage && recoveryStatus !== "blocked" && <p role="status">{recoveryMessage}</p>}
                            {recoveryStatus === "blocked" && (
                                <div className="customer-checkout-inline-error" role="alert">
                                    <p>{recoveryMessage}</p>
                                    <button
                                        className="customer-checkout-retry"
                                        type="button"
                                        onClick={() => {
                                            setRecoveryStatus("checking");
                                            setRecoveryMessage("");
                                            setRecoveryRetryKey((value) => value + 1);
                                        }}
                                        disabled={submitting || cancellingIntent}
                                    >Retry checkout recovery</button>
                                </div>
                            )}
                            {cartError && <p className="customer-checkout-inline-error" role="alert">{cartError}</p>}
                            {!hasIncompleteActiveIntent && paymentMethod === "cod" && !codEligible && <p className="customer-checkout-inline-error" role="alert">Cash on Delivery is available only for orders with a payable amount of ₹10,000 or less after Wallet contribution.</p>}
                            <button className="customer-checkout-submit" type="submit" disabled={!canSubmit}>
                                {submitting
                                    ? (paymentMethod === "cod" ? "Placing COD order…" : paymentMethod === "wallet" ? "Paying with Wallet…" : "Starting checkout…")
                                    : hasIncompleteActiveIntent
                                        ? "Cancel active checkout first"
                                        : hasActiveIntent && paymentMethod === "razorpay"
                                            ? "Retry payment"
                                            : paymentMethod === "cod"
                                                ? "Place COD order"
                                                : paymentMethod === "wallet"
                                                    ? "Place Wallet-paid order"
                                                    : "Continue to payment"}
                            </button>
                            {hasActiveIntent && (
                                <div className="customer-checkout-active-intent" role="status">
                                    <p>{hasIncompleteActiveIntent
                                        ? "Your existing checkout session is still active, but its locked pricing snapshot is unavailable. Cancel this checkout using Back to Checkout before starting a new checkout."
                                        : "Your current payment checkout is still active. Click Retry payment to try again, or explicitly cancel this checkout using Back to Checkout first to edit your coupon, Wallet amount, or payment method (your selections will be kept)."}</p>
                                    <button
                                        className="customer-checkout-back-button"
                                        type="button"
                                        onClick={handleBackToCheckout}
                                        disabled={cancellingIntent || submitting}
                                    >
                                        {cancellingIntent ? "Cancelling checkout…" : "Back to Checkout"}
                                    </button>
                                </div>
                            )}
                            <p className="customer-checkout-trust-copy">Your final total is calculated and validated securely by the server.</p>
                            {selectedAddress && <span className="customer-checkout-sr-only">Delivery to {selectedAddress.full_name}</span>}
                        </aside>
                    </form>
                )}
            </main>
        </MainLayout>
    );
}
