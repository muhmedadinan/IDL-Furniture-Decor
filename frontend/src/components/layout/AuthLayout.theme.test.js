import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let AuthLayout;
let sources;
let layoutStyles;
let passwordFieldSource;
let toasterStyles;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: AuthLayout } = await vite.ssrLoadModule("/src/layouts/storefront/AuthLayout.jsx"));
    sources = await Promise.all([
        readFile(new URL("../../../features/auth/pages/Login.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../features/auth/pages/Register.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../features/auth/pages/AdminLogin.jsx", import.meta.url), "utf8"),
    ]);
    layoutStyles = await readFile(new URL("./AuthLayout.css", import.meta.url), "utf8");
    passwordFieldSource = await readFile(new URL("../common/PasswordField.jsx", import.meta.url), "utf8");
    toasterStyles = await readFile(new URL("../common/NotificationToaster.css", import.meta.url), "utf8");
});

after(async () => {
    await vite?.close();
});

test("AuthLayout applies the opt-in monochrome theme class", () => {
    const markup = renderToString(h(MemoryRouter, null,
        h(AuthLayout, { theme: "monochrome", title: "Sign in", subtitle: "Continue" }, "Form"),
    ));
    assert.match(markup, /class="auth-layout auth-layout--monochrome"/);
    assert.match(markup, /class="auth-logo"/);
});

test("only Customer Login, Registration, and Admin Login opt into the monochrome auth theme", () => {
    for (const source of sources) assert.match(source, /<AuthLayout\s+theme="monochrome"/);
    assert.match(sources[0], /loginUser\(formData\)/);
    assert.match(sources[0], /getSafeLoginDestination\(location\.state\?\.from\)/);
    assert.match(sources[1], /registerUser\(formData\)/);
    assert.match(sources[1], /navigate\("\/verify-otp"\)/);
    assert.match(sources[2], /loginAdmin\(formData\)/);
    assert.match(sources[2], /response\.user\?\.role !== "admin"/);
});

test("password visibility controls and existing form validation remain wired", () => {
    assert.match(passwordFieldSource, /setShowPassword\(\(prev\) => !prev\)/);
    assert.match(passwordFieldSource, /aria-pressed=\{showPassword\}/);
    assert.match(passwordFieldSource, /type=\{showPassword \? "text" : "password"\}/);
    assert.match(sources[0], /if \(!formData\.email\.trim\(\)\)/);
    assert.match(sources[0], /if \(!formData\.password\)/);
    assert.match(sources[1], /required\s*\n\s*autoComplete="new-password"/);
    assert.match(sources[1], /name="accept_terms"[\s\S]*?required/);
    assert.match(sources[2], /if \(!EMAIL_PATTERN\.test\(email\)\)/);
});

test("shared auth controls use black, white, and neutral states within the opt-in theme", () => {
    for (const rule of [
        /\.auth-layout--monochrome\s*\{[^}]*background:\s*#ffffff;/,
        /\.auth-layout--monochrome \.auth-card h1\s*\{[^}]*color:\s*#000000;/,
        /\.auth-layout--monochrome \.input-field:focus[\s\S]*?border-color:\s*#000000;/,
        /\.auth-layout--monochrome \.password-toggle:focus-visible[\s\S]*?outline:\s*2px solid #000000;/,
        /\.auth-layout--monochrome \.terms-label input\s*\{[^}]*accent-color:\s*#000000;/,
        /\.auth-layout--monochrome \.custom-button\.button-primary[\s\S]*?background:\s*#000000;\s*color:\s*#ffffff;/,
        /\.auth-layout--monochrome \.custom-button:disabled[\s\S]*?background:\s*#e8e8e8;\s*color:\s*#666666;/,
    ]) assert.match(layoutStyles, rule);
    assert.match(toasterStyles, /\.Toastify__toast\.auth-monochrome-toast[\s\S]*?border-left:\s*4px solid #555;/);
    assert.ok(sources.every((source) => source.includes('className: "auth-monochrome-toast"')));
});
