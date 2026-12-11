import { ToastContainer } from "react-toastify";
import { TOAST_CONTAINER_OPTIONS } from "../../utils/notifications.js";

import "./NotificationToaster.css";

export default function NotificationToaster() {
    return (
        <ToastContainer
            {...TOAST_CONTAINER_OPTIONS}
        />
    );
}
