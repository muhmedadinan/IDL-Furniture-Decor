export const PRODUCT_IMAGE_MAGNIFIER_WIDTH = 550;
export const PRODUCT_IMAGE_MAGNIFIER_HEIGHT = 506;
export const PRODUCT_IMAGE_MAGNIFICATION = 2.5;

const MAGNIFIER_LENS_BASE_WIDTH = 550;
const MAGNIFIER_LENS_BASE_HEIGHT = 506;

const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));

export function calculateProductImageMagnifier({
    clientX,
    clientY,
    frameRect,
    imageRect,
    naturalWidth,
    naturalHeight,
    imageUrl,
    imageId,
    panelWidth = PRODUCT_IMAGE_MAGNIFIER_WIDTH,
    panelHeight = PRODUCT_IMAGE_MAGNIFIER_HEIGHT,
    desiredMagnification = PRODUCT_IMAGE_MAGNIFICATION,
}) {
    if (
        !frameRect
        || !imageRect
        || !Number.isFinite(naturalWidth)
        || !Number.isFinite(naturalHeight)
        || naturalWidth <= 0
        || naturalHeight <= 0
        || !Number.isFinite(clientX)
        || !Number.isFinite(clientY)
        || panelWidth <= 0
        || panelHeight <= 0
    ) return null;

    const fitScale = Math.min(imageRect.width / naturalWidth, imageRect.height / naturalHeight);
    const renderedWidth = naturalWidth * fitScale;
    const renderedHeight = naturalHeight * fitScale;
    const renderedLeft = imageRect.left - frameRect.left + (imageRect.width - renderedWidth) / 2;
    const renderedTop = imageRect.top - frameRect.top + (imageRect.height - renderedHeight) / 2;
    const pointerX = clientX - imageRect.left - (imageRect.width - renderedWidth) / 2;
    const pointerY = clientY - imageRect.top - (imageRect.height - renderedHeight) / 2;

    if (pointerX < 0 || pointerY < 0 || pointerX > renderedWidth || pointerY > renderedHeight) return null;

    // Keep the panel filled even when the image is narrower or shorter than
    // the panel (for example, portrait product photos in a landscape frame).
    const magnification = Math.max(
        desiredMagnification,
        MAGNIFIER_LENS_BASE_WIDTH / renderedWidth,
        MAGNIFIER_LENS_BASE_HEIGHT / renderedHeight,
    );
    if (!Number.isFinite(magnification) || magnification <= 1) return null;

    const lensWidth = Math.min(renderedWidth, MAGNIFIER_LENS_BASE_WIDTH / magnification);
    const lensHeight = Math.min(renderedHeight, MAGNIFIER_LENS_BASE_HEIGHT / magnification);
    const lensLeftWithinImage = clamp(pointerX - lensWidth / 2, 0, renderedWidth - lensWidth);
    const lensTopWithinImage = clamp(pointerY - lensHeight / 2, 0, renderedHeight - lensHeight);

    return {
        imageId,
        imageUrl,
        magnification,
        lens: {
            left: renderedLeft + lensLeftWithinImage,
            top: renderedTop + lensTopWithinImage,
            width: lensWidth,
            height: lensHeight,
        },
        panelImage: {
            width: renderedWidth * magnification,
            height: renderedHeight * magnification,
            left: panelWidth / 2 - (lensLeftWithinImage + lensWidth / 2) * magnification,
            top: panelHeight / 2 - (lensTopWithinImage + lensHeight / 2) * magnification,
        },
    };
}

export function isProductImageMagnifierVisible({ activeImageId, activeImageUrl, magnifier }) {
    return Boolean(
        activeImageUrl
        && magnifier
        && magnifier.imageId === activeImageId
        && magnifier.imageUrl === activeImageUrl,
    );
}

export function updateProductImageMagnifierFromPointer({
    event,
    frameElement,
    imageElement,
    imageUrl,
    imageId,
    setMagnifier,
}) {
    if (!frameElement || !imageElement || !imageElement.complete) {
        setMagnifier(null);
        return null;
    }

    const geometry = calculateProductImageMagnifier({
        clientX: event.clientX,
        clientY: event.clientY,
        frameRect: frameElement.getBoundingClientRect(),
        imageRect: imageElement.getBoundingClientRect(),
        naturalWidth: imageElement.naturalWidth,
        naturalHeight: imageElement.naturalHeight,
        imageUrl,
        imageId,
    });
    setMagnifier(geometry);
    return geometry;
}

export function clearProductImageMagnifier(setMagnifier) {
    setMagnifier(null);
}
