import { useEffect, useState } from "react";
import { Ban, Eye, Search, UserRound, X } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { blockAdminCustomer, getAdminCustomers, unblockAdminCustomer } from "../../../services/adminCustomerService";
import CustomerStatusDialog from "../../../components/admin/CustomerStatusDialog";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError } from "../../../utils/notifications.js";
import "./AdminCustomers.css";

function getCustomerName(customer) {
    return customer.full_name?.trim()
        || `${customer.first_name || ""} ${customer.last_name || ""}`.trim()
        || "Unnamed customer";
}

function CustomerAvatar({ customer, name }) {
    const [imageFailed, setImageFailed] = useState(false);

    if (!customer.profile_image || imageFailed) {
        return (
            <span className="admin-customer-avatar admin-customer-avatar-fallback" aria-label={`${name} profile image unavailable`}>
                <UserRound size={19} aria-hidden="true" />
            </span>
        );
    }

    return (
        <span className="admin-customer-avatar">
            <img
                src={customer.profile_image}
                alt={`${name} profile`}
                onError={() => setImageFailed(true)}
            />
        </span>
    );
}

function getStatus(customer) {
    const status = customer.account_status
        || (customer.is_blocked ? "blocked" : customer.is_active ? "active" : "inactive");
    return status.toLowerCase();
}

function formatRegistrationDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";

    return new Intl.DateTimeFormat(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
    }).format(date);
}

