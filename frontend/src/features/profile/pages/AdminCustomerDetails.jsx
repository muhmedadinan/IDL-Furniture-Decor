import { useEffect, useState } from "react";
import { ArrowLeft, Ban, UserRound } from "lucide-react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { blockAdminCustomer, getAdminCustomer, unblockAdminCustomer } from "../../../services/adminCustomerService";
import CustomerStatusDialog from "../../../components/admin/CustomerStatusDialog";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError } from "../../../utils/notifications.js";
import "./AdminCustomerDetails.css";

function CustomerProfileAvatar({ customer, name }) {
    const [imageFailed, setImageFailed] = useState(false);

    if (!customer.profile_image || imageFailed) {
        return (
            <span className="admin-customer-details-avatar admin-customer-details-avatar-fallback" aria-label={`${name} profile image unavailable`}>
                <UserRound size={34} aria-hidden="true" />
            </span>
        );
    }

    return (
        <span className="admin-customer-details-avatar">
            <img
                src={customer.profile_image}
                alt={`${name} profile`}
                onError={() => setImageFailed(true)}
            />
        </span>
    );
}

function getCustomerName(customer) {
    return customer.full_name?.trim()
        || `${customer.first_name || ""} ${customer.last_name || ""}`.trim()
        || "Unnamed customer";
}

function getAccountStatus(customer) {
    const status = customer.account_status
        || (customer.is_blocked ? "blocked" : customer.is_active ? "active" : "inactive");
    return ["active", "blocked", "inactive"].includes(status.toLowerCase())
        ? status.toLowerCase()
        : "inactive";
}

function formatRegistrationDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";

    return new Intl.DateTimeFormat(undefined, {
        year: "numeric",
        month: "long",
        day: "numeric",
    }).format(date);
}

