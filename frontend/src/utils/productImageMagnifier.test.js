import assert from "node:assert/strict";
import { test } from "node:test";

import {
    calculateProductImageMagnifier,
    clearProductImageMagnifier,
    PRODUCT_IMAGE_MAGNIFIER_HEIGHT,
    PRODUCT_IMAGE_MAGNIFIER_WIDTH,
    updateProductImageMagnifierFromPointer,
} from "./productImageMagnifier.js";

const frameRect = { left: 100, top: 80, width: 600, height: 450 };
const imageRect = { left: 101, top: 81, width: 598, height: 448 };

function getMagnifier(clientX, clientY, overrides = {}) {
    return calculateProductImageMagnifier({
        clientX,
        clientY,
        frameRect,
        imageRect,
        naturalWidth: 1200,
        naturalHeight: 900,
        imageUrl: "/media/front.jpg",
        imageId: 7,
        ...overrides,
    });
}

test("pointer movement updates the bounded lens and magnified image position", () => {
    const center = getMagnifier(400, 305);
    const moved = getMagnifier(500, 350);

    assert.ok(center);
    assert.ok(moved);
    assert.notEqual(center.panelImage.left, moved.panelImage.left);
    assert.notEqual(center.panelImage.top, moved.panelImage.top);
    assert.ok(center.lens.left >= 0);
    assert.ok(center.lens.top >= 0);
    assert.ok(center.lens.left + center.lens.width <= frameRect.width);
    assert.ok(center.lens.top + center.lens.height <= frameRect.height);
    assert.ok(center.panelImage.width > imageRect.width);
});

test("lens remains within image bounds and ignores pointer positions in object-fit letterboxing", () => {
    const edge = getMagnifier(102, 82);
    assert.ok(edge.lens.left >= 0);
    assert.ok(edge.lens.top >= 0);

    const outsideLetterbox = calculateProductImageMagnifier({
        clientX: 120,
        clientY: 300,
        frameRect,
        imageRect,
        naturalWidth: 600,
        naturalHeight: 1200,
        imageUrl: "/media/portrait.jpg",
        imageId: 9,
    });
    assert.equal(outsideLetterbox, null);
});

test("magnified image fills the panel for a portrait image in a landscape frame", () => {
    const portrait = calculateProductImageMagnifier({
        clientX: 400,
        clientY: 300,
        frameRect,
        imageRect,
        naturalWidth: 500,
        naturalHeight: 2000,
        imageUrl: "/media/portrait.jpg",
        imageId: 12,
    });

    assert.ok(portrait);
    assert.ok(portrait.panelImage.width >= PRODUCT_IMAGE_MAGNIFIER_WIDTH);
    assert.ok(portrait.panelImage.height >= PRODUCT_IMAGE_MAGNIFIER_HEIGHT);
    assert.ok(portrait.lens.width <= imageRect.width);
    assert.ok(portrait.lens.height <= imageRect.height);
});

test("magnifier tracks the currently selected image and clears on leave or failed load", () => {
    let current = null;
    const frameElement = { getBoundingClientRect: () => frameRect };
    const imageElement = {
        complete: true,
        naturalWidth: 1200,
        naturalHeight: 900,
        getBoundingClientRect: () => imageRect,
    };
    const setMagnifier = (value) => { current = value; };

    updateProductImageMagnifierFromPointer({
        event: { clientX: 400, clientY: 300 },
        frameElement,
        imageElement,
        imageUrl: "/media/side.jpg",
        imageId: 8,
        setMagnifier,
    });
    assert.equal(current.imageId, 8);
    assert.equal(current.imageUrl, "/media/side.jpg");

    imageElement.complete = false;
    updateProductImageMagnifierFromPointer({
        event: { clientX: 400, clientY: 300 },
        frameElement,
        imageElement,
        imageUrl: "/media/broken.jpg",
        imageId: 10,
        setMagnifier,
    });
    assert.equal(current, null);

    current = { imageId: 8 };
    clearProductImageMagnifier(setMagnifier);
    assert.equal(current, null);
});
