import { ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";

import authLoungeImage from "../../assets/auth-lounge.jpg";
import "./AuthLayout.css";

export default function AuthLayout({
    title,
    subtitle,
    children,
    theme = "",
    variant = "",
}) {
    const className = [
        "auth-layout",
        theme ? `auth-layout--${theme}` : "",
        variant === "split" ? "auth-layout--split" : "",
    ].filter(Boolean).join(" ");

    if (variant === "split") {
        return (
            <div className={className}>
                <aside className="auth-split-media" aria-label="IDL Lounge Series">
                    <img
                        className="auth-split-media-img"
                        src={authLoungeImage}
                        alt="Minimalist living room with dark bouclé sofa, solid teak coffee table, and warm arched floor lamp"
                    />
                    <div className="auth-split-media-scrim" aria-hidden="true" />
                    <Link to="/" className="auth-split-brand">
                        <strong>IDL</strong>
                        <span>Furniture &amp; Decor</span>
                    </Link>
                    <div className="auth-split-caption">
                        <p className="auth-split-eyebrow">IDL LOUNGE SERIES</p>
                        <p>
                            Solid teak, tailored bouclé, and warm architectural lighting
                            crafted for quiet living.
                        </p>
                    </div>
                </aside>

                <div className="auth-split-panel">
                    <div className="auth-split-topbar">
                        <Link to="/" className="auth-split-mobile-brand">
                            IDL Furniture &amp; Decor
                        </Link>
                        <Link to="/" className="auth-split-back">
                            <ArrowLeft size={15} aria-hidden="true" />
                            <span>Back to Store</span>
                        </Link>
                    </div>

                    <main className="auth-content">
                        <div className="auth-card">
                            <h1>{title}</h1>
                            {subtitle && <p className="auth-subtitle">{subtitle}</p>}
                            <div className="auth-form-content">{children}</div>
                        </div>
                    </main>

                    <footer className="auth-split-footer">
                        <span>© {new Date().getFullYear()} IDL Furniture &amp; Decor</span>
                        <div className="auth-split-footer-links">
                            <span>Privacy</span>
                            <span>Terms</span>
                        </div>
                    </footer>
                </div>
            </div>
        );
    }

    return (
        <div className={className}>
            <div className="auth-brand">
                <Link to="/" className="auth-logo">IDL Furniture &amp; Decor</Link>
            </div>
            <main className="auth-content">
                <div className="auth-card">
                    <h1>{title}</h1>
                    {subtitle && <p className="auth-subtitle">{subtitle}</p>}
                    <div className="auth-form-content">{children}</div>
                </div>
            </main>
        </div>
    );
}
