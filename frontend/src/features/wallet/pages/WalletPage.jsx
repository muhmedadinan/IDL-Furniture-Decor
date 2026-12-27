import { useEffect, useRef, useState } from "react";
import { ArrowDownLeft, ArrowUpRight, Wallet as WalletIcon } from "lucide-react";

import LoadingSpinner from "../../../components/common/LoadingSpinner";
import MainLayout from "../../../layouts/storefront/MainLayout";
import { getWalletSummary, getWalletTransactions } from "../../../services/walletService.js";
import "./WalletPage.css";

const formatAmount = (value, currency = "INR") => {
    const amount = Number(value);
    if (!Number.isFinite(amount)) return "Amount unavailable";
    try {
        return new Intl.NumberFormat("en-IN", {
            style: "currency",
            currency,
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        }).format(amount);
    } catch {
        return `${currency} ${amount.toFixed(2)}`;
    }
};

const formatDateTime = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.valueOf())
        ? "Date unavailable"
        : new Intl.DateTimeFormat("en-IN", {
            day: "numeric",
            month: "short",
            year: "numeric",
            hour: "numeric",
            minute: "2-digit",
        }).format(date);
};

const getRequestError = (error) => (
    error.response?.data?.message
    || error.response?.data?.detail
    || "Your Wallet could not be loaded. Check your connection and try again."
);

export function WalletPageContent({
    summary,
    transactions = [],
    pagination,
    loading = false,
    error = "",
    onRetry,
    onPageChange,
}) {
    if (loading && !summary) {
        return <div className="customer-wallet-loading"><LoadingSpinner message="Loading your Wallet…" /></div>;
    }

    if (error && !summary) {
        return (
            <section className="customer-wallet-state" role="alert">
                <h2>Your Wallet could not be loaded</h2>
                <p>{error}</p>
                <button type="button" onClick={onRetry} disabled={loading}>Try again</button>
            </section>
        );
    }

    return (
        <>
            {summary && (
                <div className="customer-wallet-refresh-controls">
                    <button type="button" onClick={onRetry} disabled={loading}>Refresh Wallet</button>
                </div>
            )}
            {error && (
                <section className="customer-wallet-error" role="alert">
                    <p>{error}</p>
                    <button type="button" onClick={onRetry} disabled={loading}>Try again</button>
                </section>
            )}
            {loading && summary && <p className="customer-wallet-refreshing" role="status">Refreshing your Wallet…</p>}

            {summary && (
                <section className="customer-wallet-balances" aria-label="Wallet balances">
                    <article className="customer-wallet-balance-card">
                        <span className="customer-wallet-balance-icon"><WalletIcon aria-hidden="true" /></span>
                        <div>
                            <p>Total balance</p>
                            <strong>{formatAmount(summary.balance, summary.currency)}</strong>
                        </div>
                        <span className="customer-wallet-currency">{summary.currency}</span>
                    </article>
                    <article className="customer-wallet-balance-card customer-wallet-balance-card--available">
                        <div>
                            <p>Available to use</p>
                            <strong>{formatAmount(summary.available_balance, summary.currency)}</strong>
                            <span>After active checkout holds</span>
                        </div>
                        <span className="customer-wallet-currency">{summary.currency}</span>
                    </article>
                </section>
            )}

            <section className="customer-wallet-history" aria-labelledby="customer-wallet-history-heading">
                <div className="customer-wallet-history-heading">
                    <div>
                        <p className="customer-wallet-eyebrow">ACTIVITY</p>
                        <h2 id="customer-wallet-history-heading">Transaction history</h2>
                    </div>
                    {pagination && <span>{pagination.count} transactions</span>}
                </div>

                {transactions.length === 0 ? (
                    <div className="customer-wallet-empty" role="status">
                        <p>No Wallet transactions yet</p>
                        <span>Credits and checkout payments will appear here.</span>
                    </div>
                ) : (
                    <div className="customer-wallet-transaction-list">
                        {transactions.map((transaction) => {
                            const isCredit = String(transaction.entry_type).toLowerCase() === "credit";
                            const Indicator = isCredit ? ArrowDownLeft : ArrowUpRight;
                            return (
                                <article className="customer-wallet-transaction" key={transaction.id}>
                                    <span className={`customer-wallet-entry-indicator ${isCredit ? "is-credit" : "is-debit"}`} aria-hidden="true">
                                        <Indicator />
                                    </span>
                                    <div className="customer-wallet-transaction-reason">
                                        <strong>{transaction.reason_label || "Wallet transaction"}</strong>
                                        <time dateTime={transaction.created_at}>{formatDateTime(transaction.created_at)}</time>
                                    </div>
                                    <span className={`customer-wallet-entry-type ${isCredit ? "is-credit" : "is-debit"}`}>
                                        {isCredit ? "Credit" : "Debit"}
                                    </span>
                                    <div className="customer-wallet-transaction-amounts">
                                        <strong className={isCredit ? "is-credit" : "is-debit"}>
                                            {isCredit ? "+" : "−"}{formatAmount(transaction.amount, transaction.currency)}
                                        </strong>
                                        <span>Balance {formatAmount(transaction.balance_after, transaction.currency)}</span>
                                    </div>
                                </article>
                            );
                        })}
                    </div>
                )}

                {pagination && pagination.total_pages > 1 && (
                    <nav className="customer-wallet-pagination" aria-label="Wallet transaction pages">
                        <button type="button" onClick={() => onPageChange(pagination.page - 1)} disabled={!pagination.previous || loading}>
                            Previous
                        </button>
                        <span>Page {pagination.page} of {pagination.total_pages}</span>
                        <button type="button" onClick={() => onPageChange(pagination.page + 1)} disabled={!pagination.next || loading}>
                            Next
                        </button>
                    </nav>
                )}
            </section>
        </>
    );
}

