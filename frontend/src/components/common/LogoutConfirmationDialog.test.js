import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { createServer } from "vite";

let vite;
let LogoutConfirmationDialog;
let dialogSource;
let headerSource;
let adminLayoutSource;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    ({ default: LogoutConfirmationDialog } = await vite.ssrLoadModule("/src/components/common/LogoutConfirmationDialog.jsx"));
    [dialogSource, headerSource, adminLayoutSource] = await Promise.all([
        readFile(new URL("./LogoutConfirmationDialog.jsx", import.meta.url), "utf8"),
        readFile(new URL("../layout/Header.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../layouts/admin/AdminLayout.jsx", import.meta.url), "utf8"),
    ]);
});

after(async () => {
    await vite?.close();
});

function renderLogoutDialog(accountType) {
    return renderToString(React.createElement(LogoutConfirmationDialog, {
        open: true,
        accountType,
        onCancel() {},
        onConfirm() {},
    }));
}

test("customer logout confirmation shows the required accessible message and actions", () => {
    const markup = renderLogoutDialog("customer");
    assert.match(markup, /role="alertdialog"/);
    assert.match(markup, /aria-modal="true"/);
    assert.match(markup, /Logout\?/);
    assert.match(markup, /Are you sure you want to log out of your account\?/);
    assert.match(markup, />Cancel</);
    assert.match(markup, />Logout</);
});

test("admin logout confirmation uses the admin-specific message and the same actions", () => {
    const markup = renderLogoutDialog("admin");
    assert.match(markup, /Are you sure you want to log out of the admin account\?/);
    assert.match(markup, />Cancel</);
    assert.match(markup, />Logout</);
});

test("confirmation supports cancel, Escape, backdrop dismissal, focus handling, and pending protection", () => {
    assert.match(dialogSource, /onClick=\{onCancel\}/);
    assert.match(dialogSource, /event\.key === "Escape" && !callbacksRef\.current\.pending/);
    assert.match(dialogSource, /event\.target === event\.currentTarget && !pending/);
    assert.match(dialogSource, /event\.key !== "Tab"/);
    assert.match(dialogSource, /previousFocusRef\.current/);
    assert.match(dialogSource, /disabled=\{pending\}/);
});

test("customer and admin confirmation handlers keep logout and navigation role-specific", () => {
    assert.match(headerSource, /onLogout=\{requestHeaderLogout\}/);
    assert.match(headerSource, /onConfirm=\{confirmHeaderLogout\}/);
    assert.match(headerSource, /logout\(\);[\s\S]*?navigate\("\/login", \{ replace: true \}\)/);
    assert.match(adminLayoutSource, /onClick=\{requestLogout\}/);
    assert.match(adminLayoutSource, /onConfirm=\{confirmLogout\}/);
    assert.match(adminLayoutSource, /logout\(\);[\s\S]*?navigate\("\/admin\/login", \{ replace: true \}\)/);
    assert.match(adminLayoutSource, /logoutInProgressRef\.current/);
    assert.match(headerSource, /logoutInProgressRef\.current/);
});
