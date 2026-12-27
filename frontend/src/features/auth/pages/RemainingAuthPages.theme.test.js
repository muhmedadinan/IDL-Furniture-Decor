import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";

let pages;
let styles;
let sharedInputs;

const loadFixtures = async () => {
    pages = await Promise.all([
        readFile(new URL("./VerifyOTP.jsx", import.meta.url), "utf8"),
        readFile(new URL("./ForgotPassword.jsx", import.meta.url), "utf8"),
        readFile(new URL("./VerifyResetOTP.jsx", import.meta.url), "utf8"),
        readFile(new URL("./ResetPassword.jsx", import.meta.url), "utf8"),
    ]);
    styles = await readFile(new URL("../../../components/layout/AuthLayout.css", import.meta.url), "utf8");
    sharedInputs = await Promise.all([
        readFile(new URL("../../../components/common/InputField.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../components/common/PasswordField.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../components/common/Button.jsx", import.meta.url), "utf8"),
    ]);
};

await loadFixtures();

test("all four remaining auth pages use the existing scoped monochrome AuthLayout", () => {
    for (const source of pages) {
        assert.match(source, /<AuthLayout\s+theme="monochrome"/);
    }
    assert.match(styles, /\.auth-layout--monochrome\s*\{[^}]*background:\s*#ffffff;/);
    assert.match(styles, /\.auth-layout--monochrome \.custom-button\.button-primary[\s\S]*?background:\s*#000000;\s*color:\s*#ffffff;/);
    assert.match(styles, /\.auth-layout--monochrome \.password-reset-resend button:focus-visible[\s\S]*?outline:\s*2px solid #000000;/);
});

test("OTP entry and password reset controls retain their existing behavior", () => {
    assert.match(pages[0], /replace\(\/\\D\/g, ""\)\.slice\(0, 6\)/);
    assert.match(pages[2], /RESEND_COOLDOWN_SECONDS = 60/);
    assert.match(pages[2], /window\.setInterval/);
    assert.match(pages[2], /onClick=\{handleResend\}/);
    assert.match(pages[3], /resetPassword\(/);
    assert.match(pages[3], /errors\.confirm_password/);
    assert.match(sharedInputs[0], /aria-invalid=\{Boolean\(error\)\}/);
    assert.match(sharedInputs[1], /setShowPassword\(\(prev\) => !prev\)/);
    assert.match(sharedInputs[1], /aria-pressed=\{showPassword\}/);
    assert.match(sharedInputs[2], /disabled=\{disabled \|\| loading\}/);
});

test("password reset links, countdown, hint, and disabled resend use neutral scoped styling", () => {
    assert.match(styles, /\.auth-layout--monochrome \.password-reset-back a,[\s\S]*?color:\s*#111111;/);
    assert.match(styles, /\.auth-layout--monochrome \.password-reset-resend,[\s\S]*?color:\s*#555555;/);
    assert.match(styles, /\.auth-layout--monochrome \.password-reset-resend button:disabled\s*\{\s*color:\s*#777777;/);
    assert.match(styles, /\.auth-layout--monochrome \.form-error,[\s\S]*?background:\s*#f4f4f4;\s*color:\s*#222222;/);
});
