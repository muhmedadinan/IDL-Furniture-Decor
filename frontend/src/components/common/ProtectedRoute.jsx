import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import LoadingSpinner from "./LoadingSpinner";

const ProtectedRoute = () => {
    const { isAuthenticated, loading, user } = useAuth();
    const location = useLocation();

    // Wait until authentication restoration finishes
    if (loading) {
        return <LoadingSpinner />;
    }

    // Redirect guests to login
    if (!isAuthenticated) {
        return (
            <Navigate
                to="/login"
                replace
                state={{ from: location }}
            />
        );
    }

    // Customer-only pages must not trigger customer APIs for admin sessions.
    if (user?.role !== "customer") {
        return <Navigate to={user?.role === "admin" ? "/admin/dashboard" : "/login"} replace />;
    }

    // Allow authenticated customers
    return <Outlet />;
};

export default ProtectedRoute;
