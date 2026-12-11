import { Link } from "react-router-dom";
import "./AuthLayout.css";

function AuthLayout({ title, subtitle, children, theme = "" }) {
  return (
    <div className={`auth-layout${theme ? ` auth-layout--${theme}` : ""}`}>
      <div className="auth-brand">
        <Link to="/" className="auth-logo">
          IDL Furniture & Decor
        </Link>
      </div>

      <main className="auth-content">
        <div className="auth-card">
          <h1>{title}</h1>

          {subtitle && (
            <p className="auth-subtitle">{subtitle}</p>
          )}

          <div className="auth-form-content">
            {children}
          </div>
        </div>
      </main>
    </div>
  );
}

export default AuthLayout;
