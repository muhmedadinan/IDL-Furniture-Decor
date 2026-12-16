import { useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
    BarChart3,
    Boxes,
    CircleDollarSign,
    ClipboardList,
    CreditCard,
    Gift,
    LayoutDashboard,
    LogOut,
    Menu,
    RotateCcw,
    Settings,
    ShoppingBag,
    TicketPercent,
    UsersRound,
    X,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import LogoutConfirmationDialog from "../common/LogoutConfirmationDialog.jsx";
import "./AdminLayout.css";

const navigationItems = [
    { label: "Dashboard", path: "/admin/dashboard", icon: LayoutDashboard, available: true },
    { label: "Customers", path: "/admin/customers", icon: UsersRound, available: true },
    { label: "Products", path: "/admin/products", icon: ShoppingBag, available: true },
    { label: "Categories", path: "/admin/categories", icon: Boxes, available: true },
    { label: "Payment & Reconciliation", path: "/admin/payments", icon: CreditCard, available: true },
    { label: "Orders", icon: ClipboardList },
    { label: "Coupons", path: "/admin/coupons", icon: TicketPercent },
    { label: "Returns & Refunds", path: "/admin/returns-refunds", icon: RotateCcw },
    { label: "Offers", icon: Gift },
    { label: "Expenses", icon: CircleDollarSign },
    { label: "Settings", path: "/admin/settings", icon: Settings, available: true },
];

function getInitials(name) {
    return name?.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "A";
}

export default function AdminLayout() {
    const [drawerOpen, setDrawerOpen] = useState(false);
    const [logoutDialogOpen, setLogoutDialogOpen] = useState(false);
    const [logoutPending, setLogoutPending] = useState(false);
    const logoutButtonRef = useRef(null);
    const logoutInProgressRef = useRef(false);
    const { user, logout } = useAuth();
    const location = useLocation();
    const navigate = useNavigate();
    const adminName = user?.full_name || user?.email || "Administrator";
    const pageTitle = location.pathname.startsWith("/admin/customers")
        ? "Customers"
        : location.pathname.startsWith("/admin/categories")
            ? "Categories"
            : location.pathname.startsWith("/admin/products")
                ? "Products"
                : location.pathname.startsWith("/admin/settings")
                    ? "Settings"
                    : location.pathname.startsWith("/admin/payments")
                        ? "Payment & Reconciliation"
                        : "Dashboard";

    const requestLogout = () => {
        setLogoutPending(false);
        setLogoutDialogOpen(true);
    };

    const cancelLogout = () => {
        if (logoutPending) return;
        setLogoutDialogOpen(false);
    };

    const confirmLogout = () => {
        if (logoutInProgressRef.current) return;
        logoutInProgressRef.current = true;
        setLogoutPending(true);
        try {
            logout();
            setDrawerOpen(false);
            setLogoutDialogOpen(false);
            navigate("/admin/login", { replace: true });
        } catch {
            logoutInProgressRef.current = false;
            setLogoutPending(false);
        }
    };

    const closeDrawer = () => setDrawerOpen(false);

    return (
        <div className="admin-shell">
            {drawerOpen && (
                <button
                    type="button"
                    className="admin-drawer-backdrop"
                    aria-label="Close navigation menu"
                    onClick={closeDrawer}
                />
            )}

            <aside className={`admin-sidebar ${drawerOpen ? "admin-sidebar-open" : ""}`} aria-label="Admin navigation">
                <div className="admin-sidebar-brand-row">
                    <Link to="/admin/dashboard" className="admin-brand" onClick={closeDrawer}>
                        <span className="admin-brand-mark" aria-hidden="true">IDL</span>
                        <span className="admin-brand-copy">
                            <strong>IDL Furniture</strong>
                            <small>ADMINISTRATION</small>
                        </span>
                    </Link>
                    <button type="button" className="admin-drawer-close" aria-label="Close navigation menu" onClick={closeDrawer}>
                        <X size={20} />
                    </button>
                </div>

                <p className="admin-nav-heading">WORKSPACE</p>
                <nav className="admin-nav">
                    {navigationItems.map(({ label, path, icon: Icon, available }) => (
                        available ? (
                            <NavLink
                                key={label}
                                to={path}
                                end
                                className={({ isActive }) => `admin-nav-link${isActive ? " admin-nav-link-active" : ""}`}
                                onClick={closeDrawer}
                            >
                                <Icon size={18} aria-hidden="true" />
                                <span>{label}</span>
                            </NavLink>
                        ) : (
                            <div className="admin-nav-item-disabled" key={label} data-route={path} aria-disabled="true" title={`${label} will be available in a later phase`}>
                                <Icon size={18} aria-hidden="true" />
                                <span>{label}</span>
                                <span className="admin-nav-soon">Soon</span>
                            </div>
                        )
                    ))}
                </nav>

                <div className="admin-sidebar-bottom">
                    <div className="admin-sidebar-note">
                        <BarChart3 size={17} aria-hidden="true" />
                        <span>Store tools are being set up.</span>
                    </div>
                    <button ref={logoutButtonRef} type="button" className="admin-logout-button" onClick={requestLogout}>
                        <LogOut size={18} aria-hidden="true" />
                        <span>Log out</span>
                    </button>
                </div>
            </aside>

            <div className="admin-main-column">
                <header className="admin-topbar">
                    <div className="admin-topbar-title">
                        <button
                            type="button"
                            className="admin-menu-toggle"
                            aria-label="Open navigation menu"
                            aria-expanded={drawerOpen}
                            onClick={() => setDrawerOpen(true)}
                        >
                            <Menu size={21} />
                        </button>
                        <div>
                            <p className="admin-breadcrumb">Admin <span>/</span> {pageTitle}</p>
                            <h1>{pageTitle}</h1>
                        </div>
                    </div>

                    <div className="admin-profile" aria-label={`Signed in as ${adminName}, administrator`}>
                        <span className="admin-avatar" aria-hidden="true">{getInitials(user?.full_name)}</span>
                        <span className="admin-profile-copy">
                            <strong>{adminName}</strong>
                            <small>Administrator</small>
                        </span>
                    </div>
                </header>

                <main className="admin-content">
                    <Outlet />
                </main>
            </div>
            <LogoutConfirmationDialog
                open={logoutDialogOpen}
                accountType="admin"
                pending={logoutPending}
                returnFocusRef={logoutButtonRef}
                onCancel={cancelLogout}
                onConfirm={confirmLogout}
            />
        </div>
    );
}
