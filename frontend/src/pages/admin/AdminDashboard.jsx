import {
    ArrowUpRight,
    ClipboardList,
    Package,
    UsersRound,
    Wallet,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import "./AdminDashboard.css";

const summaryItems = [
    { label: "Total Customers", icon: UsersRound },
    { label: "Total Products", icon: Package },
    { label: "Total Orders", icon: ClipboardList },
    { label: "Total Revenue", icon: Wallet },
];

const upcomingSections = ["Customer management", "Product catalog", "Order operations"];

export default function AdminDashboard() {
    const { user } = useAuth();
    const firstName = user?.full_name?.trim().split(/\s+/)[0] || "there";

    return (
        <div className="admin-dashboard">
            <section className="admin-welcome-panel">
                <div>
                    <p className="admin-eyebrow">STORE OVERVIEW</p>
                    <h2>Welcome back, {firstName}</h2>
                    <p className="admin-welcome-copy">Your store workspace is ready. Dashboard data will appear as each admin module is connected.</p>
                </div>
                <span className="admin-welcome-icon" aria-hidden="true"><ArrowUpRight size={23} /></span>
            </section>

            <section className="admin-summary-section" aria-labelledby="admin-summary-title">
                <div className="admin-section-heading">
                    <div>
                        <h3 id="admin-summary-title">Store summary</h3>
                        <p>Business metrics are not connected yet.</p>
                    </div>
                    <span className="admin-data-status">Not available yet</span>
                </div>
                <div className="admin-summary-grid">
                    {summaryItems.map(({ label, icon: Icon }) => (
                        <article className="admin-summary-card" key={label}>
                            <div className="admin-summary-card-top">
                                <span>{label}</span>
                                <span className="admin-summary-icon" aria-hidden="true"><Icon size={18} /></span>
                            </div>
                            <strong aria-label={`${label}: not available yet`}>—</strong>
                            <small>Not available yet</small>
                        </article>
                    ))}
                </div>
            </section>

            <div className="admin-dashboard-lower-grid">
                <section className="admin-panel" aria-labelledby="admin-activity-title">
                    <div className="admin-section-heading">
                        <div>
                            <h3 id="admin-activity-title">Recent activity</h3>
                            <p>Updates from your store will appear here.</p>
                        </div>
                    </div>
                    <div className="admin-empty-state">
                        <span className="admin-empty-icon" aria-hidden="true"><ClipboardList size={20} /></span>
                        <strong>No activity feed yet</strong>
                        <p>Activity will be available when store management modules are connected.</p>
                    </div>
                </section>

                <section className="admin-panel admin-quick-panel" aria-labelledby="admin-quick-title">
                    <div className="admin-section-heading">
                        <div>
                            <h3 id="admin-quick-title">Quick navigation</h3>
                            <p>Jump into your workspace.</p>
                        </div>
                    </div>
                    <Link to="/admin/dashboard" className="admin-quick-link">
                        <span className="admin-quick-link-icon"><ArrowUpRight size={17} /></span>
                        <span><strong>Dashboard</strong><small>View store overview</small></span>
                        <ArrowUpRight className="admin-quick-arrow" size={16} />
                    </Link>
                    {upcomingSections.map((section) => (
                        <div className="admin-quick-disabled" key={section} aria-disabled="true">
                            <span className="admin-quick-link-icon"><Package size={17} /></span>
                            <span><strong>{section}</strong><small>Available in a later phase</small></span>
                        </div>
                    ))}
                </section>
            </div>
        </div>
    );
}
