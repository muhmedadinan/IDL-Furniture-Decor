export function getContainedImageSize(imageSize, viewportSize) {
    if (
        !imageSize
        || !viewportSize
        || !Number.isFinite(imageSize.width)
        || !Number.isFinite(imageSize.height)
        || !Number.isFinite(viewportSize.width)
        || !Number.isFinite(viewportSize.height)
        || imageSize.width <= 0
        || imageSize.height <= 0
        || viewportSize.width <= 0
        || viewportSize.height <= 0
    ) return null;

    const scale = Math.min(viewportSize.width / imageSize.width, viewportSize.height / imageSize.height);
    return {
        width: imageSize.width * scale,
        height: imageSize.height * scale,
    };
}

export function toggleProductImageViewerZoom(isZoomed) {
    return !isZoomed;
}

export function getContainedImageBounds(imageRect, naturalWidth, naturalHeight) {
    if (
        !imageRect
        || !Number.isFinite(naturalWidth)
        || !Number.isFinite(naturalHeight)
        || naturalWidth <= 0
        || naturalHeight <= 0
        || imageRect.width <= 0
        || imageRect.height <= 0
    ) return null;

    const scale = Math.min(imageRect.width / naturalWidth, imageRect.height / naturalHeight);
    const width = naturalWidth * scale;
    const height = naturalHeight * scale;
    return {
        left: imageRect.left + (imageRect.width - width) / 2,
        top: imageRect.top + (imageRect.height - height) / 2,
        width,
        height,
    };
}

export function getNormalizedImagePoint({
    clientX,
    clientY,
    imageRect,
    naturalWidth,
    naturalHeight,
}) {
    const bounds = getContainedImageBounds(imageRect, naturalWidth, naturalHeight);
    if (!bounds || !Number.isFinite(clientX) || !Number.isFinite(clientY)) return null;
    if (
        clientX < bounds.left
        || clientX > bounds.left + bounds.width
        || clientY < bounds.top
        || clientY > bounds.top + bounds.height
    ) return null;

    return {
        x: Math.min(1, Math.max(0, (clientX - bounds.left) / bounds.width)),
        y: Math.min(1, Math.max(0, (clientY - bounds.top) / bounds.height)),
    };
}

export function getZoomCanvasLayout({ imageSize, viewportSize, normalizedPoint, screenPoint }) {
    if (
        !imageSize
        || !viewportSize
        || !normalizedPoint
        || !screenPoint
        || !Number.isFinite(imageSize.width)
        || !Number.isFinite(imageSize.height)
        || !Number.isFinite(viewportSize.width)
        || !Number.isFinite(viewportSize.height)
        || imageSize.width <= 0
        || imageSize.height <= 0
        || viewportSize.width <= 0
        || viewportSize.height <= 0
    ) return null;

    const x = Math.min(1, Math.max(0, normalizedPoint.x));
    const y = Math.min(1, Math.max(0, normalizedPoint.y));
    const screenX = Math.min(viewportSize.width, Math.max(0, screenPoint.x));
    const screenY = Math.min(viewportSize.height, Math.max(0, screenPoint.y));
    const imageLeft = Math.max(0, screenX - x * imageSize.width);
    const imageTop = Math.max(0, screenY - y * imageSize.height);
    const scrollLeft = Math.max(0, x * imageSize.width - screenX);
    const scrollTop = Math.max(0, y * imageSize.height - screenY);
    const width = Math.max(viewportSize.width, imageLeft + imageSize.width, scrollLeft + viewportSize.width);
    const height = Math.max(viewportSize.height, imageTop + imageSize.height, scrollTop + viewportSize.height);

    return {
        width,
        height,
        imageWidth: imageSize.width,
        imageHeight: imageSize.height,
        imageLeft,
        imageTop,
        scrollLeft,
        scrollTop,
    };
}
