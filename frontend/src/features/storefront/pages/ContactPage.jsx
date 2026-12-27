import { useState } from "react";
import { CheckCircle2, Clock, Mail, MapPin, Phone } from "lucide-react";

import MainLayout from "../../../layouts/storefront/MainLayout";
import "./StorefrontPages.css";

const CONTACT_DETAILS = [
    {
        icon: MapPin,
        title: "Flagship Showroom",
        lines: [
            "2nd Floor, MG Road Design Pavilion",
            "Ernakulam, Kochi, Kerala 682016",
        ],
    },
    {
        icon: Phone,
        title: "Phone Support",
        lines: [
            "+91 484 555 0194",
            "+91 98460 00194 (WhatsApp demo)",
        ],
    },
    {
        icon: Mail,
        title: "Email",
        lines: [
            "hello@idlfurniture.example",
            "support@idlfurniture.example",
        ],
    },
    {
        icon: Clock,
        title: "Showroom Hours",
        lines: [
            "Mon – Sat: 10:00 AM – 7:30 PM IST",
            "Sun: 11:00 AM – 6:00 PM IST",
        ],
    },
];

const INITIAL_FORM = {
    name: "",
    email: "",
    phone: "",
    topic: "product",
    message: "",
};

export default function ContactPage() {
    const [form, setForm] = useState(INITIAL_FORM);
    const [error, setError] = useState("");
    const [submitted, setSubmitted] = useState(false);

    const handleChange = (event) => {
        const { name, value } = event.target;
        setForm((current) => ({ ...current, [name]: value }));
        if (error) setError("");
        if (submitted) setSubmitted(false);
    };

    const handleSubmit = (event) => {
        event.preventDefault();
        const trimmedName = form.name.trim();
        const trimmedEmail = form.email.trim();
        const trimmedMessage = form.message.trim();

        if (!trimmedName || !trimmedEmail || !trimmedMessage) {
            setError("Please fill in your name, email address, and message.");
            return;
        }
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
            setError("Please enter a valid email address.");
            return;
        }

        setError("");
        setSubmitted(true);
        setForm(INITIAL_FORM);
    };

    return (
        <MainLayout>
            <div className="idl-static-page">
                <section className="idl-contact-header" aria-labelledby="contact-page-title">
                    <p className="idl-static-eyebrow">CONTACT US</p>
                    <h1 id="contact-page-title">We&apos;d love to hear from you.</h1>
                    <p>
                        Have a question about dimensions, wood finishes, delivery timelines, or an
                        existing order? Send us a note or visit our showroom.
                    </p>
                </section>

                <section className="idl-static-section idl-contact-layout">
                    <div className="idl-contact-info-column">
                        <div className="idl-contact-cards">
                            {CONTACT_DETAILS.map(({ icon: Icon, title, lines }) => (
                                <article key={title} className="idl-contact-card">
                                    <span className="idl-static-icon-badge" aria-hidden="true">
                                        <Icon size={18} />
                                    </span>
                                    <div>
                                        <h3>{title}</h3>
                                        {lines.map((line) => (
                                            <p key={line}>{line}</p>
                                        ))}
                                    </div>
                                </article>
                            ))}
                        </div>

                        <div className="idl-contact-locations">
                            <h2>Experience Centers</h2>
                            <div className="idl-contact-location-list">
                                <div>
                                    <strong>Kochi (Flagship &amp; Workshop)</strong>
                                    <p>MG Road Design Pavilion, Ernakulam, Kochi 682016</p>
                                </div>
                                <div>
                                    <strong>Bengaluru (Experience Corner)</strong>
                                    <p>100 Feet Road, Indiranagar, Bengaluru 560038</p>
                                </div>
                            </div>
                        </div>
                    </div>

                    <div className="idl-contact-form-card">
                        <h2>Send a Message</h2>
                        <p className="idl-contact-form-subtitle">
                            Typical response time is within 1 business day.
                        </p>

                        {submitted && (
                            <div className="idl-contact-success" role="status">
                                <CheckCircle2 size={18} aria-hidden="true" />
                                <div>
                                    <strong>Message received (demo preview)</strong>
                                    <p>
                                        Thank you for reaching out. This contact form uses sample
                                        data for preview purposes and does not send emails yet.
                                    </p>
                                </div>
                            </div>
                        )}

                        {error && (
                            <p className="idl-contact-error" role="alert">
                                {error}
                            </p>
                        )}

                        <form className="idl-contact-form" onSubmit={handleSubmit} noValidate>
                            <div className="idl-contact-row">
                                <label>
                                    <span>Full Name *</span>
                                    <input
                                        type="text"
                                        name="name"
                                        value={form.name}
                                        onChange={handleChange}
                                        placeholder="Aarav Mehta"
                                        autoComplete="name"
                                    />
                                </label>
                                <label>
                                    <span>Email Address *</span>
                                    <input
                                        type="email"
                                        name="email"
                                        value={form.email}
                                        onChange={handleChange}
                                        placeholder="aarav@example.com"
                                        autoComplete="email"
                                    />
                                </label>
                            </div>

                            <div className="idl-contact-row">
                                <label>
                                    <span>Phone (optional)</span>
                                    <input
                                        type="tel"
                                        name="phone"
                                        value={form.phone}
                                        onChange={handleChange}
                                        placeholder="+91 98460 00000"
                                        autoComplete="tel"
                                    />
                                </label>
                                <label>
                                    <span>Inquiry Topic</span>
                                    <select
                                        name="topic"
                                        value={form.topic}
                                        onChange={handleChange}
                                    >
                                        <option value="product">Product &amp; sizing</option>
                                        <option value="order">Order &amp; delivery</option>
                                        <option value="returns">Returns &amp; warranty</option>
                                        <option value="showroom">Showroom visit</option>
                                        <option value="other">Other</option>
                                    </select>
                                </label>
                            </div>

                            <label>
                                <span>Message *</span>
                                <textarea
                                    name="message"
                                    rows={5}
                                    value={form.message}
                                    onChange={handleChange}
                                    placeholder="Tell us what you're looking for or share your order number..."
                                />
                            </label>

                            <button type="submit" className="idl-static-btn-primary">
                                Send Message
                            </button>
                        </form>
                    </div>
                </section>
            </div>
        </MainLayout>
    );
}
