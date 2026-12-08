import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { useCart } from "../../context/CartContext.js";
import {
  Search,
  Heart,
  ShoppingCart,
  UserRound,
  Menu,
  X,
} from "lucide-react";

import "./Header.css";

function Header() {
  const [menuOpen, setMenuOpen] = useState(false);
  const [failedImage, setFailedImage] = useState(null);
  const { isAuthenticated, user, logout } = useAuth();
  const { itemCount, loading: cartLoading } = useCart();
  const showCartCount = isAuthenticated
    && user?.role === "customer"
    && !cartLoading
    && itemCount > 0;
  const navigate = useNavigate();
  const imageUrl = user?.profile_image
    ? (() => {
      try {
        return new URL(user.profile_image, import.meta.env.VITE_API_BASE_URL).href;
      } catch {
        return null;
      }
    })()
    : null;
  const imageFailureKey = imageUrl ? `${user?.id}:${imageUrl}` : null;

  const closeMenu = () => setMenuOpen(false);

  return (
    <header className="site-header">
      <div className="header-container">

        {/* Logo */}
        <Link to="/" className="header-logo" onClick={closeMenu}>
          IDL <span>Furniture & Decor</span>
        </Link>

        {/* Desktop Navigation */}
        <nav className={`header-nav ${menuOpen ? "active" : ""}`}>
          <Link to="/" onClick={closeMenu}>Home</Link>
          <Link to="/shop" onClick={closeMenu}>Shop</Link>
          <Link to="/categories" onClick={closeMenu}>Categories</Link>
          <Link to="/about" onClick={closeMenu}>About</Link>
          <Link to="/contact" onClick={closeMenu}>Contact</Link>
        </nav>

        {/* Header Actions */}
        <div className="header-actions">
          <button aria-label="Search" className="header-icon">
            <Search />
          </button>

          <Link to="/wishlist" aria-label="Wishlist" className="header-icon">
            <Heart />
          </Link>

          <Link
            to="/cart"
            aria-label={`Shopping cart${showCartCount ? `, ${itemCount} items` : ""}`}
            className="header-icon header-cart-link"
          >
            <ShoppingCart aria-hidden="true" />
            {showCartCount && (
              <span className="header-cart-count" aria-hidden="true">
                {itemCount > 99 ? "99+" : itemCount}
              </span>
            )}
          </Link>

          {isAuthenticated ? <>
            <Link to="/profile" aria-label="My account" className="header-icon account-header-link">
              <span className="header-avatar" aria-hidden="true">
                {imageUrl && failedImage !== imageFailureKey ? (
                  <img key={imageFailureKey} src={imageUrl} alt="" onError={() => setFailedImage(imageFailureKey)} />
                ) : <UserRound />}
              </span>
              <span>{user?.full_name?.split(" ")[0] || "Account"}</span>
            </Link>
            <button type="button" className="header-icon header-logout" onClick={() => { logout(); navigate("/login"); closeMenu(); }}>Log out</button>
          </> : <Link to="/login" aria-label="Account" className="header-icon"><UserRound /></Link>}
        </div>

        {/* Mobile Menu Button */}
        <button
          className="mobile-menu-button"
          onClick={() => setMenuOpen(!menuOpen)}
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          aria-expanded={menuOpen}
        >
          {menuOpen ? <X /> : <Menu />}
        </button>

      </div>
    </header>
  );
}

export default Header;
