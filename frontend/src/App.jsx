import { Routes, Route } from "react-router-dom";
import ProtectedRoute from "./components/common/ProtectedRoute";
import AdminProtectedRoute from "./components/common/AdminProtectedRoute";
import CartPage from "./pages/cart/CartPage";
import CheckoutPage from "./pages/checkout/CheckoutPage";
import MyOrdersPage from "./pages/orders/MyOrdersPage";
import OrderDetailsPage from "./pages/orders/OrderDetailsPage";
import WishlistPage from "./pages/wishlist/WishlistPage";

import HomePage from "./pages/home/HomePage";
import ProductListing from "./pages/home/ProductListing";
import ProductDetails from "./pages/home/ProductDetails";
import Register from "./pages/auth/Register";
import VerifyOTP from "./pages/auth/VerifyOTP";
import Login from "./pages/auth/Login";
import AdminLogin from "./pages/admin/AdminLogin";
import AdminLayout from "./components/layout/AdminLayout";
import AdminDashboard from "./pages/admin/AdminDashboard";
import AdminCustomers from "./pages/admin/AdminCustomers";
import AdminCustomerDetails from "./pages/admin/AdminCustomerDetails";
import AdminCategories from "./pages/admin/AdminCategories";
import AdminProducts from "./pages/admin/AdminProducts";
import AdminProductCreate from "./pages/admin/AdminProductCreate";
import AdminProductEdit from "./pages/admin/AdminProductEdit";
import AdminSettings from "./pages/admin/AdminSettings.jsx";
import AdminPaymentReconciliation from "./pages/admin/AdminPaymentReconciliation.jsx";
import ForgotPassword from "./pages/auth/ForgotPassword";
import VerifyResetOTP from "./pages/auth/VerifyResetOTP";
import ResetPassword from "./pages/auth/ResetPassword";

import Profile from "./pages/account/Profile";
import EditProfile from "./pages/account/EditProfile";
import Addresses from "./pages/account/Addresses";

import NotFound from "./pages/NotFound";

const App = () => {
    return (
        <Routes>
            {/* Public routes */}
            <Route path="/" element={<HomePage />} />
            <Route path="/shop" element={<ProductListing />} />
            <Route path="/product/:slug" element={<ProductDetails />} />
            <Route path="/login" element={<Login />} />
            <Route path="/admin/login" element={<AdminLogin />} />
            <Route path="/register" element={<Register />} />
            <Route path="/verify-otp" element={<VerifyOTP />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/verify-reset-otp" element={<VerifyResetOTP />} />
            <Route path="/reset-password" element={<ResetPassword />} />

            {/* Protected customer routes */}
            <Route element={<ProtectedRoute />}>
                <Route path="/cart" element={<CartPage />} />
                <Route path="/checkout" element={<CheckoutPage />} />
                <Route path="/orders" element={<MyOrdersPage />} />
                <Route path="/orders/:orderId" element={<OrderDetailsPage />} />
                <Route path="/wishlist" element={<WishlistPage />} />
                <Route path="/profile" element={<Profile />} />
                <Route path="/edit-profile" element={<EditProfile />} />
                <Route path="/addresses" element={<Addresses />} />
            </Route>

            {/* Admin-only routes */}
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
                    <Route path="settings" element={<AdminSettings />} />
                </Route>
            </Route>

            {/* Not found */}
            <Route path="*" element={<NotFound />} />
        </Routes>
    );
};

export default App;
