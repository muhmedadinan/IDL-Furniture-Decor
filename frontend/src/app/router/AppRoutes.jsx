import { Routes, Route } from "react-router-dom";
import ProtectedRoute from "../../components/common/ProtectedRoute";
import AdminProtectedRoute from "../../components/common/AdminProtectedRoute";
import CartPage from "../../features/cart/pages/CartPage";
import CheckoutPage from "../../features/checkout/pages/CheckoutPage";
import MyOrdersPage from "../../features/orders/pages/MyOrdersPage";
import OrderDetailsPage from "../../features/orders/pages/OrderDetailsPage";
import WishlistPage from "../../features/wishlist/pages/WishlistPage";
import WalletPage from "../../features/wallet/pages/WalletPage";
import HomePage from "../../features/products/pages/HomePage";
import AboutPage from "../../features/storefront/pages/AboutPage";
import ContactPage from "../../features/storefront/pages/ContactPage";
import ProductListing from "../../features/products/pages/ProductListing";
import ProductDetails from "../../features/products/pages/ProductDetails";
import Register from "../../features/auth/pages/Register";
import VerifyOTP from "../../features/auth/pages/VerifyOTP";
import Login from "../../features/auth/pages/Login";
import AdminLogin from "../../features/auth/pages/AdminLogin";
import AdminLayout from "../../layouts/admin/AdminLayout";
import AdminDashboard from "../../features/settings/pages/AdminDashboard";
import AdminCustomers from "../../features/profile/pages/AdminCustomers";
import AdminCustomerDetails from "../../features/profile/pages/AdminCustomerDetails";
import AdminCategories from "../../features/category/pages/AdminCategories";
import AdminProducts from "../../features/products/pages/AdminProducts";
import AdminProductCreate from "../../features/products/pages/AdminProductCreate";
import AdminProductEdit from "../../features/products/pages/AdminProductEdit";
import AdminSettings from "../../features/settings/pages/AdminSettings.jsx";
import AdminPaymentReconciliation from "../../features/payments/pages/AdminPaymentReconciliation.jsx";
import AdminOrders from "../../features/orders/pages/AdminOrders.jsx";
import AdminOrderDetails from "../../features/orders/pages/AdminOrderDetails.jsx";
import AdminInventory from "../../features/inventory/pages/AdminInventory.jsx";
import AdminPromotionPage from "../../features/offers/pages/AdminPromotionPage.jsx";
import AdminReturnsRefunds from "../../features/returns/pages/AdminReturnsRefunds.jsx";
import ForgotPassword from "../../features/auth/pages/ForgotPassword";
import VerifyResetOTP from "../../features/auth/pages/VerifyResetOTP";
import ResetPassword from "../../features/auth/pages/ResetPassword";
import Profile from "../../features/profile/pages/Profile";
import EditProfile from "../../features/profile/pages/EditProfile";
import Addresses from "../../features/addresses/pages/Addresses";
import NotFound from "../../components/common/NotFound.jsx";

export default function AppRoutes() {
    return (
        <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/about" element={<AboutPage />} />
            <Route path="/contact" element={<ContactPage />} />
            <Route path="/shop" element={<ProductListing />} />
            <Route path="/product/:slug" element={<ProductDetails />} />
            <Route path="/login" element={<Login />} />
            <Route path="/admin/login" element={<AdminLogin />} />
            <Route path="/register" element={<Register />} />
            <Route path="/verify-otp" element={<VerifyOTP />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/verify-reset-otp" element={<VerifyResetOTP />} />
            <Route path="/reset-password" element={<ResetPassword />} />

            <Route element={<ProtectedRoute />}>
                <Route path="/cart" element={<CartPage />} />
                <Route path="/checkout" element={<CheckoutPage />} />
                <Route path="/orders" element={<MyOrdersPage />} />
                <Route path="/orders/:orderId" element={<OrderDetailsPage />} />
                <Route path="/wishlist" element={<WishlistPage />} />
                <Route path="/wallet" element={<WalletPage />} />
                <Route path="/profile" element={<Profile />} />
                <Route path="/edit-profile" element={<EditProfile />} />
                <Route path="/addresses" element={<Addresses />} />
            </Route>

            <Route element={<AdminProtectedRoute />}>
                <Route path="/admin" element={<AdminLayout />}>
                    <Route path="dashboard" element={<AdminDashboard />} />
                    <Route path="customers" element={<AdminCustomers />} />
                    <Route path="customers/:customerId" element={<AdminCustomerDetails />} />
                    <Route path="categories" element={<AdminCategories />} />
                    <Route path="products/new" element={<AdminProductCreate />} />
                    <Route path="products/:productId/edit" element={<AdminProductEdit />} />
                    <Route path="products" element={<AdminProducts />} />
                    <Route path="payments" element={<AdminPaymentReconciliation />} />
                    <Route path="coupons" element={<AdminPromotionPage kind="coupon" />} />
                    <Route path="offers" element={<AdminPromotionPage kind="offer" />} />
                    <Route path="orders" element={<AdminOrders />} />
                    <Route path="orders/:orderId" element={<AdminOrderDetails />} />
                    <Route path="inventory" element={<AdminInventory />} />
                    <Route path="returns-refunds" element={<AdminReturnsRefunds />} />
                    <Route path="settings" element={<AdminSettings />} />
                </Route>
            </Route>

            <Route path="*" element={<NotFound />} />
        </Routes>
    );
}
