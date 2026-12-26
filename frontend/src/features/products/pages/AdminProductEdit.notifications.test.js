import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("./AdminProductEdit.jsx", import.meta.url), "utf8");

test("product image operation notice has one FeedbackMessage owner", () => {
    const owners = source.match(/<FeedbackMessage[^>]*message=\{notice\}/g) || [];
    assert.equal(owners.length, 1);
});

test("image upload reports once after optional primary-image update finishes", () => {
    const start = source.indexOf("const completeImageUpload = async");
    const end = source.indexOf("const handleUploadPendingImages = async", start);
    const uploadCompletion = source.slice(start, end);
    const noticeUpdates = uploadCompletion.match(/setNotice\(/g) || [];

    assert.equal(noticeUpdates.length, 1);
    assert.ok(uploadCompletion.indexOf("updateAdminProductImage") < uploadCompletion.indexOf("setNotice("));
});
