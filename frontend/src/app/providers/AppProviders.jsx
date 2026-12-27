import { AuthProvider } from "../../context/AuthProvider.jsx";
import { CartProvider } from "../../context/CartContext.jsx";
import { WishlistProvider } from "../../context/WishlistContext.jsx";
import NotificationToaster from "../../components/common/NotificationToaster.jsx";

export default function AppProviders({ children }) {
    return (
        <>
            <NotificationToaster />
            <AuthProvider>
                <CartProvider>
                    <WishlistProvider>
                        {children}
                    </WishlistProvider>
                </CartProvider>
            </AuthProvider>
        </>
    );
}
