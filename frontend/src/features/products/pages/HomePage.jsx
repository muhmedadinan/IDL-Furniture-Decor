import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
    ArrowRight,
    ArrowUpRight,
    ImageOff,
    MapPin,
    ShieldCheck,
    ShoppingCart,
    Star,
    Trees,
    Truck,
    Wrench,
} from "lucide-react";

import MainLayout from "../../../layouts/storefront/MainLayout";
import { useAuth } from "../../../context/AuthContext";
import { useCart } from "../../../context/CartContext.js";
import { getCustomerCategories } from "../../../services/customerCategoryService";
import { getCustomerProducts } from "../../../services/customerProductService";
import { addAvailableProductToCart } from "../../../utils/cartWishlistSync.js";
import { getCustomerCategoryShopUrl } from "../../../utils/customerCategoryNavigation.js";
import { getProductDetailsNavigationState } from "../../../utils/productNavigation.js";

import heroImage from "../../../assets/home-hero.jpg";
import livingRoomImage from "../../../assets/home-living.jpg";
import diningRoomImage from "../../../assets/home-dining.jpg";
import bedroomImage from "../../../assets/home-bedroom.jpg";
import studyRoomImage from "../../../assets/home-study.jpg";
import "./HomePage.css";

const currencyFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
});

const formatPrice = (value) => {
    const amount = Number(value);
    return Number.isFinite(amount) ? currencyFormatter.format(amount) : "—";
};

