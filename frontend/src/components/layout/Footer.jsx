import { Link } from "react-router-dom";

import {
  Users,
  Camera,
  MessageCircle,
  Mail,
  Phone,
  MapPin,
} from "lucide-react";

import "./Footer.css";

function Footer() {
  return (
    <footer className="site-footer">

      <div className="footer-container">

        {/* Brand Information */}
        <div className="footer-column footer-brand">
          <h2>IDL Furniture & Decor</h2>

          <p>
            Transform your home with beautiful furniture
            and timeless designs. Discover comfort,
            quality and elegance with us.
          </p>

          <div className="footer-socials">
            <a href="https://facebook.com" aria-label="Facebook">
              <Users />
            </a>

            <a href="https://instagram.com" aria-label="Instagram">
              <Camera />
            </a>

            <a href="https://twitter.com" aria-label="Twitter">
              <MessageCircle />
            </a>
          </div>
        </div>

        {/* Quick Links */}
        <div className="footer-column">
          <h3>Quick Links</h3>

          <Link to="/">Home</Link>
          <Link to="/shop">Shop</Link>
          <Link to="/categories">Categories</Link>
          <Link to="/about">About Us</Link>
          <Link to="/contact">Contact Us</Link>
        </div>

        {/* Customer Service */}
        <div className="footer-column">
          <h3>Customer Service</h3>

          <Link to="/profile">My Account</Link>
          <Link to="/orders">My Orders</Link>
          <Link to="/wishlist">Wishlist</Link>
          <Link to="/cart">Shopping Cart</Link>
          <Link to="/faq">FAQs</Link>
        </div>

        {/* Contact Information */}
        <div className="footer-column">
          <h3>Contact Information</h3>

          <p>
            <MapPin />
            MG Road Design Pavilion, Kochi, Kerala 682016
          </p>

          <p>
            <Phone />
            +91 484 555 0194
          </p>

          <p>
            <Mail />
            hello@idlfurniture.example
          </p>
        </div>

      </div>

      {/* Bottom Footer */}
      <div className="footer-bottom">
        <p>
          © {new Date().getFullYear()} IDL Furniture & Decor.
          All rights reserved.
        </p>
      </div>

    </footer>
  );
}

export default Footer;