import api from "./api.js";

const ELIGIBLE_INVOICE_STATUSES = new Set([
    "confirmed",
    "processing",
    "shipped",
    "out_for_delivery",
    "delivered",
    "cancelled",
]);

export const isOrderInvoiceEligible = (order) => (
    Boolean(order?.id) && ELIGIBLE_INVOICE_STATUSES.has(order?.status)
);

const parseBlobErrorMessage = async (error, fallback) => {
    const data = error?.response?.data;
    if (data instanceof Blob) {
        try {
            const parsed = JSON.parse(await data.text());
            if (parsed?.message) return parsed.message;
        } catch {
            // Fall through to generic message.
        }
    }
    return data?.message || data?.detail || error?.message || fallback;
};

export const getCustomerOrderInvoice = async (orderId) => {
    const response = (await api.get(`orders/${encodeURIComponent(orderId)}/invoice/`)).data;
    if (!response?.success || !response.invoice) {
        throw new Error(response?.message || "Invoice could not be loaded.");
    }
    return response.invoice;
};

const fetchInvoicePdfBlob = async (orderId) => {
    try {
        const response = await api.get(`orders/${encodeURIComponent(orderId)}/invoice/pdf/`, {
            responseType: "blob",
        });
        const invoiceNumber = response.headers?.["x-invoice-number"] || `order-${orderId}`;
        const safeName = String(invoiceNumber).replace(/[^a-zA-Z0-9_-]/g, "") || `order-${orderId}`;
        return {
            blob: response.data,
            filename: `invoice-${safeName}.pdf`,
        };
    } catch (error) {
        const message = await parseBlobErrorMessage(error, "Invoice PDF could not be generated.");
        throw new Error(message, { cause: error });
    }
};

export const downloadCustomerOrderInvoicePdf = async (orderId) => {
    const { blob, filename } = await fetchInvoicePdfBlob(orderId);
    const url = URL.createObjectURL(blob);
    try {
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        link.style.display = "none";
        document.body.appendChild(link);
        link.click();
        link.remove();
    } finally {
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    return filename;
};

export const printCustomerOrderInvoicePdf = async (orderId) => {
    const { blob } = await fetchInvoicePdfBlob(orderId);
    const url = URL.createObjectURL(blob);
    const iframe = document.createElement("iframe");
    iframe.style.position = "fixed";
    iframe.style.right = "0";
    iframe.style.bottom = "0";
    iframe.style.width = "0";
    iframe.style.height = "0";
    iframe.style.border = "0";
    iframe.setAttribute("aria-hidden", "true");
    iframe.src = url;

    const cleanup = () => {
        window.setTimeout(() => {
            iframe.remove();
            URL.revokeObjectURL(url);
        }, 60_000);
    };

    iframe.onload = () => {
        try {
            iframe.contentWindow?.focus();
            iframe.contentWindow?.print();
        } catch {
            window.open(url, "_blank", "noopener,noreferrer");
        } finally {
            cleanup();
        }
    };
    document.body.appendChild(iframe);
};