export default function AdminCustomers() {
    const location = useLocation();
    const restoredListState = location.state?.restoreCustomerList;
    const [customers, setCustomers] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [searchInput, setSearchInput] = useState(() => (
        typeof restoredListState?.searchInput === "string" ? restoredListState.searchInput : ""
    ));
    const [searchTerm, setSearchTerm] = useState(() => (
        typeof restoredListState?.searchTerm === "string" ? restoredListState.searchTerm : ""
    ));
    const [page, setPage] = useState(() => (
        Number.isInteger(restoredListState?.page) && restoredListState.page > 0
            ? restoredListState.page
            : 1
    ));
    const [pageSize, setPageSize] = useState(() => (
        [10, 20, 50].includes(restoredListState?.pageSize) ? restoredListState.pageSize : 10
    ));
    const [pagination, setPagination] = useState(null);
    const [reloadKey, setReloadKey] = useState(0);
    const [statusTarget, setStatusTarget] = useState(null);
    const [statusPending, setStatusPending] = useState(false);
    const [statusError, setStatusError] = useState("");
    const [statusMessage, setStatusMessage] = useState("");

    useEffect(() => {
        const normalizedSearch = searchInput.trim();
        if (normalizedSearch === searchTerm) return undefined;

        const debounceTimer = window.setTimeout(() => {
            setPage(1);
            setSearchTerm(normalizedSearch);
        }, 300);

        return () => window.clearTimeout(debounceTimer);
    }, [searchInput, searchTerm]);

    useEffect(() => {
        const controller = new AbortController();

        const loadCustomers = async () => {
            setLoading(true);
            setError("");

            try {
                const response = await getAdminCustomers({
                    page,
                    pageSize,
                    search: searchTerm,
                    signal: controller.signal,
                });
                if (controller.signal.aborted) return;
                if (!response?.success || !Array.isArray(response.customers)) {
                    throw new Error(response?.message || "The customer list could not be loaded.");
                }
                if (
                    !Number.isInteger(response.count) || response.count < 0
                    || !Number.isInteger(response.page) || response.page < 1
                    || !Number.isInteger(response.page_size) || response.page_size < 1
                    || !Number.isInteger(response.total_pages) || response.total_pages < 1
                    || !Array.isArray(response.customers)
                ) {
                    throw new Error("The customer list returned invalid pagination data.");
                }
                setCustomers(response.customers);
                setPagination({
                    count: response.count,
                    page: response.page,
                    pageSize: response.page_size,
                    totalPages: response.total_pages,
                    hasPrevious: Boolean(response.previous),
                    hasNext: Boolean(response.next),
                });
            } catch (requestError) {
                if (!controller.signal.aborted) {
                    setError(
                        requestError.response?.data?.message
                        || requestError.response?.data?.detail
                        || requestError.message
                        || "Unable to load customers. Please try again.",
                    );
                }
            } finally {
                if (!controller.signal.aborted) setLoading(false);
            }
        };

        loadCustomers();
        return () => controller.abort();
    }, [page, pageSize, reloadKey, searchTerm]);

    const handleSearchSubmit = (event) => {
        event.preventDefault();
        setPage(1);
        setSearchTerm(searchInput.trim());
    };

    const clearSearch = () => {
        setSearchInput("");
        setSearchTerm("");
        setPage(1);
    };

    const handlePageSizeChange = (event) => {
        setPageSize(Number(event.target.value));
        setPage(1);
    };

    const handleStatusChange = async () => {
        if (!statusTarget || statusPending) return;
        const { customer, action } = statusTarget;
        setStatusPending(true);
        setStatusError("");
        setStatusMessage("");

        try {
            const response = action === "block"
                ? await blockAdminCustomer(customer.id)
                : await unblockAdminCustomer(customer.id);
            const expectedBlocked = action === "block";
            if (!response?.success || response.customer?.id !== customer.id || response.customer?.is_blocked !== expectedBlocked) {
                throw new Error(response?.message || "The customer status could not be updated.");
            }
            setCustomers((current) => current.map((item) => item.id === customer.id
                ? {
                    ...item,
                    is_blocked: expectedBlocked,
                    account_status: expectedBlocked ? "blocked" : item.is_active ? "active" : "inactive",
                }
                : item));
            setStatusMessage(expectedBlocked ? "Customer blocked successfully." : "Customer unblocked successfully.");
            setStatusTarget(null);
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
        <section className="admin-customers-page" aria-labelledby="admin-customers-heading">
            <FeedbackMessage type="success" message={statusMessage} className="admin-customer-action-notice" onDismiss={() => setStatusMessage("")} />
            <div className="admin-customers-heading">
                <div>
                    <p className="admin-customers-eyebrow">CUSTOMER MANAGEMENT</p>
                    <h2 id="admin-customers-heading">Customers</h2>
                    <p>View registered customer accounts and their current status.</p>
                </div>
                {!loading && !error && pagination && (
                    <span className="admin-customers-count">
                        {pagination.count} {pagination.count === 1 ? "customer" : "customers"} total
                    </span>
                )}
            </div>

            <form className="admin-customer-search" role="search" onSubmit={handleSearchSubmit}>
                <label className="admin-customer-search-label" htmlFor="admin-customer-search-input">
                    Search customers
                </label>
                <div className="admin-customer-search-controls">
                    <div className="admin-customer-search-field">
                        <Search size={18} aria-hidden="true" />
                        <input
                            id="admin-customer-search-input"
                            type="search"
                            value={searchInput}
                            onChange={(event) => setSearchInput(event.target.value)}
                            placeholder="Search by name or email"
                            autoComplete="off"
                        />
                        {searchInput && (
                            <button type="button" className="admin-customer-search-clear" onClick={clearSearch} aria-label="Clear customer search">
                                <X size={16} aria-hidden="true" />
                            </button>
                        )}
                    </div>
                    <button type="submit" className="admin-customer-search-submit" disabled={loading}>
                        Search
                    </button>
                </div>
            </form>

            <div className="admin-customers-table-card" aria-busy={loading}>
                {loading ? (
                    <div className="admin-customers-state" role="status" aria-live="polite">
                        <span className="admin-customers-spinner" aria-hidden="true" />
                        <p>Loading customers…</p>
                    </div>
                ) : error ? (
                    <div className="admin-customers-state" role="alert">
                        <strong>Couldn’t load customers</strong>
                        <p>{error}</p>
                        <button type="button" className="admin-customers-retry" onClick={() => setReloadKey((key) => key + 1)}>
                            Try again
                        </button>
                    </div>
                ) : customers.length === 0 ? (
                    <div className="admin-customers-state" role="status">
                        <strong>{searchTerm ? "No matching customers" : "No customers yet"}</strong>
                        <p>
                            {searchTerm
                                ? `No customers match “${searchTerm}”. Try another name or email.`
                                : "Customer accounts will appear here after registration."}
                        </p>
                    </div>
                ) : (
                    <div className="admin-customers-table-scroll" role="region" aria-label="Customer list" tabIndex={0}>
                        <table className="admin-customers-table">
                            <thead>
                                <tr>
                                    <th scope="col">Customer</th>
                                    <th scope="col">Email address</th>
                                    <th scope="col">Account status</th>
                                    <th scope="col">Registered</th>
                                    <th scope="col"><span className="admin-customers-action-heading">Actions</span></th>
                                </tr>
                            </thead>
                            <tbody>
                                {customers.map((customer) => {
                                    const name = getCustomerName(customer);
                                    const accountStatus = getStatus(customer);
                                    const date = formatRegistrationDate(customer.date_joined);

                                    return (
                                        <tr key={customer.id}>
                                            <td>
                                                <div className="admin-customer-identity">
                                                    <CustomerAvatar
                                                        key={`${customer.id}-${customer.profile_image || "no-image"}`}
                                                        customer={customer}
                                                        name={name}
                                                    />
                                                    <span className="admin-customer-name" title={name}>{name}</span>
                                                </div>
                                            </td>
                                            <td className="admin-customer-email" title={customer.email || ""}>
                                                {customer.email || "—"}
                                            </td>
                                            <td>
                                                <span className={`admin-customer-status admin-customer-status-${accountStatus}`}>
                                                    {accountStatus === "active" ? "Active" : accountStatus === "blocked" ? "Blocked" : "Inactive"}
                                                </span>
                                            </td>
                                            <td className="admin-customer-date">
                                                {date !== "—" ? <time dateTime={customer.date_joined}>{date}</time> : date}
                                            </td>
                                            <td>
                                                <div className="admin-customer-row-actions">
                                                    <Link
                                                        to={`/admin/customers/${encodeURIComponent(customer.id)}`}
                                                        state={{
                                                            customerListState: {
                                                                searchInput,
                                                                searchTerm,
                                                                page,
                                                                pageSize,
                                                            },
                                                        }}
                                                        className="admin-customer-view"
                                                        aria-label={`View details for ${name}`}
                                                    >
                                                        <Eye size={15} aria-hidden="true" />
                                                        <span>View</span>
                                                    </Link>
                                                    {(accountStatus === "active" || accountStatus === "blocked") && (
                                                        <button
                                                            type="button"
                                                            className="admin-customer-status-action"
                                                            onClick={() => { setStatusError(""); setStatusTarget({ customer, action: accountStatus === "blocked" ? "unblock" : "block" }); }}
                                                            disabled={statusPending}
                                                            aria-label={`${accountStatus === "blocked" ? "Unblock" : "Block"} ${name}`}
                                                        >
                                                            <Ban size={15} aria-hidden="true" />
                                                            <span>{accountStatus === "blocked" ? "Unblock" : "Block"}</span>
                                                        </button>
                                                    )}
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>

            {!loading && !error && pagination && pagination.count > 0 && (
                <div className="admin-customer-pagination">
                    <div className="admin-customer-pagination-info">
                        <span>Page {pagination.page} of {pagination.totalPages}</span>
                        <label htmlFor="admin-customer-page-size">Rows per page</label>
                        <select
                            id="admin-customer-page-size"
                            value={pageSize}
                            onChange={handlePageSizeChange}
                        >
                            <option value={10}>10</option>
                            <option value={20}>20</option>
                            <option value={50}>50</option>
                        </select>
                    </div>
                    <div className="admin-customer-pagination-buttons">
                        <button
                            type="button"
                            className="admin-customer-page-button"
                            onClick={() => setPage(pagination.page - 1)}
                            disabled={!pagination.hasPrevious || loading}
                        >
                            Previous
                        </button>
                        <button
                            type="button"
                            className="admin-customer-page-button"
                            onClick={() => setPage(pagination.page + 1)}
                            disabled={!pagination.hasNext || loading}
                        >
                            Next
                        </button>
                    </div>
                </div>
            )}
            <CustomerStatusDialog
                open={Boolean(statusTarget)}
                action={statusTarget?.action}
                customerName={statusTarget ? getCustomerName(statusTarget.customer) : ""}
                pending={statusPending}
                error={statusError}
                onCancel={() => { if (!statusPending) { setStatusTarget(null); setStatusError(""); } }}
                onConfirm={handleStatusChange}
            />
        </section>
    );
}
