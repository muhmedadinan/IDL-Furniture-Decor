import { Link } from "react-router-dom";
import { ArrowRight, Hammer, Leaf, ShieldCheck, Truck } from "lucide-react";

import MainLayout from "../../../layouts/storefront/MainLayout";
import livingRoomImage from "../../../assets/home-living.jpg";
import diningRoomImage from "../../../assets/home-dining.jpg";
import bedroomImage from "../../../assets/home-bedroom.jpg";
import studyRoomImage from "../../../assets/home-study.jpg";
import "./StorefrontPages.css";

const STATS = [
    { value: "2018", label: "Founded in Kochi" },
    { value: "12,400+", label: "Homes furnished across India" },
    { value: "48", label: "Craftspeople & installers" },
    { value: "3 Years", label: "Structural frame warranty" },
];

const VALUES = [
    {
        icon: Leaf,
        title: "Responsibly Sourced Timber",
        text: "Every frame starts with kiln-dried teak, oak, and ash selected for tight grain, durability, and low warp in humid climates.",
    },
    {
        icon: Hammer,
        title: "Joinery Over Shortcuts",
        text: "We rely on mortise-and-tenon joints, hand-sanded edges, and satin oil finishes that age gracefully with daily family use.",
    },
    {
        icon: ShieldCheck,
        title: "Transparent Pricing",
        text: "All catalog prices are GST-inclusive with clear product discounts, seasonal offers, and itemized invoices on every order.",
    },
    {
        icon: Truck,
        title: "Careful Delivery & Setup",
        text: "Our trained crew delivers, assembles, levels, and removes packaging so your new furniture is ready the moment it arrives.",
    },
];

const STUDIO_GALLERY = [
    {
        image: diningRoomImage,
        alt: "Solid teak dining table with charcoal chairs in a bright room",
        caption: "Dining Collections · Engineered for everyday gatherings",
    },
    {
        image: bedroomImage,
        alt: "Low solid teak platform bed with warm linen bedding",
        caption: "Bedroom Pieces · Calm proportions and quiet storage",
    },
    {
        image: studyRoomImage,
        alt: "Oak study desk beside a slatted wood bookshelf",
        caption: "Workspace Furniture · Clean lines for focused routines",
    },
];

export default function AboutPage() {
    return (
        <MainLayout>
            <div className="idl-static-page">
                <section className="idl-about-hero" aria-labelledby="about-hero-title">
                    <img
                        src={livingRoomImage}
                        alt="IDL Furniture & Decor modern solid teak living room showcase"
                        className="idl-about-hero-img"
                    />
                    <div className="idl-about-hero-scrim" aria-hidden="true" />
                    <div className="idl-about-hero-inner">
                        <p className="idl-static-eyebrow is-light">ABOUT IDL FURNITURE &amp; DECOR</p>
                        <h1 id="about-hero-title">Furniture made to stay with you.</h1>
                        <p className="idl-about-hero-copy">
                            We design architectural solid wood furniture, tailored seating, and warm
                            lighting built for calm, modern Indian living.
                        </p>
                    </div>
                </section>

                <section className="idl-static-section">
                    <div className="idl-about-story-grid">
                        <div>
                            <p className="idl-static-eyebrow">OUR STORY</p>
                            <h2>From a small Kochi workshop to homes across India.</h2>
                        </div>
                        <div className="idl-about-story-copy">
                            <p>
                                Started in 2018 by a small team of cabinetmakers and interior
                                designers, IDL Furniture &amp; Decor began with a simple goal: build
                                honest, well-proportioned wood furniture without inflated showroom
                                markups.
                            </p>
                            <p>
                                Today, we craft collections in small batches using kiln-dried solid
                                timber, breathable natural fabrics, and matte hardware—shipping
                                directly from our workshop in Ernakulam to living rooms, dining
                                spaces, bedrooms, and home studios nationwide.
                            </p>
                        </div>
                    </div>
                </section>

                <section className="idl-about-stats-band" aria-label="Brand highlights">
                    <div className="idl-about-stats-grid">
                        {STATS.map((stat) => (
                            <div key={stat.label} className="idl-about-stat">
                                <strong>{stat.value}</strong>
                                <span>{stat.label}</span>
                            </div>
                        ))}
                    </div>
                </section>

                <section className="idl-static-section">
                    <div className="idl-static-section-head">
                        <p className="idl-static-eyebrow">HOW WE BUILD</p>
                        <h2>Designed around real homes and everyday comfort.</h2>
                    </div>
                    <div className="idl-about-values-grid">
                        {VALUES.map(({ icon: Icon, title, text }) => (
                            <article key={title} className="idl-about-value-card">
                                <span className="idl-static-icon-badge" aria-hidden="true">
                                    <Icon size={20} />
                                </span>
                                <h3>{title}</h3>
                                <p>{text}</p>
                            </article>
                        ))}
                    </div>
                </section>

                <section className="idl-static-section">
                    <div className="idl-static-section-head">
                        <p className="idl-static-eyebrow">SPACES WE FURNISH</p>
                        <h2>Quiet warmth in every room.</h2>
                    </div>
                    <div className="idl-about-gallery-grid">
                        {STUDIO_GALLERY.map((item) => (
                            <figure key={item.caption} className="idl-about-gallery-card">
                                <img src={item.image} alt={item.alt} />
                                <figcaption>{item.caption}</figcaption>
                            </figure>
                        ))}
                    </div>
                </section>

                <section className="idl-about-cta">
                    <div>
                        <p className="idl-static-eyebrow">EXPLORE IDL</p>
                        <h2>Ready to furnish your space?</h2>
                        <p>
                            Browse our full catalog or reach out to our team for sizing, finishes,
                            and order support.
                        </p>
                    </div>
                    <div className="idl-about-cta-actions">
                        <Link to="/shop" className="idl-static-btn-primary">
                            <span>Shop Collection</span>
                            <ArrowRight size={16} aria-hidden="true" />
                        </Link>
                        <Link to="/contact" className="idl-static-btn-secondary">
                            Contact Us
                        </Link>
                    </div>
                </section>
            </div>
        </MainLayout>
    );
}
