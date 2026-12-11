export const MAX_PRODUCT_IMAGE_BYTES = 5 * 1024 * 1024;
export const MIN_PRODUCT_IMAGE_DIMENSION = 100;
export const MAX_PRODUCT_IMAGE_DIMENSION = 4000;

export function getCropOutputDimensions(width, height, maxDimension = MAX_PRODUCT_IMAGE_DIMENSION) {
    if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
        throw new Error("The selected crop has invalid dimensions.");
    }
    const scale = Math.min(1, maxDimension / width, maxDimension / height);
    const output = { width: Math.round(width * scale), height: Math.round(height * scale) };
    if (output.width < MIN_PRODUCT_IMAGE_DIMENSION || output.height < MIN_PRODUCT_IMAGE_DIMENSION) {
        throw new Error("The crop must be at least 100 × 100 pixels. Adjust the crop area and try again.");
    }
    return output;
}

function loadImage(file) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const image = new Image();
        image.onload = () => resolve({ image, url });
        image.onerror = () => {
            URL.revokeObjectURL(url);
            reject(new Error("The selected image could not be read for cropping."));
        };
        image.src = url;
    });
}

function canvasToBlob(canvas, type, quality) {
    return new Promise((resolve, reject) => {
        canvas.toBlob((blob) => {
            if (!blob || (blob.type !== type && blob.type !== "image/png")) {
                reject(new Error("The browser could not create the requested image format."));
                return;
            }
            resolve(blob);
        }, type, quality);
    });
}

export async function cropProductImage(file, area) {
    if (!file || !["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
        throw new Error("Choose a JPEG, PNG, or WEBP image.");
    }
    if (!area || ![area.x, area.y, area.width, area.height].every(Number.isFinite)) {
        throw new Error("Adjust the crop area before applying it.");
    }

    const { image, url } = await loadImage(file);
    try {
        const sourceX = Math.max(0, Math.floor(area.x));
        const sourceY = Math.max(0, Math.floor(area.y));
        const sourceWidth = Math.min(image.naturalWidth - sourceX, Math.ceil(area.width));
        const sourceHeight = Math.min(image.naturalHeight - sourceY, Math.ceil(area.height));
        const output = getCropOutputDimensions(sourceWidth, sourceHeight);
        const canvas = document.createElement("canvas");
        canvas.width = output.width;
        canvas.height = output.height;
        const context = canvas.getContext("2d");
        if (!context) throw new Error("Image processing is not available in this browser.");
        context.drawImage(
            image,
            sourceX,
            sourceY,
            sourceWidth,
            sourceHeight,
            0,
            0,
            output.width,
            output.height,
        );

        let blob;
        let outputType = file.type;
        if (file.type === "image/png") {
            blob = await canvasToBlob(canvas, file.type);
        } else {
            let quality = 0.92;
            do {
                blob = await canvasToBlob(canvas, file.type, quality);
                if (blob.type !== file.type) {
                    outputType = blob.type;
                    break;
                }
                quality -= 0.12;
            } while (blob.size > MAX_PRODUCT_IMAGE_BYTES && quality >= 0.56);
        }

        if (blob.size > MAX_PRODUCT_IMAGE_BYTES) {
            throw new Error("The cropped image exceeds the 5 MiB upload limit. Choose a smaller crop area.");
        }
        const extension = outputType === "image/jpeg" ? ".jpg" : outputType === "image/png" ? ".png" : ".webp";
        const baseName = file.name.replace(/\.[^.]+$/, "") || "product-image";
        return new File([blob], `${baseName}-cropped${extension}`, {
            type: outputType,
            lastModified: Date.now(),
        });
    } finally {
        URL.revokeObjectURL(url);
    }
}
