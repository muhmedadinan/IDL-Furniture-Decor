import Header from "../../components/layout/Header";
import Footer from "../../components/layout/Footer";

export default function MainLayout({ children, overlayHeader = false }) {
    if (overlayHeader) {
        return (
            <div className="main-layout--overlay-header">
                <Header />
                {children}
                <Footer />
            </div>
        );
    }
    return (
        <>
            <Header />
            {children}
            <Footer />
        </>
    );
}
