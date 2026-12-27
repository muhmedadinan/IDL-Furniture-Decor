import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";

import { getAdminRefunds } from "../../../services/adminManagementService.js";
import {
    approveAdminReturnRequest,
    getAdminReturnRequests,
    rejectAdminReturnRequest,
    returnStatusLabel,
} from "../../../services/returnService.js";
import { notifyError, notifySuccess } from "../../../utils/notifications.js";
import "./AdminReturnsRefunds.css";

const getErrorText = (error, fallback) => {
    const fieldErrors = error?.response?.data?.errors;
    if (fieldErrors && typeof fieldErrors === "object") {
        const first = Object.values(fieldErrors).flat().find(Boolean);
        if (first) return String(first);
    }
    return error?.response?.data?.message || error?.message || fallback;
};

const formatDate = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "—" : date.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
};

const formatReturnWalletStatus = (request) => {
    if (request?.wallet_credited) return "(Credited)";
    if (request?.status === "rejected") return "(No refund)";
    if (request?.status === "approved" && Number(request?.refund_amount ?? 0) <= 0) {
        return "(No refund due)";
    }
    return "(Pending)";
};

const parseWholeNumber = (value) => {
    const raw = String(value ?? "").trim();
    if (!/^\d+$/.test(raw)) return null;
    const parsed = Number(raw);
    return Number.isSafeInteger(parsed) ? parsed : null;
};