export default function WalletPage() {
    const [summary, setSummary] = useState(null);
    const [transactions, setTransactions] = useState([]);
    const [pagination, setPagination] = useState(null);
    const [page, setPage] = useState(1);
    const [retryKey, setRetryKey] = useState(0);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const requestId = useRef(0);

    useEffect(() => {
        const controller = new AbortController();
        const currentRequest = ++requestId.current;

        Promise.all([
            getWalletSummary({ signal: controller.signal }),
            getWalletTransactions({ page, pageSize: 20, signal: controller.signal }),
        ])
            .then(([summaryResponse, transactionResponse]) => {
                if (controller.signal.aborted || currentRequest !== requestId.current) return;
                if (!summaryResponse?.success || !summaryResponse.wallet) {
                    throw new Error("The Wallet balance response was invalid.");
                }
                if (!transactionResponse?.success || !Array.isArray(transactionResponse.transactions)) {
                    throw new Error("The Wallet history response was invalid.");
                }
                setSummary(summaryResponse.wallet);
                setTransactions(transactionResponse.transactions);
                setPagination({
                    count: transactionResponse.count,
                    page: transactionResponse.page,
                    page_size: transactionResponse.page_size,
                    total_pages: transactionResponse.total_pages,
                    next: transactionResponse.next,
                    previous: transactionResponse.previous,
                });
            })
            .catch((requestError) => {
                if (!controller.signal.aborted && currentRequest === requestId.current) {
                    setError(getRequestError(requestError));
                }
            })
            .finally(() => {
                if (!controller.signal.aborted && currentRequest === requestId.current) setLoading(false);
            });

        return () => controller.abort();
    }, [page, retryKey]);

    const retryWallet = () => {
        setLoading(true);
        setError("");
        setRetryKey((value) => value + 1);
    };

    const changePage = (nextPage) => {
        setLoading(true);
        setError("");
        setPage(nextPage);
    };

    return (
        <MainLayout>
            <main className="customer-wallet-page" aria-busy={loading}>
                <header className="customer-wallet-heading">
                    <p className="customer-wallet-eyebrow">MY ACCOUNT</p>
                    <h1>My Wallet</h1>
                    <p>Your balance and Wallet activity.</p>
                </header>
                <WalletPageContent
                    summary={summary}
                    transactions={transactions}
                    pagination={pagination}
                    loading={loading}
                    error={error}
                    onRetry={retryWallet}
                    onPageChange={changePage}
                />
            </main>
        </MainLayout>
    );
}
