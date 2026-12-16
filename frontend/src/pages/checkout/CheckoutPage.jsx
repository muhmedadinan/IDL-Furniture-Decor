import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { ImageOff } from "lucide-react";

import LoadingSpinner from "../../components/common/LoadingSpinner";
import MainLayout from "../../components/layout/MainLayout";
import { useCart } from "../../context/CartContext.js";
import {
    createCheckoutOrder,
    getCheckoutAddresses,
    getCheckoutShipping,
} from "../../services/checkoutService.js";
import {
    checkoutCreationConfirmation,
    checkoutErrorMessage,
    checkoutTotalPaise,
    initialAddressId,
    isCodEligible,
    submitCheckoutOnce,
} from "../../utils/checkout.js";
import "./CheckoutPage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
});

const formatPrice = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "Price unavailable";
};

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

export default function CheckoutPage() {
    const navigate = useNavigate();
    const { cart, loading: cartLoading, error: cartError, refreshCart } = useCart();
    const [addresses, setAddresses] = useState([]);
    const [selectedAddressId, setSelectedAddressId] = useState("");
    const [shipping, setShipping] = useState(null);
    const [addressesLoading, setAddressesLoading] = useState(true);
    const [shippingLoading, setShippingLoading] = useState(true);
    const [addressesError, setAddressesError] = useState("");
    const [shippingError, setShippingError] = useState("");
    const [submitError, setSubmitError] = useState("");
    const [paymentMethod, setPaymentMethod] = useState("razorpay");
    const [submitting, setSubmitting] = useState(false);
    const [createdOrder, setCreatedOrder] = useState(null);
    const submissionLock = useRef(false);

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
        let active = true;
        getCheckoutAddresses()
            .then((result) => {
                if (!active) return;
                setAddresses(result);
                setSelectedAddressId(initialAddressId(result));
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
        return () => { active = false; };
    }, []);

    const items = Array.isArray(cart?.items) ? cart.items : [];
    const subtotal = cart?.total;
    const totalPaise = useMemo(() => checkoutTotalPaise(subtotal, shipping), [subtotal, shipping]);
    const codEligible = isCodEligible(totalPaise);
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
        && !createdOrder,
    ) && (paymentMethod !== "cod" || codEligible);

    const handleSubmit = async (event) => {
        event.preventDefault();
        if (!canSubmit) return;
        setSubmitError("");
        setSubmitting(true);
        try {
            const response = await submitCheckoutOnce(submissionLock, () => createCheckoutOrder({
                deliveryAddressId: selectedAddressId,
                paymentMethod,
            }));
            if (!response?.success || !response.order?.id) {
                throw new Error(response?.message || "The order could not be confirmed.");
            }
            setCreatedOrder(response.order);
            navigate(`/orders/${response.order.id}`, {
                replace: true,
                state: { orderCreated: true, startPayment: paymentMethod === "razorpay" },
            });
            refreshCart().catch(() => {
                // The order is durable; a failed cart refresh must not imply otherwise.
            });
        } catch (error) {
            setSubmitError(checkoutErrorMessage(error));
        } finally {
            setSubmitting(false);
        }
    };

    if (!cartLoading && cart && items.length === 0 && !createdOrder) {
        return <Navigate to="/cart" replace />;
    }

    const cartUnavailable = cart && items.some((item) => !item.product);
    const itemHasNoStock = cart && items.some((item) => item.product?.availability === "out_of_stock");

    return (
        <MainLayout>
            <main className="customer-checkout-page" aria-busy={cartLoading || submitting}>
                <header className="customer-checkout-heading">
                    <p className="customer-checkout-eyebrow">IDL FURNITURE &amp; DECOR</p>
                    <h1>Checkout</h1>
                    <p>Confirm your delivery details and payment method.</p>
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
                ) : cartLoading && !cart ? (
                    <div className="customer-checkout-loading"><LoadingSpinner message="Loading your cart…" /></div>
                ) : !cart ? (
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
                            <p>{formatPrice(item.unit_price)} each · GST-inclusive</p>
                                                </div>
                                                <strong>{formatPrice(item.item_subtotal)}</strong>
                                            </article>
                                        );
                                    })}
                                </div>
                                {cartUnavailable && <p className="customer-checkout-inline-error" role="alert">A cart item is no longer available. Return to your cart to remove it.</p>}
                                {itemHasNoStock && <p className="customer-checkout-inline-error" role="alert">An item is currently out of stock. Return to your cart to review it.</p>}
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
                                            disabled={!codEligible}
                                            onChange={() => setPaymentMethod("cod")}
                                        />
                                        <span><strong>Cash on Delivery</strong><small>{codEligible ? "Pay when your order is delivered." : "COD is unavailable for totals above ₹10,000."}</small></span>
                                    </label>
                                    <label className={`customer-checkout-payment-option${paymentMethod === "razorpay" ? " is-selected" : ""}`}>
                                        <input
                                            type="radio"
                                            name="payment-method"
                                            value="razorpay"
                                            checked={paymentMethod === "razorpay"}
                                            onChange={() => setPaymentMethod("razorpay")}
                                        />
                                        <span><strong>Razorpay Online Payment</strong><small>Pay securely after your order and inventory reservation are created.</small></span>
                                    </label>
                                </div>
                            </section>
                        </div>

                        <aside className="customer-checkout-summary" aria-label="Payable summary">
                            <h2>Payment summary</h2>
                            <div><span>Product subtotal (GST-inclusive)</span><strong>{formatPrice(subtotal)}</strong></div>
                            <div><span>Shipping (GST-inclusive)</span><strong>{shippingLoading ? "Loading…" : shippingError ? "Unavailable" : formatPrice(shipping)}</strong></div>
                            <div className="customer-checkout-grand-total"><span>Total payable</span><strong>{totalPaise === null ? "Unavailable" : formatPrice(totalPaise / 100)}</strong></div>
                            {shippingError && <p className="customer-checkout-inline-error" role="alert">{shippingError}</p>}
                            {shippingError && <button className="customer-checkout-retry" type="button" onClick={() => loadShipping()}>Retry shipping lookup</button>}
                            {submitError && <p className="customer-checkout-inline-error" role="alert">{submitError}</p>}
                            {cartError && <p className="customer-checkout-inline-error" role="alert">{cartError}</p>}
                            {paymentMethod === "cod" && !codEligible && <p className="customer-checkout-inline-error" role="alert">Cash on Delivery is available only when the final payable amount is ₹10,000 or less.</p>}
                            <button className="customer-checkout-submit" type="submit" disabled={!canSubmit}>
                                {submitting ? "Creating order…" : paymentMethod === "cod" ? "Place COD order" : "Continue to payment"}
                            </button>
                            <p className="customer-checkout-trust-copy">Your final total is calculated and validated securely by the server.</p>
                            {selectedAddress && <span className="customer-checkout-sr-only">Delivery to {selectedAddress.full_name}</span>}
                        </aside>
                    </form>
                )}
            </main>
        </MainLayout>
    );
}