function ReturnReviewModal({ request, onClose, onUpdated }) {
    const isPending = request.status === "pending_review";
    const [decisions, setDecisions] = useState(() => (
        Object.fromEntries((request.items || []).map((item) => [
            item.id,
            {
                accepted_quantity: String(isPending ? item.requested_quantity : item.accepted_quantity),
                rejected_quantity: isPending ? 0 : item.rejected_quantity,
                saleable_quantity: String(isPending ? item.requested_quantity : item.saleable_quantity),
                company_fault: Boolean(item.company_fault),
            },
        ]))
    ));
    const [inspectionNotes, setInspectionNotes] = useState(request.inspection_notes || "");
    const [rejectionReason, setRejectionReason] = useState(request.rejection_reason || "");
    const [busy, setBusy] = useState("");
    const [error, setError] = useState("");
    const modalStateRef = useRef({ busy, onClose });

    useEffect(() => { modalStateRef.current = { busy, onClose }; }, [busy, onClose]);
    useEffect(() => {
        const previous = document.activeElement;
        const onKeyDown = (event) => {
            if (event.key === "Escape" && !modalStateRef.current.busy) {
                modalStateRef.current.onClose();
            }
        };
        document.addEventListener("keydown", onKeyDown);
        return () => {
            document.removeEventListener("keydown", onKeyDown);
            if (previous?.isConnected) previous.focus?.();
        };
    }, []);

    const updateDecision = (item, field, rawValue) => {
        if (field === "company_fault") {
            setDecisions((current) => ({
                ...current,
                [item.id]: { ...current[item.id], company_fault: Boolean(rawValue) },
            }));
            setError("");
            return;
        }
        setDecisions((current) => {
            const prev = current[item.id];
            if (field === "accepted_quantity") {
                const parsedAccepted = parseWholeNumber(rawValue);
                const inRange = parsedAccepted !== null && parsedAccepted >= 0 && parsedAccepted <= item.requested_quantity;
                const rejected = inRange ? item.requested_quantity - parsedAccepted : "";
                const prevSaleable = parseWholeNumber(prev.saleable_quantity);
                const saleable = inRange && parsedAccepted === 0
                    ? "0"
                    : inRange && prevSaleable !== null && prevSaleable > parsedAccepted
                        ? String(parsedAccepted)
                        : prev.saleable_quantity;
                return {
                    ...current,
                    [item.id]: {
                        ...prev,
                        accepted_quantity: rawValue,
                        rejected_quantity: rejected,
                        saleable_quantity: saleable,
                        company_fault: inRange && parsedAccepted > 0 ? prev.company_fault : false,
                    },
                };
            }
            if (field === "saleable_quantity") {
                return {
                    ...current,
                    [item.id]: { ...prev, saleable_quantity: rawValue },
                };
            }
            return current;
        });
        setError("");
    };

    const allAcceptedValid = (request.items || []).every((item) => {
        const parsed = parseWholeNumber(decisions[item.id]?.accepted_quantity);
        return parsed !== null && parsed >= 0 && parsed <= item.requested_quantity;
    });
    const totalAccepted = (request.items || []).reduce((sum, item) => {
        const parsed = parseWholeNumber(decisions[item.id]?.accepted_quantity);
        return sum + (parsed !== null && parsed >= 0 && parsed <= item.requested_quantity ? parsed : 0);
    }, 0);

    const handleApprove = async () => {
        if (busy) return;
        const validatedItems = [];
        let approvedTotal = 0;

        for (const item of request.items || []) {
            const entry = decisions[item.id] || {};
            const accepted = parseWholeNumber(entry.accepted_quantity);
            if (accepted === null || accepted < 0 || accepted > item.requested_quantity) {
                setError(`Enter a whole accepted quantity between 0 and ${item.requested_quantity} for ${item.product_name}.`);
                return;
            }
            const saleable = parseWholeNumber(entry.saleable_quantity);
            if (saleable === null || saleable < 0 || saleable > accepted) {
                setError(`Enter a whole saleable quantity between 0 and ${accepted} for ${item.product_name}.`);
                return;
            }
            approvedTotal += accepted;
            const decision = {
                item_id: item.id,
                accepted_quantity: accepted,
                rejected_quantity: item.requested_quantity - accepted,
                saleable_quantity: saleable,
                is_saleable: saleable > 0,
            };
            if (item.reason === "Other") {
                decision.company_fault = accepted > 0 ? Boolean(entry.company_fault) : false;
            }
            validatedItems.push(decision);
        }

        if (approvedTotal <= 0) {
            setError("Accept at least one unit to approve, or use Reject Return.");
            return;
        }

        setBusy("approve");
        setError("");
        try {
            const response = await approveAdminReturnRequest(request.id, {
                inspection_notes: inspectionNotes.trim(),
                items: validatedItems,
            });
            notifySuccess(response?.message || "Return request approved.");
            await onUpdated();
        } catch (requestError) {
            const message = getErrorText(requestError, "Could not approve return request.");
            setError(message);
            notifyError(message);
        } finally {
            setBusy("");
        }
    };

    const handleReject = async () => {
        if (busy) return;
        if (!rejectionReason.trim()) {
            setError("Enter a rejection reason before rejecting.");
            return;
        }
        setBusy("reject");
        setError("");
        try {
            const response = await rejectAdminReturnRequest(request.id, {
                rejection_reason: rejectionReason.trim(),
                inspection_notes: inspectionNotes.trim(),
            });
            notifySuccess(response?.message || "Return request rejected.");
            await onUpdated();
        } catch (requestError) {
            const message = getErrorText(requestError, "Could not reject return request.");
            setError(message);
            notifyError(message);
        } finally {
            setBusy("");
        }
    };

    return (
        <div
            className="admin-return-modal-backdrop"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget && !busy) onClose();
            }}
        >
            <section className="admin-return-modal" role="dialog" aria-modal="true" aria-labelledby="admin-return-modal-title">
                <div className="admin-return-modal-head">
                    <div>
                        <h3 id="admin-return-modal-title">Return Request #{request.id}</h3>
                        <p>Order #{request.order_id} · {request.customer_name} · {String(request.payment_method).toUpperCase()} ({request.payment_status})</p>
                    </div>
                    <button type="button" className="admin-return-icon-btn" aria-label="Close" onClick={onClose} disabled={Boolean(busy)}>
                        <X size={18} aria-hidden="true" />
                    </button>
                </div>

                <div className="admin-return-meta-grid">
                    <div><span>Status</span><strong>{returnStatusLabel(request.status)}</strong></div>
                    <div><span>Requested</span><strong>{formatDate(request.requested_at)}</strong></div>
                    <div><span>Original shipping</span><strong>₹{request.shipping_amount_inclusive}</strong></div>
                    <div><span>Wallet refund</span><strong>₹{request.refund_amount} {formatReturnWalletStatus(request)}</strong></div>
                </div>

                <div className="admin-return-items-list">
                    {(request.items || []).map((item) => {
                        const entry = decisions[item.id] || { accepted_quantity: "0", rejected_quantity: 0, saleable_quantity: "0" };
                        const parsedAccepted = parseWholeNumber(entry.accepted_quantity);
                        const acceptedValid = parsedAccepted !== null && parsedAccepted >= 0 && parsedAccepted <= item.requested_quantity;
                        const acceptedQty = acceptedValid ? parsedAccepted : 0;
                        return (
                            <article className="admin-return-item-card" key={item.id}>
                                <div className="admin-return-item-head">
                                    <strong>{item.product_name}</strong>
                                    <span>Requested: {item.requested_quantity} of {item.purchased_quantity}</span>
                                </div>
                                <p className="admin-return-item-reason">
                                    Reason: <strong>{item.reason}</strong>
                                    {item.explanation ? ` — ${item.explanation}` : ""}
                                </p>
                                {isPending ? (
                                    <>
                                        <div className="admin-return-inspect-grid">
                                            <label>
                                                Accepted qty
                                                <input
                                                    type="number"
                                                    step={1}
                                                    min={0}
                                                    max={item.requested_quantity}
                                                    value={entry.accepted_quantity}
                                                    disabled={Boolean(busy)}
                                                    onChange={(event) => updateDecision(item, "accepted_quantity", event.target.value)}
                                                />
                                            </label>
                                            <label>
                                                Rejected qty
                                                <input type="number" value={entry.rejected_quantity} readOnly />
                                            </label>
                                            <label>
                                                Saleable qty (restock)
                                                <input
                                                    type="number"
                                                    step={1}
                                                    min={0}
                                                    max={acceptedQty}
                                                    value={entry.saleable_quantity}
                                                    disabled={Boolean(busy) || (acceptedValid && acceptedQty === 0)}
                                                    onChange={(event) => updateDecision(item, "saleable_quantity", event.target.value)}
                                                />
                                            </label>
                                        </div>
                                        {item.reason === "Other" && (
                                            <label className="admin-return-field" style={{ gridTemplateColumns: "auto 1fr", alignItems: "center", gap: 8 }}>
                                                <input
                                                    type="checkbox"
                                                    checked={Boolean(entry.company_fault)}
                                                    disabled={Boolean(busy) || acceptedQty === 0}
                                                    onChange={(event) => updateDecision(item, "company_fault", event.target.checked)}
                                                />
                                                <span>Classify as company/courier fault (refund original shipping)</span>
                                            </label>
                                        )}
                                    </>
                                ) : (
                                    <p className="admin-return-item-outcome">
                                        Accepted: {item.accepted_quantity} · Rejected: {item.rejected_quantity} · Saleable restocked: {item.saleable_quantity} ({item.inventory_restored ? "Restored" : "No restock"})
                                        {item.company_fault ? " · Company fault" : ""}
                                        {` · Refund: ₹${item.refund_amount}`}
                                    </p>
                                )}
                            </article>
                        );
                    })}
                </div>

                <label className="admin-return-field">
                    Inspection notes
                    <textarea
                        value={inspectionNotes}
                        readOnly={!isPending}
                        disabled={Boolean(busy)}
                        maxLength={2000}
                        onChange={(event) => setInspectionNotes(event.target.value)}
                        placeholder="Record inspection condition notes"
                    />
                </label>

                <label className="admin-return-field">
                    Rejection reason {isPending ? "(required if rejecting)" : ""}
                    <textarea
                        value={rejectionReason}
                        readOnly={!isPending}
                        disabled={Boolean(busy)}
                        maxLength={2000}
                        onChange={(event) => {
                            setRejectionReason(event.target.value);
                            setError("");
                        }}
                        placeholder="Required when rejecting this return request"
                    />
                </label>

                {!isPending && (
                    <p className="admin-return-summary-note">
                        Product refund: ₹{request.product_refund_amount} · Shipping refund: ₹{request.shipping_refund_amount} · Total wallet credit: ₹{request.refund_amount}
                        {request.wallet_transaction_id ? ` (Wallet txn #${request.wallet_transaction_id})` : ""}
                    </p>
                )}

                {error && <p className="admin-return-error" role="alert">{error}</p>}

                <div className="admin-return-modal-actions">
                    <button type="button" className="admin-return-btn-secondary" onClick={onClose} disabled={Boolean(busy)}>
                        Close
                    </button>
                    {isPending && (
                        <>
                            <button
                                type="button"
                                className="admin-return-btn-secondary"
                                onClick={handleReject}
                                disabled={Boolean(busy)}
                            >
                                {busy === "reject" ? "Rejecting…" : "Reject Return"}
                            </button>
                            <button
                                type="button"
                                className="admin-return-btn-primary"
                                onClick={handleApprove}
                                disabled={Boolean(busy) || (allAcceptedValid && totalAccepted <= 0)}
                            >
                                {busy === "approve" ? "Approving…" : "Approve Return"}
                            </button>
                        </>
                    )}
                </div>
            </section>
        </div>
    );
}

