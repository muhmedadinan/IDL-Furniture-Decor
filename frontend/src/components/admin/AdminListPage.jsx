import { useEffect, useState } from "react";
import { Plus, Search, X } from "lucide-react";
import "./AdminManagement.css";

export default function AdminListPage({ title, description, noun, load, fields, renderRow, createLabel, onCreate, filters = [] }) {
    const [rows, setRows] = useState([]);
    const [queryInput, setQueryInput] = useState("");
    const [search, setSearch] = useState("");
    const [filterValues, setFilterValues] = useState({});
    const [page, setPage] = useState(1);
    const [pagination, setPagination] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [reload, setReload] = useState(0);
    useEffect(() => {
        const normalizedSearch = queryInput.trim();
        if (normalizedSearch === search) return undefined;

        const debounceTimer = window.setTimeout(() => {
            setLoading(true);
            setPage(1);
            setSearch(normalizedSearch);
        }, 300);

        return () => window.clearTimeout(debounceTimer);
    }, [queryInput, search]);
    useEffect(() => {
        const controller = new AbortController();
        load({ page, pageSize: 10, search, ...filterValues, signal: controller.signal }).then((response) => {
            if (controller.signal.aborted) return;
            const list = response?.[fields.collection];
            if (!response?.success || !Array.isArray(list)) throw new Error(response?.message || `${noun} could not be loaded.`);
            setRows(list);
            setPagination(response);
            setError("");
        }).catch((requestError) => {
            if (!controller.signal.aborted) setError(requestError.response?.data?.message || requestError.message || `${noun} could not be loaded.`);
        }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
        return () => controller.abort();
    }, [fields.collection, filterValues, load, noun, page, reload, search]);
    const applySearch = (event) => {
        event.preventDefault();
        const normalizedSearch = queryInput.trim();
        if (normalizedSearch !== search) {
            setLoading(true);
            setPage(1);
            setSearch(normalizedSearch);
        }
    };
    const clearSearch = () => {
        setQueryInput("");
        if (search !== "") {
            setLoading(true);
            setPage(1);
            setSearch("");
        }
    };
    return <section className="admin-management-page">
        <header className="admin-management-heading"><div><h2>{title}</h2><p>{description}</p></div>{onCreate && <button type="button" className="admin-management-primary" onClick={onCreate}><Plus size={16} />{createLabel || `Add ${noun}`}</button>}</header>
        <form className="admin-management-toolbar" onSubmit={applySearch}><label className="admin-management-search"><Search size={16} aria-hidden="true"/><input type="search" aria-label={`Search ${noun.toLowerCase()}`} value={queryInput} onChange={(event) => setQueryInput(event.target.value)} placeholder={`Search ${noun.toLowerCase()}…`} autoComplete="off" />{queryInput && <button type="button" className="admin-management-search-clear" onClick={clearSearch} aria-label={`Clear ${noun.toLowerCase()} search`}><X size={15} aria-hidden="true" /></button>}</label>{filters.map((filter) => <label key={filter.name}><span className="admin-sr-only">{filter.label}</span><select aria-label={filter.label} value={filterValues[filter.name] || ""} onChange={(event) => { setLoading(true); setPage(1); setFilterValues((old) => ({ ...old, [filter.name]: event.target.value })); }}><option value="">All {filter.label.toLowerCase()}</option>{filter.options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>)}<button type="submit" className="admin-management-secondary">Search</button></form>
        {loading ? <div className="admin-management-state" role="status">Loading {noun.toLowerCase()}…</div> : error ? <div className="admin-management-state" role="alert"><p>{error}</p><button className="admin-management-secondary" onClick={() => { setLoading(true); setReload((value) => value + 1); }}>Try again</button></div> : rows.length === 0 ? <div className="admin-management-state"><strong>No {noun.toLowerCase()} found.</strong><p>Try another search or filter.</p></div> : <div className="admin-management-table-wrap"><table className="admin-management-table"><thead><tr>{fields.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead><tbody>{rows.map(renderRow)}</tbody></table></div>}
        {!loading && !error && pagination && <footer className="admin-management-pagination"><span>Showing {rows.length} of {pagination.count} {noun.toLowerCase()}</span><div><button disabled={!pagination.previous} onClick={() => { setLoading(true); setPage((value) => value - 1); }}>Previous</button><span>Page {pagination.page} of {pagination.total_pages}</span><button disabled={!pagination.next} onClick={() => { setLoading(true); setPage((value) => value + 1); }}>Next</button></div></footer>}
    </section>;
}
