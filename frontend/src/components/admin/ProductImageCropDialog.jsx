import { useEffect, useMemo, useRef, useState } from "react";
import Cropper from "react-easy-crop";
import { cropProductImage } from "../../utils/cropProductImage";
import "./ProductImageCropDialog.css";

const ASPECT_RATIOS = [
    { label: "Original", value: "original" },
    { label: "Square", value: 1 },
    { label: "4:3", value: 4 / 3 },
    { label: "16:9", value: 16 / 9 },
];

export default function ProductImageCropDialog({ file, onApply, onCancel }) {
    const [crop, setCrop] = useState({ x: 0, y: 0 });
    const [zoom, setZoom] = useState(1);
    const [aspectChoice, setAspectChoice] = useState("original");
    const [naturalSize, setNaturalSize] = useState(null);
    const [croppedAreaPixels, setCroppedAreaPixels] = useState(null);
    const [processing, setProcessing] = useState(false);
    const [error, setError] = useState("");
    const cancelButtonRef = useRef(null);
    const dialogRef = useRef(null);
    const onCancelRef = useRef(onCancel);

    const imageUrl = useMemo(() => URL.createObjectURL(file), [file]);
    const aspect = aspectChoice === "original"
        ? naturalSize?.width / naturalSize?.height || 1
        : aspectChoice;

    useEffect(() => {
        onCancelRef.current = onCancel;
    }, [onCancel]);

    useEffect(() => () => URL.revokeObjectURL(imageUrl), [imageUrl]);

    useEffect(() => {
        const previousFocus = document.activeElement;
        cancelButtonRef.current?.focus();
        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !processing) onCancelRef.current();
            if (event.key !== "Tab") return;
            const controls = dialogRef.current?.querySelectorAll("button:not(:disabled), input:not(:disabled), select:not(:disabled)");
            if (!controls?.length) return;
            const first = controls[0];
            const last = controls[controls.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        };
        document.addEventListener("keydown", handleKeyDown);
        return () => {
            document.removeEventListener("keydown", handleKeyDown);
            previousFocus?.focus?.();
        };
    }, [processing]);

    const handleApply = async () => {
        if (!croppedAreaPixels || processing) return;
        setProcessing(true);
        setError("");
        try {
            const croppedFile = await cropProductImage(file, croppedAreaPixels);
            await onApply(croppedFile);
        } catch (cropError) {
            setError(cropError.message || "The image could not be cropped. Try adjusting the crop area.");
        } finally {
            setProcessing(false);
        }
    };

    return (
        <div className="product-image-crop-backdrop">
            <section
                ref={dialogRef}
                className="product-image-crop-dialog"
                role="dialog"
                aria-modal="true"
                aria-labelledby="product-image-crop-title"
                aria-describedby="product-image-crop-description"
            >
                <header className="product-image-crop-header">
                    <div>
                        <h2 id="product-image-crop-title">Crop product image</h2>
                        <p id="product-image-crop-description" title={file.name}>{file.name}</p>
                    </div>
                </header>

                <div className="product-image-crop-stage">
                    <Cropper
                        image={imageUrl}
                        crop={crop}
                        zoom={zoom}
                        aspect={aspect}
                        onCropChange={setCrop}
                        onZoomChange={setZoom}
                        onCropComplete={(_, pixels) => setCroppedAreaPixels(pixels)}
                        onMediaLoaded={(media) => setNaturalSize({
                            width: media.naturalWidth,
                            height: media.naturalHeight,
                        })}
                        restrictPosition
                    />
                </div>

                <div className="product-image-crop-controls">
                    <label>
                        Crop ratio
                        <select
                            value={aspectChoice}
                            onChange={(event) => setAspectChoice(event.target.value === "original"
                                ? "original"
                                : Number(event.target.value))}
                            disabled={processing}
                            aria-label="Crop aspect ratio"
                        >
                            {ASPECT_RATIOS.map((ratio) => (
                                <option key={ratio.label} value={ratio.value}>{ratio.label}</option>
                            ))}
                        </select>
                    </label>
                    <label className="product-image-crop-zoom">
                        Zoom
                        <input
                            type="range"
                            min="1"
                            max="3"
                            step="0.05"
                            value={zoom}
                            onChange={(event) => setZoom(Number(event.target.value))}
                            disabled={processing}
                            aria-label="Zoom crop"
                        />
                    </label>
                </div>

                {error && <p className="product-image-crop-error" role="alert">{error}</p>}
                <footer className="product-image-crop-actions">
                    <button ref={cancelButtonRef} type="button" className="product-image-crop-secondary" onClick={onCancel} disabled={processing}>
                        Cancel image
                    </button>
                    <button type="button" className="product-image-crop-primary" onClick={handleApply} disabled={processing || !croppedAreaPixels}>
                        {processing ? "Processing…" : "Crop and apply"}
                    </button>
                </footer>
            </section>
        </div>
    );
}
