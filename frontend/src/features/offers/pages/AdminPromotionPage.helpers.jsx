const promotionCurrencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
});

export const formatDateTimeLocalInput = (value) => {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (part) => String(part).padStart(2, "0");
    return (
        `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
        + `T${pad(date.getHours())}:${pad(date.getMinutes())}`
    );
};

export const formatPromotionCurrency = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? promotionCurrencyFormatter.format(amount) : "₹0.00";
};

export const formatPromotionDateTime = (value, fallback = "-") => {
    if (!value) return fallback;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return fallback;
    return date.toLocaleString("en-IN", {
        year: "numeric",
        month: "short",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
};

export const formatOfferTargets = (row) => {
    const products = Array.isArray(row?.eligible_products)
        ? row.eligible_products
            .filter((item) => item !== null && item !== undefined)
            .map((item) => (typeof item === "object" ? item.name : String(item)))
            .filter(Boolean)
        : [];
    const categories = Array.isArray(row?.eligible_categories)
        ? row.eligible_categories
            .filter((item) => item !== null && item !== undefined)
            .map((item) => (typeof item === "object" ? item.name : String(item)))
            .filter(Boolean)
        : [];
    return { products, categories };
};

export const parseDateTimeLocalToISO = (value, label, { required = true } = {}) => {
    const text = String(value ?? "").trim();
    if (!text) {
        if (required) throw new Error(`${label} is required.`);
        return null;
    }
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(text);
    if (!match) throw new Error(`${label} must be a valid date and time.`);
    const [, y, m, d, hh, mm, ss = "0"] = match;
    const year = Number(y);
    const month = Number(m);
    const day = Number(d);
    const hour = Number(hh);
    const minute = Number(mm);
    const second = Number(ss);
    const parsed = new Date(year, month - 1, day, hour, minute, second, 0);
    if (
        Number.isNaN(parsed.getTime())
        || parsed.getFullYear() !== year
        || parsed.getMonth() !== month - 1
        || parsed.getDate() !== day
        || parsed.getHours() !== hour
        || parsed.getMinutes() !== minute
        || parsed.getSeconds() !== second
    ) {
        throw new Error(`${label} must be a valid date and time.`);
    }
    return parsed.toISOString();
};

export const parsePositiveIdList = (rawValue, label) => {
    const text = String(rawValue ?? "").trim();
    if (!text) return [];
    const ids = [];
    const seen = new Set();
    for (const rawToken of text.split(",")) {
        const token = rawToken.trim();
        if (!token) {
            throw new Error(`${label} contains an empty entry. Separate positive integer IDs with commas.`);
        }
        if (!/^\d+$/.test(token)) {
            throw new Error(`${label} must contain only positive integer IDs (invalid value: "${token}").`);
        }
        const id = Number(token);
        if (!Number.isSafeInteger(id) || id <= 0) {
            throw new Error(`${label} must contain only positive integer IDs (invalid value: "${token}").`);
        }
        if (!seen.has(id)) {
            seen.add(id);
            ids.push(id);
        }
    }
    return ids;
};

const resolveDateField = (inputValue, originalValue, label, { required = true } = {}) => {
    if (originalValue && formatDateTimeLocalInput(originalValue) === String(inputValue ?? "").trim()) {
        const originalDate = new Date(originalValue);
        if (!Number.isNaN(originalDate.getTime())) {
            return originalDate.toISOString();
        }
    }
    return parseDateTimeLocalToISO(inputValue, label, { required });
};

export const buildPromotionPayload = ({ coupon, form, editing = null }) => {
    if (coupon) {
        const code = String(form?.code ?? "").trim().toUpperCase();
        if (!code) throw new Error("Coupon code is required.");
        const validFrom = resolveDateField(form?.valid_from, editing?.valid_from, "Valid from", { required: false });
        const validUntil = resolveDateField(form?.valid_until, editing?.valid_until, "Valid until", { required: false });
        if (validFrom && validUntil && new Date(validUntil).getTime() <= new Date(validFrom).getTime()) {
            throw new Error("Valid until must be later than valid from.");
        }
        const discountType = form?.discount_type === "percentage" ? "percentage" : "fixed";
        return {
            code,
            discount_type: discountType,
            discount_value: discountType === "fixed" ? "300.00" : "10.00",
            is_active: Boolean(form?.is_active),
            valid_from: validFrom,
            valid_until: validUntil,
        };
    }

    const name = String(form?.name ?? "").trim();
    if (!name) throw new Error("Offer name is required.");
    const discountType = form?.discount_type === "fixed" ? "fixed" : "percentage";
    const discountValue = String(form?.discount_value ?? "").trim();
    if (!/^\d+(?:\.\d{1,2})?$/.test(discountValue) || Number(discountValue) <= 0) {
        throw new Error("Discount value must be a positive amount with up to two decimal places.");
    }
    if (discountType === "percentage" && Number(discountValue) > 99) {
        throw new Error("Percentage discount must be 99% or less.");
    }
    const startsAt = resolveDateField(form?.starts_at, editing?.starts_at, "Start date", { required: true });
    const endsAt = resolveDateField(form?.ends_at, editing?.ends_at, "End date", { required: true });
    if (new Date(endsAt).getTime() <= new Date(startsAt).getTime()) {
        throw new Error("End date must be later than start date.");
    }
    const eligibleProductIds = parsePositiveIdList(form?.eligible_product_ids, "Product IDs");
    const eligibleCategoryIds = parsePositiveIdList(form?.eligible_category_ids, "Category IDs");
    if (eligibleProductIds.length === 0 && eligibleCategoryIds.length === 0) {
        throw new Error("Enter at least one eligible product or category ID.");
    }
    return {
        name,
        description: String(form?.description ?? ""),
        discount_type: discountType,
        discount_value: discountValue,
        eligible_product_ids: eligibleProductIds,
        eligible_category_ids: eligibleCategoryIds,
        starts_at: startsAt,
        ends_at: endsAt,
        is_active: Boolean(form?.is_active),
    };
};

export function renderOfferTargetsCell(row) {
    const { products, categories } = formatOfferTargets(row);
    if (products.length === 0 && categories.length === 0) return "None";
    return <div>
        {products.length > 0 && <div><strong>Products:</strong> {products.join(", ")}</div>}
        {categories.length > 0 && <div><strong>Categories:</strong> {categories.join(", ")}</div>}
    </div>;
}
