import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
    getContainedImageSize,
    getNormalizedImagePoint,
    getZoomCanvasLayout,
    toggleProductImageViewerZoom,
} from "./productImageViewer.js";

const productDetails = readFileSync(new URL("../features/products/pages/ProductDetails.jsx", import.meta.url), "utf8");
const productDetailsCss = readFileSync(new URL("../features/products/pages/ProductDetails.css", import.meta.url), "utf8");

test("selected main image opens the viewer with its original selected URL", () => {
    assert.match(productDetails, /className="product-detail-image-trigger"[\s\S]*?onClick=\{\(\) => \{[\s\S]*?setZoomOpen\(true\)/);
    assert.match(productDetails, /<img[\s\S]*?src=\{activeImageUrl\}[\s\S]*?alt=\{activeImage\?\.alt_text \|\| product\.name\}/);
    assert.doesNotMatch(productDetails, /Inspect image/);
});

test("selected source image initially fits the viewport without changing its aspect ratio", () => {
    const fit = getContainedImageSize({ width: 2400, height: 1600 }, { width: 1200, height: 700 });
    assert.deepEqual(fit, { width: 1050, height: 700 });
    assert.equal(fit.width / fit.height, 1.5);
    assert.equal(getContainedImageSize({ width: 0, height: 20 }, { width: 100, height: 100 }), null);
    assert.match(productDetailsCss, /\.product-detail-zoom-image img\s*\{[^}]*object-fit:\s*contain/s);
});

test("viewer image button toggles zoom without closing the dialog", () => {
    assert.equal(toggleProductImageViewerZoom(false), true);
    assert.equal(toggleProductImageViewerZoom(true), false);
    assert.match(productDetails, /setViewerZoomed\(toggleProductImageViewerZoom\)/);
    assert.match(productDetails, /onClick=\{handleViewerImageClick\}/);
    assert.match(productDetails, /const handleViewerImageClick = \(event\) => \{\s*event\.stopPropagation\(\);/);
    assert.match(productDetails, /aria-label=\{viewerZoomed \? "Zoom out on product image" : "Zoom in on product image"\}/);
    assert.match(productDetails, /aria-pressed=\{viewerZoomed\}/);
});

test("backdrop and close control close the lightbox while image clicks do not", () => {
    assert.match(productDetails, /onClick=\{\(event\) => \{ if \(event\.target === event\.currentTarget\) closeImageViewer\(\); \}\}/);
    assert.match(productDetails, /className="product-detail-zoom-close"[^>]*onClick=\{closeImageViewer\}[^>]*aria-label="Close image viewer"/);
    assert.match(productDetails, /const handleViewerImageClick = \(event\) => \{\s*event\.stopPropagation\(\);/);
});

test("viewer traps focus, closes on Escape, restores focus, and locks background scroll", () => {
    assert.match(productDetails, /zoomCloseRef\.current\?\.focus\(\)/);
    assert.match(productDetails, /if \(event\.key === "Escape"\)\s*\{\s*setZoomOpen\(false\)/);
    assert.match(productDetails, /if \(event\.key === "Tab"\)[\s\S]*?event\.preventDefault\(\)/);
    assert.match(productDetails, /document\.body\.style\.overflow = "hidden"/);
    assert.match(productDetails, /document\.documentElement\.style\.overflow = "hidden"/);
    assert.match(productDetails, /openerElement\?\.focus\(\)/);
});

test("changing gallery images resets viewer zoom and invalid images are not offered", () => {
    assert.match(productDetails, /setSelectedImage\(\{ slug, id: images\[index\]\.id \}\);\s*setViewerZoomed\(false\);\s*setViewerNaturalSize\(null\);/);
    assert.match(productDetails, /activeImageUrl && !activeImageFailed \? \(/);
    assert.match(productDetails, /onError=\{\(\) => handleImageError\(activeImage\.id\)\}/);
});

test("viewer remains bounded and avoids animated layout movement while zooming", () => {
    assert.match(productDetailsCss, /\.product-detail-zoom-backdrop\s*\{[^}]*position:\s*fixed;[^}]*inset:\s*0/s);
    assert.match(productDetailsCss, /\.product-detail-zoom-viewport\s*\{[^}]*overflow:\s*auto;[^}]*overscroll-behavior:\s*contain/s);
    assert.doesNotMatch(productDetailsCss, /\.product-detail-zoom-image\s*\{[^}]*transition:/s);
});

test("click coordinates normalize to distinct left, center, and right image points", () => {
    const imageRect = { left: 100, top: 50, width: 800, height: 600 };
    const point = (x) => getNormalizedImagePoint({
        clientX: x,
        clientY: 350,
        imageRect,
        naturalWidth: 1600,
        naturalHeight: 1200,
    });

    assert.equal(point(180).x, 0.1);
    assert.equal(point(500).x, 0.5);
    assert.equal(point(820).x, 0.9);
});

test("contain-fit letterboxing is excluded from normalized coordinates", () => {
    const imageRect = { left: 100, top: 50, width: 800, height: 600 };
    const point = (clientX, clientY) => getNormalizedImagePoint({
        clientX,
        clientY,
        imageRect,
        naturalWidth: 600,
        naturalHeight: 1200,
    });

    assert.equal(point(100, 350), null);
    assert.deepEqual(point(500, 110), { x: 0.5, y: 0.1 });
    assert.deepEqual(point(500, 590), { x: 0.5, y: 0.9 });
});

test("zoom canvas keeps the clicked point at the same viewport position", () => {
    const imageSize = { width: 1288, height: 966 };
    const viewportSize = { width: 752, height: 552 };
    const screenPoint = { x: 240, y: 180 };
    const leftClick = getZoomCanvasLayout({
        imageSize,
        viewportSize,
        normalizedPoint: { x: 0.1, y: 0.2 },
        screenPoint,
    });
    const centerClick = getZoomCanvasLayout({
        imageSize,
        viewportSize,
        normalizedPoint: { x: 0.5, y: 0.5 },
        screenPoint,
    });
    const rightClick = getZoomCanvasLayout({
        imageSize,
        viewportSize,
        normalizedPoint: { x: 0.9, y: 0.8 },
        screenPoint,
    });

    for (const [layout, point] of [
        [leftClick, { x: 0.1, y: 0.2 }],
        [centerClick, { x: 0.5, y: 0.5 }],
        [rightClick, { x: 0.9, y: 0.8 }],
    ]) {
        assert.ok(Math.abs(layout.imageLeft + point.x * imageSize.width - layout.scrollLeft - screenPoint.x) < 0.001);
        assert.ok(Math.abs(layout.imageTop + point.y * imageSize.height - layout.scrollTop - screenPoint.y) < 0.001);
        assert.ok(layout.scrollLeft >= 0 && layout.scrollTop >= 0);
        assert.ok(layout.width >= viewportSize.width && layout.height >= viewportSize.height);
    }
    assert.notEqual(leftClick.scrollLeft, rightClick.scrollLeft);
    assert.notEqual(leftClick.scrollTop, rightClick.scrollTop);
});

test("click uses the rendered image bounds and resetting zoom clears its anchored layout", () => {
    assert.match(productDetails, /imageRect: image\.getBoundingClientRect\(\)/);
    assert.match(productDetails, /normalizedPoint = getNormalizedImagePoint/);
    assert.match(productDetails, /const zoomLayout = getZoomCanvasLayout\(/);
    assert.match(productDetails, /setViewerZoomLayout\(zoomLayout\)/);
    assert.match(productDetails, /if \(viewerZoomed\) \{\s*setViewerZoomLayout\(null\);\s*setViewerZoomed\(false\)/);
    assert.match(productDetails, /setViewerZoomLayout\(null\);\s*clearProductImageMagnifier/);
    assert.match(productDetails, /onClick=\{handleViewerImageClick\}/);
});
