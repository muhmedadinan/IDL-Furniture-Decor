import { ToastContainer } from "react-toastify";

import "./NotificationToaster.css";

export default function NotificationToaster() {
    return (
        <ToastContainer
            position="top-right"
            autoClose={5000}
            closeOnClick
            newestOnTop
            pauseOnFocusLoss
            pauseOnHover
            limit={4}
            theme="light"
        />
    );
}
