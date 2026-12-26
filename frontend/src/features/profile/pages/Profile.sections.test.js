import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let ProfileSectionNavigation;
let profileSource;
let securitySource;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ ProfileSectionNavigation } = await vite.ssrLoadModule("/src/features/profile/pages/Profile.jsx"));
    [profileSource, securitySource] = await Promise.all([
        readFile(new URL("./Profile.jsx", import.meta.url), "utf8"),
        readFile(new URL("./AccountSecuritySettings.jsx", import.meta.url), "utf8"),
    ]);
});

after(async () => {
    await vite?.close();
});

test("Profile section navigation exposes My Profile and Account Security with the current section state", () => {
    const markup = renderToString(h(ProfileSectionNavigation, {
        activeSection: "security",
        onChange() {},
    }));

    assert.match(markup, /aria-label="Profile sections"/);
    assert.match(markup, /aria-pressed="false"[^>]*>My Profile/);
    assert.match(markup, /aria-pressed="true"[^>]*>Account Security/);
    assert.match(profileSource, /onClick=\{\(\) => onChange\("security"\)\}/);
    assert.match(profileSource, /onClick=\{\(\) => setActiveSection\("profile"\)\}/);
});

test("Account Security reuses the existing settings component and retains it while hidden", () => {
    assert.match(profileSource, /<section className="account-security-view"[^>]*hidden=\{activeSection !== "security"\}>[\s\S]*?<AccountSecuritySettings/);
    assert.match(securitySource, /requestEmailChange/);
    assert.match(securitySource, /verifyEmailChange/);
    assert.match(securitySource, /changePassword/);
    assert.match(securitySource, /New password and confirmation do not match\./);
});

test("section navigation has responsive monochrome focus and selected states", async () => {
    const styles = await readFile(new URL("./account.css", import.meta.url), "utf8");
    assert.match(styles, /\.account-section-switcher button\[aria-pressed="true"\][\s\S]*?border-bottom-color:\s*#111;\s*color:\s*#111;/);
    assert.match(styles, /\.account-section-switcher button:focus-visible[\s\S]*?outline:\s*2px solid #111;/);
    assert.match(styles, /@media \(max-width:\s*480px\)[\s\S]*?\.account-section-switcher button/);
});