export default function AdminReturnsRefunds() {
    const [tab, setTab] = useState("returns");
    const [statusFilter, setStatusFilter] = useState("");
    const [page, setPage] = useState(1);
    const [pagination, setPagination] = useState(null);
    const [returnRows, setReturnRows] = useState([]);
    const [refundRows, setRefundRows] = useState([]);
    const [selectedRequest, setSelectedRequest] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reload, setReload] = useState(0);

    const startLoading = () => {
        setLoading(true);
        setError("");
    };

    useEffect(() => {
        const controller = new AbortController();
        const { signal } = controller;

        const load = async () => {
            try {
                if (tab === "returns") {
                    const response = await getAdminReturnRequests({ status: statusFilter, page, pageSize: 20, signal });
                    if (signal.aborted) return;
                    if (!response?.success) throw new Error(response?.message || "Return requests could not be loaded.");
                    setReturnRows(response.return_requests || []);
                    setPagination(response);
                } else {
                    const response = await getAdminRefunds();
                    if (signal.aborted) return;
                    if (!response?.success) throw new Error(response?.message || "Refund requests could not be loaded.");
                    setRefundRows(response.refund_requests || []);
                    setPagination(null);
                }
                setError("");
            } catch (requestError) {
                if (!signal.aborted) {
                    setError(getErrorText(requestError, "Requests could not be loaded."));
                }
            } finally {
                if (!signal.aborted) setLoading(false);
            }
        };

        load();
        return () => controller.abort();
    }, [page, reload, statusFilter, tab]);

    return (
        <section className="admin-management-page">
            <header className="admin-management-heading">
                <div>
                    <h2>Returns &amp; Refunds</h2>
                    <p>Review post-delivery return requests and cancelled-order refund records.</p>
                </div>
                <div className="admin-returns-tabs" role="tablist" aria-label="Returns and refunds views">
                    <button
                        type="button"
                        role="tab"
                        aria-selected={tab === "returns"}
                        className={tab === "returns" ? "is-active" : ""}
                        onClick={() => {
                            if (tab !== "returns" || page !== 1) startLoading();
                            setTab("returns");
                            setPage(1);
                        }}
                    >
                        Return Requests
                    </button>
                    <button
                        type="button"
                        role="tab"
                        aria-selected={tab === "refunds"}
                        className={tab === "refunds" ? "is-active" : ""}
                        onClick={() => {
                            if (tab !== "refunds" || page !== 1) startLoading();
                            setTab("refunds");
                            setPage(1);
                        }}
                    >
                        Cancelled Order Refunds
                    </button>
                </div>
            </header>

            {tab === "returns" && (
                <div className="admin-returns-filter-bar">
                    <label>
                        Status
                        <select
                            value={statusFilter}
                            onChange={(event) => {
                                startLoading();
                                setStatusFilter(event.target.value);
                                setPage(1);
                            }}
                        >
                            <option value="">All statuses</option>
                            <option value="pending_review">Pending review</option>
                            <option value="approved">Approved</option>
                            <option value="rejected">Rejected</option>
                        </select>
                    </label>
                </div>
            )}

            {loading ? (
                <div className="admin-management-state" role="status">Loading…</div>
            ) : error ? (
                <div className="admin-management-state" role="alert">{error}</div>
            ) : tab === "returns" ? (
                returnRows.length === 0 ? (
                    <div className="admin-management-state"><strong>No return requests found.</strong></div>
                ) : (
                    <div className="admin-management-table-wrap">
                        <table className="admin-management-table">
                            <thead>
                                <tr>
                                    <th>Request</th>
                                    <th>Order</th>
                                    <th>Customer</th>
                                    <th>Items</th>
                                    <th>Status</th>
                                    <th>Refund</th>
                                    <th>Action</th>
                                </tr>
                            </thead>
                            <tbody>
                                {returnRows.map((row) => (
                                    <tr key={row.id}>
                                        <td>#{row.id}</td>
                                        <td>#{row.order_id}</td>
                                        <td>{row.customer_name}</td>
                                        <td>{(row.items || []).length}</td>
                                        <td><span className="admin-management-pill">{returnStatusLabel(row.status)}</span></td>
                                        <td>₹{row.refund_amount} {row.status === "pending_review" ? "" : formatReturnWalletStatus(row)}</td>
                                        <td>
                                            <button
                                                type="button"
                                                className="admin-return-review-btn"
                                                onClick={() => setSelectedRequest(row)}
                                            >
                                                Review
                                            </button>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )
            ) : refundRows.length === 0 ? (
                <div className="admin-management-state"><strong>No cancelled-order refund requests found.</strong></div>
            ) : (
                <div className="admin-management-table-wrap">
                    <table className="admin-management-table">
                        <thead><tr><th>Request</th><th>Order</th><th>Customer</th><th>Amount</th><th>Status</th><th>Wallet refund</th></tr></thead>
                        <tbody>{refundRows.map((row) => (
                            <tr key={row.id}>
                                <td>#{row.id}</td><td>#{row.order_id}</td><td>{row.customer}</td><td>₹{row.amount}</td>
                                <td><span className="admin-management-pill">{String(row.status).replaceAll("_", " ")}</span></td>
                                <td>{String(row.wallet_status).replaceAll("_", " ")}</td>
                            </tr>
                        ))}</tbody>
                    </table>
                </div>
            )}

            {!loading && !error && tab === "returns" && pagination && (
                <footer className="admin-management-pagination">
                    <span>Showing {returnRows.length} of {pagination.count} return requests</span>
                    <div>
                        <button
                            type="button"
                            disabled={!pagination.previous}
                            onClick={() => {
                                startLoading();
                                setPage((value) => Math.max(value - 1, 1));
                            }}
                        >
                            Previous
                        </button>
                        <span>Page {pagination.page} of {pagination.total_pages}</span>
                        <button
                            type="button"
                            disabled={!pagination.next}
                            onClick={() => {
                                startLoading();
                                setPage((value) => value + 1);
                            }}
                        >
                            Next
                        </button>
                    </div>
                </footer>
            )}

            {selectedRequest && (
                <ReturnReviewModal
                    request={selectedRequest}
                    onClose={() => setSelectedRequest(null)}
                    onUpdated={() => {
                        setSelectedRequest(null);
                        startLoading();
                        setReload((value) => value + 1);
                    }}
                />
            )}
        </section>
    );
}
