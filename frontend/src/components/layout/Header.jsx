import { useEffect, useRef, useState } from "react";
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
  ChevronDown,
} from "lucide-react";
import { getCustomerCategories } from "../../services/customerCategoryService.js";
import { getCustomerCategoryShopUrl } from "../../utils/customerCategoryNavigation.js";
import LogoutConfirmationDialog from "../common/LogoutConfirmationDialog.jsx";

import "./Header.css";

export function HeaderCategoriesMenu({ open, categories, loading, error, onRetry, onSelect }) {
  if (!open) return null;

  const visibleCategories = (categories || []).filter((category) => (
    category?.id !== undefined
    && category.id !== null
    && String(category.id).length > 0
    && category?.name
    && category.is_active !== false
    && category.is_deleted !== true
  ));

  return (
    <div id="header-categories-menu" className="header-categories-menu" role="group" aria-label="Product categories">
      {loading ? (
        <p role="status">Loading categories...</p>
      ) : error ? (
        <div className="header-categories-message" role="alert">
          <span>Categories could not be loaded. {error}</span>
          <button type="button" onClick={onRetry}>Retry</button>
        </div>
      ) : visibleCategories.length ? (
        <ul>
          {visibleCategories.map((category) => (
            <li key={category.id}>
              <Link to={getCustomerCategoryShopUrl(category.id)} onClick={onSelect}>
                {category.name}
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p role="status">No categories are available right now.</p>
      )}
    </div>
  );
}

export function HeaderAccountMenu({ open, menuRef, onSelect, onLogout, onKeyDown }) {
  if (!open) return null;

  return (
    <div
      ref={menuRef}
      id="header-account-menu"
      className="header-account-menu"
      role="menu"
      aria-label="Customer account"
      onKeyDown={onKeyDown}
    >
      <Link role="menuitem" to="/profile" onClick={onSelect}>My Profile</Link>
      <Link role="menuitem" to="/addresses" onClick={onSelect}>Saved Addresses</Link>
      <Link role="menuitem" to="/orders" onClick={onSelect}>Orders</Link>
      <Link role="menuitem" to="/wallet" onClick={onSelect}>Wallet</Link>
      <Link role="menuitem" to="/wishlist" onClick={onSelect}>Wishlist</Link>
      <button role="menuitem" type="button" onClick={onLogout}>Logout</button>
    </div>
  );
}

function Header() {
  const [menuOpen, setMenuOpen] = useState(false);
  const [categoriesOpen, setCategoriesOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [logoutDialogOpen, setLogoutDialogOpen] = useState(false);
  const [logoutPending, setLogoutPending] = useState(false);
  const [categories, setCategories] = useState(null);
  const [categoriesError, setCategoriesError] = useState("");
  const [categoryLoadAttempt, setCategoryLoadAttempt] = useState(0);
  const [failedImage, setFailedImage] = useState(null);
  const categoriesToggleRef = useRef(null);
  const accountContainerRef = useRef(null);
  const accountMenuRef = useRef(null);
  const accountToggleRef = useRef(null);
  const logoutInProgressRef = useRef(false);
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
  const categoriesLoading = categoriesOpen && categories === null && !categoriesError;

  const closeMenu = () => {
    setMenuOpen(false);
    setCategoriesOpen(false);
    setAccountOpen(false);
  };

  const requestHeaderLogout = () => {
    setLogoutPending(false);
    setAccountOpen(false);
    setLogoutDialogOpen(true);
  };

  const cancelHeaderLogout = () => {
    if (logoutPending) return;
    setLogoutDialogOpen(false);
  };

  const confirmHeaderLogout = () => {
    if (logoutInProgressRef.current) return;
    logoutInProgressRef.current = true;
    setLogoutPending(true);
    try {
      logout();
      setLogoutDialogOpen(false);
      closeMenu();
      navigate("/login", { replace: true });
    } catch {
      logoutInProgressRef.current = false;
      setLogoutPending(false);
    }
  };

  useEffect(() => {
    if (!categoriesOpen || categories !== null) return undefined;

    const controller = new AbortController();
    getCustomerCategories({ signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        if (!response?.success || !Array.isArray(response.categories)) {
          throw new Error(response?.message || "The category response was invalid.");
        }
        setCategories(response.categories);
      })
      .catch((requestError) => {
        if (!controller.signal.aborted) {
          setCategoriesError(
            requestError.response?.data?.message
            || requestError.response?.data?.detail
            || requestError.message
            || "Please try again.",
          );
        }
      });

    return () => controller.abort();
  }, [categoriesOpen, categories, categoryLoadAttempt]);

  useEffect(() => {
    if (!categoriesOpen) return undefined;
    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        setCategoriesOpen(false);
        categoriesToggleRef.current?.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [categoriesOpen]);

  useEffect(() => {
    if (!accountOpen) return undefined;
    const handlePointerDown = (event) => {
      if (!accountContainerRef.current?.contains(event.target)) setAccountOpen(false);
    };
    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        setAccountOpen(false);
        accountToggleRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [accountOpen]);

  useEffect(() => {
    if (accountOpen) accountMenuRef.current?.querySelector('[role="menuitem"]')?.focus();
  }, [accountOpen]);

  const handleAccountMenuKeyDown = (event) => {
    const items = [...(accountMenuRef.current?.querySelectorAll('[role="menuitem"]') || [])];
    if (!items.length) return;
    const currentIndex = items.indexOf(document.activeElement);
    let nextIndex;
    if (event.key === "ArrowDown") nextIndex = (currentIndex + 1) % items.length;
    else if (event.key === "ArrowUp") nextIndex = (currentIndex - 1 + items.length) % items.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = items.length - 1;
    else return;
    event.preventDefault();
    items[nextIndex]?.focus();
  };

  const toggleCategories = () => {
    if (categoriesOpen) setCategoriesOpen(false);
    else {
      setCategoriesError("");
      setCategoriesOpen(true);
    }
  };

  return (
    <>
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
          <div className="header-categories-item">
            <button
              ref={categoriesToggleRef}
              type="button"
              className="header-categories-toggle"
              aria-expanded={categoriesOpen}
              aria-controls="header-categories-menu"
              onClick={toggleCategories}
            >
              Categories <ChevronDown aria-hidden="true" />
            </button>
            <HeaderCategoriesMenu
              open={categoriesOpen}
              categories={categories}
              loading={categoriesLoading}
              error={categoriesError}
              onRetry={() => {
                setCategoriesError("");
                setCategoryLoadAttempt((attempt) => attempt + 1);
              }}
              onSelect={closeMenu}
            />
          </div>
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

          {isAuthenticated ? (
            <div className="header-account" ref={accountContainerRef}>
              <button
                ref={accountToggleRef}
                type="button"
                aria-label="Open account menu"
                aria-haspopup="menu"
                aria-expanded={accountOpen}
                aria-controls="header-account-menu"
                className="header-icon account-header-link"
                onClick={() => setAccountOpen((open) => !open)}
              >
                <span className="header-avatar" aria-hidden="true">
                  {imageUrl && failedImage !== imageFailureKey ? (
                    <img key={imageFailureKey} src={imageUrl} alt="" onError={() => setFailedImage(imageFailureKey)} />
                  ) : <UserRound />}
                </span>
              </button>
              <HeaderAccountMenu
                open={accountOpen}
                menuRef={accountMenuRef}
                onSelect={closeMenu}
                onLogout={requestHeaderLogout}
                onKeyDown={handleAccountMenuKeyDown}
              />
            </div>
          ) : <Link to="/login" aria-label="Account" className="header-icon"><UserRound /></Link>}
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
    <LogoutConfirmationDialog
      open={logoutDialogOpen}
      accountType="customer"
      pending={logoutPending}
      returnFocusRef={accountToggleRef}
      onCancel={cancelHeaderLogout}
      onConfirm={confirmHeaderLogout}
    />
    </>
  );
}

export default Header;