export default function AdminCustomerDetails() {
    const { customerId } = useParams();
    const location = useLocation();
    const navigate = useNavigate();
    const [retryKey, setRetryKey] = useState(0);
    const [result, setResult] = useState({ customerId: null, retryKey: -1, status: "loading" });
    const [statusDialogOpen, setStatusDialogOpen] = useState(false);
    const [statusPending, setStatusPending] = useState(false);
    const [statusError, setStatusError] = useState("");
    const [statusMessage, setStatusMessage] = useState("");
    const listState = location.state?.customerListState;
    const validCustomerId = /^[1-9]\d*$/.test(customerId || "");

    useEffect(() => {
        let active = true;

        if (!validCustomerId) {
            return () => { active = false; };
        }

        const loadCustomer = async () => {
            try {
                const response = await getAdminCustomer(customerId);
                if (!response?.success || !response.customer || typeof response.customer !== "object") {
                    throw new Error(response?.message || "The customer details could not be loaded.");
                }
                if (active) {
                    setResult({
                        customerId,
                        retryKey,
                        status: "loaded",
                        customer: response.customer,
                    });
                }
            } catch (requestError) {
                if (!active) return;

                if (requestError.response?.status === 404) {
                    setResult({ customerId, retryKey, status: "not-found" });
                } else {
                    setResult({
                        customerId,
                        retryKey,
                        status: "error",
                        error: requestError.response?.data?.message
                            || requestError.response?.data?.detail
                            || requestError.message
                            || "Unable to load customer details. Please try again.",
                    });
                }
            }
        };

        loadCustomer();
        return () => { active = false; };
    }, [customerId, retryKey, validCustomerId]);

    const resultMatchesRequest = result.customerId === customerId && result.retryKey === retryKey;
    const viewState = !validCustomerId
        ? "not-found"
        : resultMatchesRequest ? result.status : "loading";
    const customer = viewState === "loaded" ? result.customer : null;
    const error = viewState === "error" ? result.error : "";

    const goBackToCustomers = () => {
        navigate("/admin/customers", {
            state: listState ? { restoreCustomerList: listState } : undefined,
        });
    };

    const customerName = customer ? getCustomerName(customer) : "Customer";
    const accountStatus = customer ? getAccountStatus(customer) : "inactive";

    const handleStatusChange = async () => {
        if (!customer || statusPending || !["active", "blocked"].includes(accountStatus)) return;
        const action = accountStatus === "blocked" ? "unblock" : "block";
        const expectedBlocked = action === "block";
        setStatusPending(true);
        setStatusError("");
        setStatusMessage("");

        try {
            const response = action === "block"
                ? await blockAdminCustomer(customer.id)
                : await unblockAdminCustomer(customer.id);
            if (!response?.success || response.customer?.id !== customer.id || response.customer?.is_blocked !== expectedBlocked) {
                throw new Error(response?.message || "The customer status could not be updated.");
            }
            const updatedCustomer = {
                ...customer,
                is_blocked: expectedBlocked,
                account_status: expectedBlocked ? "blocked" : customer.is_active ? "active" : "inactive",
            };
            setResult({ customerId, retryKey, status: "loaded", customer: updatedCustomer });
            setStatusMessage(expectedBlocked ? "Customer blocked successfully." : "Customer unblocked successfully.");
            setStatusDialogOpen(false);
        } catch (requestError) {
            setStatusError("");
            notifyError(
                requestError.response?.data?.message
                || requestError.response?.data?.detail
                || requestError.message
                || "Unable to update this customer. Please try again.",
            );
        } finally {
            setStatusPending(false);
        }
    };

    return (
        <section className="admin-customer-details-page" aria-labelledby="admin-customer-details-heading">
            <button type="button" className="admin-customer-back-button" onClick={goBackToCustomers}>
                <ArrowLeft size={17} aria-hidden="true" />
                <span>Back to Customers</span>
            </button>

            {viewState === "loading" ? (
                <div className="admin-customer-details-state" role="status" aria-live="polite">
                    <span className="admin-customer-details-spinner" aria-hidden="true" />
                    <p>Loading customer details…</p>
                </div>
            ) : viewState === "error" ? (
                <div className="admin-customer-details-state" role="alert">
                    <h2 id="admin-customer-details-heading">Couldn’t load customer</h2>
                    <p>{error}</p>
                    <button type="button" className="admin-customer-details-retry" onClick={() => setRetryKey((key) => key + 1)}>
                        Try again
                    </button>
                </div>
            ) : viewState === "not-found" ? (
                <div className="admin-customer-details-state" role="status">
                    <h2 id="admin-customer-details-heading">Customer not found</h2>
                    <p>No customer account was found for this ID.</p>
                </div>
            ) : (
                <>
                    <FeedbackMessage type="success" message={statusMessage} className="admin-customer-action-notice" onDismiss={() => setStatusMessage("")} />
                    <div className="admin-customer-details-heading-row">
                        <div>
                            <p className="admin-customer-details-eyebrow">CUSTOMER MANAGEMENT</p>
                            <h2 id="admin-customer-details-heading">Customer details</h2>
                        </div>
                    </div>

                    <section className="admin-customer-profile-card" aria-label="Customer profile">
                        <CustomerProfileAvatar
                            key={`${customer.id}-${customer.profile_image || "no-image"}`}
                            customer={customer}
                            name={customerName}
                        />
                        <div className="admin-customer-profile-copy">
                            <h3>{customerName}</h3>
                            <p>{customer.email || "—"}</p>
                        </div>
                        <span className={`admin-customer-details-status admin-customer-details-status-${accountStatus}`}>
                            {accountStatus === "active" ? "Active" : accountStatus === "blocked" ? "Blocked" : "Inactive"}
                        </span>
                        {(accountStatus === "active" || accountStatus === "blocked") && (
                            <button
                                type="button"
                                className="admin-customer-details-status-action"
                                onClick={() => { setStatusError(""); setStatusDialogOpen(true); }}
                                disabled={statusPending}
                            >
                                <Ban size={16} aria-hidden="true" />
                                {accountStatus === "blocked" ? "Unblock customer" : "Block customer"}
                            </button>
                        )}
                    </section>

                    <section className="admin-customer-details-card" aria-labelledby="admin-customer-information-heading">
                        <div className="admin-customer-details-card-heading">
                            <h3 id="admin-customer-information-heading">Customer information</h3>
                            <p>Account details provided by the customer record.</p>
                        </div>
                        <dl className="admin-customer-details-grid">
                            <div>
                                <dt>Customer ID</dt>
                                <dd>{customer.id}</dd>
                            </div>
                            <div>
                                <dt>Full name</dt>
                                <dd>{customer.full_name || customerName}</dd>
                            </div>
                            <div>
                                <dt>First name</dt>
                                <dd>{customer.first_name || "—"}</dd>
                            </div>
                            <div>
                                <dt>Last name</dt>
                                <dd>{customer.last_name || "—"}</dd>
                            </div>
                            <div>
                                <dt>Email address</dt>
                                <dd className="admin-customer-detail-email">{customer.email || "—"}</dd>
                            </div>
                            <div>
                                <dt>Account status</dt>
                                <dd>{accountStatus === "active" ? "Active" : accountStatus === "blocked" ? "Blocked" : "Inactive"}</dd>
                            </div>
                            <div>
                                <dt>Registration date</dt>
                                <dd>
                                    {customer.date_joined
                                        ? <time dateTime={customer.date_joined}>{formatRegistrationDate(customer.date_joined)}</time>
                                        : "—"}
                                </dd>
                            </div>
                        </dl>
                    </section>
                </>
            )}
            <CustomerStatusDialog
                open={statusDialogOpen}
                action={accountStatus === "blocked" ? "unblock" : "block"}
                customerName={customerName}
                pending={statusPending}
                error={statusError}
                onCancel={() => { if (!statusPending) { setStatusDialogOpen(false); setStatusError(""); } }}
                onConfirm={handleStatusChange}
            />
        </section>
    );
}
