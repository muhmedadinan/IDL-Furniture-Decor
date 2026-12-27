import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

const [profileSource, addressesSource, editProfileSource, accountStyles] = await Promise.all([
    readFile(new URL("./Profile.jsx", import.meta.url), "utf8"),
    readFile(new URL("../../addresses/pages/Addresses.jsx", import.meta.url), "utf8"),
    readFile(new URL("./EditProfile.jsx", import.meta.url), "utf8"),
    readFile(new URL("./account.css", import.meta.url), "utf8"),
]);

test("Profile and Saved Addresses opt into scoped account theme overrides", () => {
    assert.match(profileSource, /className="account-page account-profile-page"/);
    assert.match(addressesSource, /className="account-page account-addresses-page"/);
    assert.doesNotMatch(editProfileSource, /account-profile-page|account-addresses-page/);
});

test("account primary actions and form focus states use monochrome styling", () => {
    assert.match(accountStyles, /\.account-profile-page \.custom-button\.button-primary[\s\S]*?background:\s*#111;\s*color:\s*#fff;/);
    assert.match(accountStyles, /\.account-addresses-page \.account-button[\s\S]*?background:\s*#111;\s*color:\s*#fff;/);
    assert.match(accountStyles, /\.account-profile-page \.input-field:focus[\s\S]*?border-color:\s*#111;/);
});

test("account alerts, default address badge, and disabled controls use neutral colors", () => {
    assert.match(accountStyles, /\.account-profile-page \.account-alert[\s\S]*?background:\s*#f4f4f4;\s*color:\s*#222;/);
    assert.match(accountStyles, /\.account-addresses-page \.default-badge[\s\S]*?background:\s*#f2f2f2;\s*color:\s*#222;/);
    assert.match(accountStyles, /\.account-profile-page \.custom-button:disabled[\s\S]*?background:\s*#e8e8e8;\s*color:\s*#666;/);
});

test("Edit Profile controls use scoped monochrome colors without changing its behavior", () => {
    assert.match(editProfileSource, /className="account-page account-form-page"/);
    assert.match(accountStyles, /\.account-form-page \.custom-button\.button-primary[\s\S]*?background:\s*#111;\s*color:\s*#fff;/);
    assert.match(accountStyles, /\.account-form-page \.account-form input:focus[\s\S]*?border-color:\s*#111;/);
    assert.match(accountStyles, /\.account-form-page \.account-alert[\s\S]*?background:\s*#f4f4f4;\s*color:\s*#222;/);
    assert.match(editProfileSource, /updateProfile\(\{ full_name: fullName\.trim\(\) \}\)/);
    assert.match(editProfileSource, /notifySuccess\(result\.message \|\| "Profile updated\."\)/);
});