const getImageUrl = (value) => {
    if (!value) return "";
    try {
        if (/^https?:\/\//i.test(value)) return new URL(value).href;
        const apiBaseUrl = import.meta.env.VITE_API_BASE_URL;
        return apiBaseUrl ? new URL(value, `${new URL(apiBaseUrl).origin}/`).href : value;
    } catch {
        return value;
    }
};

const BENEFITS = [
    {
        icon: Trees,
        title: "Quality Material",
        text: "Kiln-dried solid teak, oak, and high-rub bouclé upholstery built for daily longevity.",
    },
    {
        icon: ShieldCheck,
        title: "3-Year Warranty",
        text: "Comprehensive structural frame coverage and 1-year hardware & lighting warranty.",
    },
    {
        icon: Truck,
        title: "Insured Delivery",
        text: "Carefully packed and insured doorstep delivery across serviceable Indian pincodes.",
    },
    {
        icon: Wrench,
        title: "Free Installation",
        text: "In-room assembly, leveling, and packaging removal completed by our trained team.",
    },
];

const SHOWROOM_STORIES = [
    {
        image: livingRoomImage,
        alt: "Solid teak sofa in a sunlit modern living room",
        quote: "The teak sofa arrived right on schedule and the team assembled it cleanly in minutes. The grain looks even better in natural light.",
        author: "Living Room · Bengaluru",
    },
    {
        image: diningRoomImage,
        alt: "Six-seater teak dining table with dark charcoal chairs",
        quote: "Our 6-seater dining set sits rock-solid with a calm satin finish and smooth GST billing. Easily our favorite space at home.",
        author: "Dining Room · Mumbai",
    },
    {
        image: bedroomImage,
        alt: "Low solid teak platform bed with beige linen bedding",
        quote: "The low platform bed and matching bedside tables transformed our bedroom with quiet warmth and effortless installation.",
        author: "Bedroom · Hyderabad",
    },
    {
        image: studyRoomImage,
        alt: "Modern oak study desk beside a slatted wood bookshelf",
        quote: "Clean joinery, sturdy oak desk, and zero packaging mess left behind. Ideal for a calm home workspace.",
        author: "Home Study · Chennai",
    },
];

const PRODUCT_TABS = [
    { id: "all", label: "All" },
    { id: "offers", label: "On Offer" },
    { id: "new", label: "New Arrivals" },
];

export default function HomePage() {
    const location = useLocation();
    const navigate = useNavigate();
    const { isAuthenticated, user, loading: authLoading } = useAuth();
    const { addItem, mutating } = useCart();

    const [categories, setCategories] = useState([]);
    const [products, setProducts] = useState([]);
    const [extraCategoryImages, setExtraCategoryImages] = useState({});
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [activeTab, setActiveTab] = useState("all");
    const [addingProductId, setAddingProductId] = useState(null);
    const [failedImages, setFailedImages] = useState(() => new Set());
    const [reloadKey, setReloadKey] = useState(0);
    const addLockRef = useRef(false);
    const requestedCategoryIdsRef = useRef(new Set());

    useEffect(() => {
        const controller = new AbortController();
        const { signal } = controller;
        const load = async () => {
            try {
                const [categoryRes, productRes] = await Promise.all([
                    getCustomerCategories({ signal }),
                    getCustomerProducts({ page: 1, pageSize: 20, signal }),
                ]);
                if (signal.aborted) return;
                const loadedCategories = Array.isArray(categoryRes?.categories)
                    ? categoryRes.categories.filter(
                        (cat) => cat?.id && cat?.name && cat.is_active !== false && cat.is_deleted !== true,
                    )
                    : [];
                const loadedProducts = Array.isArray(productRes?.products)
                    ? productRes.products
                    : [];
                setCategories(loadedCategories);
                setProducts(loadedProducts);
                setError("");
            } catch (requestError) {
                if (!signal.aborted) {
                    setError(
                        requestError?.response?.data?.message
                        || requestError?.message
                        || "Storefront items could not be loaded.",
                    );
                }
            } finally {
                if (!signal.aborted) setLoading(false);
            }
        };
        load();
        return () => controller.abort();
    }, [reloadKey]);

    const categoryImageMap = useMemo(() => {
        const map = new Map();
        for (const product of products) {
            const categoryId = product?.category?.id;
            if (!categoryId || map.has(categoryId)) continue;
            const images = Array.isArray(product.images) ? product.images : [];
            const primary = images.find((item) => item.is_primary) || images[0];
            const url = getImageUrl(primary?.image);
            if (url) map.set(categoryId, url);
        }
        for (const [categoryId, url] of Object.entries(extraCategoryImages)) {
            const numericId = Number(categoryId);
            if (url && !map.has(numericId) && !map.has(categoryId)) {
                map.set(numericId, url);
            }
        }
        return map;
    }, [extraCategoryImages, products]);

    const displayedCategories = categories.slice(0, 5);

    useEffect(() => {
        if (loading || displayedCategories.length === 0) return undefined;
        const requestedCategoryIds = requestedCategoryIdsRef.current;
        const missing = displayedCategories.filter((cat) => {
            if (requestedCategoryIds.has(cat.id) || extraCategoryImages[cat.id]) return false;
            return !products.some((product) => {
                if (product?.category?.id !== cat.id) return false;
                const images = Array.isArray(product.images) ? product.images : [];
                return Boolean(images.find((item) => item.is_primary)?.image || images[0]?.image);
            });
        });
        if (missing.length === 0) return undefined;

        for (const cat of missing) requestedCategoryIds.add(cat.id);
        const controller = new AbortController();
        Promise.allSettled(
            missing.map(async (cat) => {
                const res = await getCustomerProducts({
                    page: 1,
                    pageSize: 1,
                    category: cat.id,
                    signal: controller.signal,
                });
                const first = Array.isArray(res?.products) ? res.products[0] : null;
                const images = Array.isArray(first?.images) ? first.images : [];
                const primary = images.find((item) => item.is_primary) || images[0];
                const url = getImageUrl(primary?.image);
                return url ? [cat.id, url] : null;
            }),
        ).then((results) => {
            if (controller.signal.aborted) return;
            const updates = {};
            for (const result of results) {
                if (result.status === "fulfilled" && result.value) {
                    const [catId, url] = result.value;
                    updates[catId] = url;
                }
            }
            if (Object.keys(updates).length > 0) {
                setExtraCategoryImages((current) => ({ ...current, ...updates }));
            }
        });
        return () => {
            controller.abort();
            if (controller.signal.aborted) {
                for (const cat of missing) {
                    if (!extraCategoryImages[cat.id]) requestedCategoryIds.delete(cat.id);
                }
            }
        };
    }, [displayedCategories, extraCategoryImages, loading, products]);

    const displayedProducts = useMemo(() => {
        if (activeTab === "offers") {
            return products
                .filter((item) => Number(item.total_savings ?? item.savings_per_unit ?? 0) > 0)
                .slice(0, 4);
        }
        if (activeTab === "new") {
            return [...products]
                .sort((first, second) => Number(second.id) - Number(first.id))
                .slice(0, 4);
        }
        return products.slice(0, 4);
    }, [activeTab, products]);

    const markImageFailed = (key) => {
        setFailedImages((current) => new Set(current).add(key));
    };

    const handleAddToCart = async (product) => {
        if (authLoading || !product) return;
        if (isAuthenticated && user?.role === "admin") {
            navigate("/admin/dashboard");
            return;
        }
        if (!isAuthenticated || user?.role !== "customer") {
            navigate("/login", { state: { from: location } });
            return;
        }
        if (addLockRef.current || mutating || product.availability !== "in_stock") return;

        addLockRef.current = true;
        setAddingProductId(product.id);
        try {
            await addAvailableProductToCart({
                productId: product.id,
                availability: product.availability,
                quantity: 1,
                addToCart: addItem,
            });
        } catch {
            // CartContext surfaces error feedback via the shared toast notification.
        } finally {
            addLockRef.current = false;
            setAddingProductId(null);
        }
    };

    return (
        <MainLayout overlayHeader>
            <div className="idl-home">
                {/* Hero */}
                <section className="idl-home-hero" aria-label="IDL Signature Collection">
                    <img
                        className="idl-home-hero-img"
                        src={heroImage}
                        alt="Dark brown leather modular sofa with round dark wood coffee table, arched floor lamp, and warm blinds"
                    />
                    <div className="idl-home-hero-scrim" aria-hidden="true" />
                    <div className="idl-home-hero-inner">
                        <p className="idl-home-eyebrow">IDL SIGNATURE COLLECTION</p>
                        <h1>Crafted for quiet living.</h1>
                        <p className="idl-home-hero-copy">
                            Architectural solid teak furniture, tailored bouclé seating, and warm
                            lighting designed for modern Indian homes.
                        </p>
                        <div className="idl-home-hero-actions">
                            <Link className="idl-home-btn-primary" to="/shop">
                                <span>Shop Now</span>
                                <ArrowRight size={16} aria-hidden="true" />
                            </Link>
                            <a className="idl-home-btn-ghost" href="#shop-by-category">
                                Browse Categories
                            </a>
                        </div>
                    </div>
                </section>

                <div className="idl-home-announcement" role="region" aria-label="Store announcements">
                    <span>
                        Crafted Solid Wood Furniture &amp; Decor · Free Insured Delivery on Orders · GST-Inclusive Pricing
                    </span>
                    <Link to="/shop">Shop Collection</Link>
                </div>

                {/* Shop by Category */}
                <section className="idl-home-section" id="shop-by-category" aria-labelledby="home-categories-title">
                    <div className="idl-home-section-head">
                        <div>
                            <h2 id="home-categories-title">Shop by Category</h2>
                            <p>Explore room-by-room essentials crafted in solid wood and natural textiles.</p>
                        </div>
                        <Link className="idl-home-section-link" to="/shop">
                            <span>View All Categories</span>
                            <ArrowRight size={15} aria-hidden="true" />
                        </Link>
                    </div>

                    {loading ? (
                        <div className="idl-home-state" role="status">Loading categories…</div>
                    ) : error ? (
                        <div className="idl-home-state" role="alert">
                            <p>{error}</p>
                            <button
                                type="button"
                                onClick={() => {
                                    setLoading(true);
                                    setError("");
                                    setReloadKey((value) => value + 1);
                                }}
                            >
                                Try again
                            </button>
                        </div>
                    ) : displayedCategories.length === 0 ? (
                        <div className="idl-home-state">No categories available right now.</div>
                    ) : (
                        <div className="idl-home-category-grid">
                            {displayedCategories.map((category) => {
                                const imageUrl = categoryImageMap.get(category.id) || "";
                                const imageKey = `cat-${category.id}`;
                                return (
                                    <Link
                                        key={category.id}
                                        className="idl-home-category-card"
                                        to={getCustomerCategoryShopUrl(category.id)}
                                    >
                                        <div className="idl-home-category-media">
                                            {imageUrl && !failedImages.has(imageKey) ? (
                                                <img
                                                    src={imageUrl}
                                                    alt={category.name}
                                                    loading="lazy"
                                                    onError={() => markImageFailed(imageKey)}
                                                />
                                            ) : (
                                                <ImageOff size={26} aria-hidden="true" />
                                            )}
                                        </div>
                                        <div className="idl-home-category-foot">
                                            <span>{category.name}</span>
                                            <ArrowUpRight size={15} aria-hidden="true" />
                                        </div>
                                    </Link>
                                );
                            })}
                        </div>
                    )}
                </section>

                {/* Featured Products */}
                <section className="idl-home-section" id="featured-products" aria-labelledby="home-featured-title">
                    <div className="idl-home-section-head">
                        <div>
                            <h2 id="home-featured-title">Featured Products</h2>
                            <p>Curated pieces ready for your home.</p>
                        </div>
                        <div className="idl-home-tabs" role="tablist" aria-label="Filter featured products">
                            {PRODUCT_TABS.map((tab) => (
                                <button
                                    key={tab.id}
                                    type="button"
                                    role="tab"
                                    aria-selected={activeTab === tab.id}
                                    className={activeTab === tab.id ? "is-active" : ""}
                                    onClick={() => setActiveTab(tab.id)}
                                >
                                    {tab.label}
                                </button>
                            ))}
                        </div>
                    </div>

                    {loading ? (
                        <div className="idl-home-state" role="status">Loading products…</div>
                    ) : error ? (
                        <div className="idl-home-state" role="alert">
                            <p>{error}</p>
                            <button
                                type="button"
                                onClick={() => {
                                    setLoading(true);
                                    setError("");
                                    setReloadKey((value) => value + 1);
                                }}
                            >
                                Try again
                            </button>
                        </div>
                    ) : displayedProducts.length === 0 ? (
                        <div className="idl-home-state">
                            {activeTab === "offers"
                                ? "No discounted products right now. Browse the full collection."
                                : "No products available right now."}
                        </div>
                    ) : (
                        <div className="idl-home-product-grid">
                            {displayedProducts.map((product) => {
                                const images = Array.isArray(product.images) ? product.images : [];
                                const primary = images.find((item) => item.is_primary) || images[0];
                                const imageUrl = getImageUrl(primary?.image);
                                const imageKey = `prod-${product.id}`;
                                const discount = Number(product.display_discount_percentage ?? product.discount_percentage);
                                const totalSavings = Number(product.total_savings ?? product.savings_per_unit ?? 0);
                                const hasDiscount = Number.isFinite(totalSavings) && totalSavings > 0;
                                const sellingPrice = product.final_price ?? product.selling_price ?? product.price;
                                const isAdding = addingProductId === product.id;
                                const outOfStock = product.availability !== "in_stock";
                                return (
                                    <article className="idl-home-product-card" key={product.id}>
                                        <Link
                                            className="idl-home-product-link"
                                            to={`/product/${encodeURIComponent(product.slug)}`}
                                            state={getProductDetailsNavigationState(location)}
                                        >
                                            <div className="idl-home-product-media">
                                                {imageUrl && !failedImages.has(imageKey) ? (
                                                    <img
                                                        src={imageUrl}
                                                        alt={primary?.alt_text || product.name}
                                                        loading="lazy"
                                                        onError={() => markImageFailed(imageKey)}
                                                    />
                                                ) : (
                                                    <ImageOff size={26} aria-hidden="true" />
                                                )}
                                                {hasDiscount ? (
                                                    <span className="idl-home-product-badge">
                                                        {Number.isFinite(discount) && Math.round(discount) > 0
                                                            ? `${Math.round(discount)}% Off`
                                                            : `Save ${formatPrice(totalSavings)}`}
                                                    </span>
                                                ) : activeTab === "new" ? (
                                                    <span className="idl-home-product-badge">New Arrival</span>
                                                ) : null}
                                            </div>
                                            <div className="idl-home-product-body">
                                                {product.category?.name && (
                                                    <p className="idl-home-product-category">{product.category.name}</p>
                                                )}
                                                <h3>{product.name}</h3>
                                                <div className="idl-home-product-prices">
                                                    <strong>{formatPrice(sellingPrice)}</strong>
                                                    {hasDiscount && <s>{formatPrice(product.price)}</s>}
                                                </div>
                                            </div>
                                        </Link>
                                        <button
                                            type="button"
                                            className="idl-home-product-add"
                                            disabled={outOfStock || isAdding || mutating}
                                            onClick={() => handleAddToCart(product)}
                                        >
                                            <ShoppingCart size={14} aria-hidden="true" />
                                            <span>
                                                {isAdding
                                                    ? "Adding…"
                                                    : outOfStock
                                                        ? "Out of stock"
                                                        : "Add to Cart"}
                                            </span>
                                        </button>
                                    </article>
                                );
                            })}
                        </div>
                    )}

                    <div className="idl-home-promo">
                        <div>
                            <span className="idl-home-promo-tag">Store Collection</span>
                            <h3>Explore Solid Teak Seating, Dining &amp; Lighting</h3>
                            <p>Browse our full range of GST-inclusive furniture and check eligible coupon savings at checkout.</p>
                        </div>
                        <Link className="idl-home-btn-primary" to="/shop">
                            <span>Explore Collection</span>
                            <ArrowRight size={15} aria-hidden="true" />
                        </Link>
                    </div>
                </section>

                {/* Why Choose IDL */}
                <section className="idl-home-section" aria-labelledby="home-why-title">
                    <div className="idl-home-section-head">
                        <div>
                            <h2 id="home-why-title">Why Choose IDL</h2>
                            <p>Every piece is backed by transparent materials, warranty, and careful setup.</p>
                        </div>
                    </div>
                    <div className="idl-home-benefits-grid">
                        {BENEFITS.map(({ icon: Icon, title, text }) => (
                            <article className="idl-home-benefit-card" key={title}>
                                <span className="idl-home-benefit-icon" aria-hidden="true">
                                    <Icon size={18} />
                                </span>
                                <h3>{title}</h3>
                                <p>{text}</p>
                            </article>
                        ))}
                    </div>
                </section>

                {/* Delivered Homes & Reviews */}
                <section className="idl-home-section" aria-labelledby="home-homes-title">
                    <div className="idl-home-section-head">
                        <div>
                            <h2 id="home-homes-title">Delivered Homes &amp; Reviews</h2>
                            <p>Real spaces styled with calm natural timber and soft textiles.</p>
                        </div>
                    </div>
                    <div className="idl-home-reviews-grid">
                        {SHOWROOM_STORIES.map((story) => (
                            <article className="idl-home-review-card" key={story.author}>
                                <div className="idl-home-review-media">
                                    <img src={story.image} alt={story.alt} loading="lazy" />
                                </div>
                                <div className="idl-home-review-body">
                                    <div className="idl-home-stars" aria-label="5 out of 5 stars">
                                        {Array.from({ length: 5 }, (_, idx) => (
                                            <Star key={idx} size={12} fill="currentColor" aria-hidden="true" />
                                        ))}
                                    </div>
                                    <p>“{story.quote}”</p>
                                    <small>{story.author}</small>
                                </div>
                            </article>
                        ))}
                    </div>
                </section>

                {/* Visit Showroom */}
                <section className="idl-home-section" aria-labelledby="home-showroom-title">
                    <div className="idl-home-showroom">
                        <div>
                            <h2 id="home-showroom-title">Visit Our Showroom</h2>
                            <p>Experience finishes, upholstery swatches, and solid wood joinery in person before you order.</p>
                            <p>Open Daily: 10:30 AM – 8:30 PM · Support available via our Contact page.</p>
                            <div className="idl-home-showroom-actions">
                                <Link className="idl-home-btn-primary" to="/shop">
                                    <span>Browse All Furniture</span>
                                </Link>
                                <Link className="idl-home-btn-outline" to="/contact">
                                    <span>Contact Us</span>
                                </Link>
                            </div>
                        </div>
                        <div className="idl-home-map-card">
                            <div className="idl-home-map-top">
                                <div>
                                    <p className="idl-home-map-eyebrow">SHOWROOM</p>
                                    <strong>IDL Furniture &amp; Decor Studio</strong>
                                </div>
                                <span className="idl-home-map-pin" aria-hidden="true">
                                    <MapPin size={18} />
                                </span>
                            </div>
                            <div className="idl-home-map-meta">
                                <div><span>Hours</span><strong>10:30 AM – 8:30 PM</strong></div>
                                <div><span>Setup</span><strong>In-Room Assembly</strong></div>
                                <div><span>Delivery</span><strong>Insured Shipping</strong></div>
                            </div>
                        </div>
                    </div>
                </section>
            </div>
        </MainLayout>
    );
}
