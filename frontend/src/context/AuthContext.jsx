import {
    createContext,
    useContext,
    useState,
    useEffect,
} from "react";
import { getProfile } from "../services/accountService";

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
    const [user, setUser] = useState(null);
    const [isAuthenticated, setIsAuthenticated] = useState(false);
    const [loading, setLoading] = useState(true);

    // Restore authentication when the application loads
    useEffect(() => {
        const accessToken = sessionStorage.getItem("access_token");
        const storedUser = sessionStorage.getItem("user");

        if (accessToken && storedUser) {
            try {
                const parsedUser = JSON.parse(storedUser);

                setUser(parsedUser);
                setIsAuthenticated(true);
            } catch {
                sessionStorage.removeItem("access_token");
                sessionStorage.removeItem("refresh_token");
                sessionStorage.removeItem("user");
            }
        }

        setLoading(false);
    }, []);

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
                setUser((current) => {
                    if (!current || current.id !== profile.id) return current;
                    const nextUser = { ...current, ...profile };
                    sessionStorage.setItem("user", JSON.stringify(nextUser));
                    return nextUser;
                });
            })
            .catch(() => {
                // Keep the restored session usable if profile loading is unavailable.
            });

        return () => { active = false; };
    }, [isAuthenticated, user?.id, user?.role]);

    // Update authentication after successful login
    const login = (userData, tokens) => {
        sessionStorage.setItem("access_token", tokens.access);
        sessionStorage.setItem("refresh_token", tokens.refresh);
        sessionStorage.setItem("user", JSON.stringify(userData));

        setUser(userData);
        setIsAuthenticated(true);
    };

    const updateUser = (userData) => {
        const nextUser = { ...user, ...userData };
        sessionStorage.setItem("user", JSON.stringify(nextUser));
        setUser(nextUser);
    };

    // Clear authentication after logout
    const logout = () => {
        sessionStorage.removeItem("access_token");
        sessionStorage.removeItem("refresh_token");
        sessionStorage.removeItem("user");

        setUser(null);
        setIsAuthenticated(false);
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

// Custom hook to access authentication
export const useAuth = () => {
    const context = useContext(AuthContext);

    if (!context) {
        throw new Error(
            "useAuth must be used inside AuthProvider"
        );
    }

    return context;
};
