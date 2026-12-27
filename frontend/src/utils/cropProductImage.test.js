import test from "node:test";
import assert from "node:assert/strict";
import {
    cropProductImage,
    getCropOutputDimensions,
    MAX_PRODUCT_IMAGE_BYTES,
} from "./cropProductImage.js";

test("crop dimensions preserve aspect ratio and do not upscale", () => {
    assert.deepEqual(getCropOutputDimensions(1200, 800), { width: 1200, height: 800 });
    assert.deepEqual(getCropOutputDimensions(6000, 3000), { width: 4000, height: 2000 });
});

test("crop dimensions reject invalid or too-small output", () => {
    assert.throws(() => getCropOutputDimensions(0, 100), /invalid dimensions/i);
    assert.throws(() => getCropOutputDimensions(99, 120), /at least 100/);
});

async function withCanvasMocks({ width = 6000, height = 3000, blobFactory } = {}, callback) {
    const originalImage = globalThis.Image;
    const originalDocument = globalThis.document;
    const originalCreateObjectURL = URL.createObjectURL;
    const originalRevokeObjectURL = URL.revokeObjectURL;
    let canvasWidth;
    let canvasHeight;

    globalThis.Image = class MockImage {
        naturalWidth = width;
        naturalHeight = height;

        set src(value) {
            this.onload();
        }
    };
    URL.createObjectURL = () => "blob:mock-image";
    URL.revokeObjectURL = () => {};
    globalThis.document = {
        createElement: () => ({
            get width() { return canvasWidth; },
            set width(value) { canvasWidth = value; },
            get height() { return canvasHeight; },
            set height(value) { canvasHeight = value; },
            getContext: () => ({ drawImage() {} }),
            toBlob: (resolve, type) => resolve(blobFactory
                ? blobFactory(type)
                : new Blob(["cropped"], { type })),
        }),
    };

    try {
        await callback(() => ({ width: canvasWidth, height: canvasHeight }));
    } finally {
        globalThis.Image = originalImage;
        globalThis.document = originalDocument;
        URL.createObjectURL = originalCreateObjectURL;
        URL.revokeObjectURL = originalRevokeObjectURL;
    }
}

test("crop processing returns a resized File with matching MIME type and extension", async () => {
    await withCanvasMocks({}, async (canvasSize) => {
        const source = new File(["source"], "living-room.webp", { type: "image/webp" });
        const result = await cropProductImage(source, { x: 0, y: 0, width: 6000, height: 3000 });
        assert.equal(result.name, "living-room-cropped.webp");
        assert.equal(result.type, "image/webp");
        assert.deepEqual(canvasSize(), { width: 4000, height: 2000 });
    });
});

test("crop processing rejects results above the backend 5 MiB limit", async () => {
    await withCanvasMocks({
        blobFactory: (type) => new Blob([new Uint8Array(MAX_PRODUCT_IMAGE_BYTES + 1)], { type }),
    }, async () => {
        const source = new File(["source"], "large.png", { type: "image/png" });
        await assert.rejects(
            cropProductImage(source, { x: 0, y: 0, width: 200, height: 200 }),
            /5 MiB/,
        );
    });
});

test("crop processing fails clearly when canvas processing is unavailable", async () => {
    const originalImage = globalThis.Image;
    const originalDocument = globalThis.document;
    const originalCreateObjectURL = URL.createObjectURL;
    const originalRevokeObjectURL = URL.revokeObjectURL;
    globalThis.Image = class MockImage {
        naturalWidth = 300;
        naturalHeight = 300;
        set src(value) { this.onload(); }
    };
    URL.createObjectURL = () => "blob:mock-image";
    URL.revokeObjectURL = () => {};
    globalThis.document = { createElement: () => ({ getContext: () => null }) };
    try {
        const source = new File(["source"], "image.jpg", { type: "image/jpeg" });
        await assert.rejects(
            cropProductImage(source, { x: 0, y: 0, width: 200, height: 200 }),
            /not available in this browser/i,
        );
    } finally {
        globalThis.Image = originalImage;
        globalThis.document = originalDocument;
        URL.createObjectURL = originalCreateObjectURL;
        URL.revokeObjectURL = originalRevokeObjectURL;
    }
});
