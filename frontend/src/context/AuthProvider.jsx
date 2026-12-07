import { useEffect, useState } from "react";
import { getProfile } from "../services/accountService";
import { markAuthSessionChanged } from "../services/authSession";
import { AuthContext } from "./AuthContext";

const getStoredAuthState = () => {
    const accessToken = sessionStorage.getItem("access_token");
    const refreshToken = sessionStorage.getItem("refresh_token");
    const storedUser = sessionStorage.getItem("user");

    if ((accessToken || refreshToken) && refreshToken && storedUser) {
        try {
            const user = JSON.parse(storedUser);
            if (!user || !["customer", "admin"].includes(user.role)) {
                throw new Error("Stored user role is invalid.");
            }
            return {
                user,
                isAuthenticated: true,
                loading: false,
            };
        } catch {
            sessionStorage.removeItem("access_token");
            sessionStorage.removeItem("refresh_token");
            sessionStorage.removeItem("user");
        }
    }

    sessionStorage.removeItem("access_token");
    sessionStorage.removeItem("refresh_token");
    sessionStorage.removeItem("user");
    return { user: null, isAuthenticated: false, loading: false };
};

export const AuthProvider = ({ children }) => {
    const [authState, setAuthState] = useState(getStoredAuthState);
    const { user, isAuthenticated, loading } = authState;

    // Load the authenticated customer's canonical profile once per session so
    // persisted login data (which omits profile_image) is restored as well.
    useEffect(() => {
        if (!isAuthenticated || user?.role !== "customer" || !user?.id) {
            return undefined;
        }

        let active = true;
        getProfile()
            .then(({ user: profile }) => {
                if (!active || profile?.id !== user.id) return;
                setAuthState((current) => {
                    if (!current.user || current.user.id !== profile.id) return current;
                    const nextUser = { ...current.user, ...profile };
                    sessionStorage.setItem("user", JSON.stringify(nextUser));
                    return { ...current, user: nextUser };
                });
            })
            .catch(() => {
                // Keep the restored session usable if profile loading is unavailable.
            });

        return () => { active = false; };
    }, [isAuthenticated, user?.id, user?.role]);

    // Update authentication after successful login
    const login = (userData, tokens) => {
        markAuthSessionChanged();
        sessionStorage.setItem("access_token", tokens.access);
        sessionStorage.setItem("refresh_token", tokens.refresh);
        sessionStorage.setItem("user", JSON.stringify(userData));

        setAuthState({ user: userData, isAuthenticated: true, loading: false });
    };

    const updateUser = (userData) => {
        setAuthState((current) => {
            const nextUser = { ...current.user, ...userData };
            sessionStorage.setItem("user", JSON.stringify(nextUser));
            return { ...current, user: nextUser };
        });
    };

    // Clear authentication after logout
    const logout = () => {
        markAuthSessionChanged();
        sessionStorage.removeItem("access_token");
        sessionStorage.removeItem("refresh_token");
        sessionStorage.removeItem("user");

        setAuthState({ user: null, isAuthenticated: false, loading: false });
    };

    const value = {
        user,
        isAuthenticated,
        loading,
        login,
        logout,
        updateUser,
    };

    return (
        <AuthContext.Provider value={value}>
            {children}
        </AuthContext.Provider>
    );
};
