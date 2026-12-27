import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { UserRound, X } from "lucide-react";
import MainLayout from "../../../layouts/storefront/MainLayout";
import AccountSecuritySettings from "./AccountSecuritySettings";
import Button from "../../../components/common/Button";
import FeedbackMessage from "../../../components/common/FeedbackMessage";
import { notifyError } from "../../../utils/notifications.js";
import { useAuth } from "../../../context/AuthContext";
import { deleteProfileImage, uploadProfileImage } from "../../../services/accountService";
import "./account.css";

const MAX_PROFILE_IMAGE_SIZE = 5 * 1024 * 1024;
const PROFILE_IMAGE_FORMATS = [
    { mimeType: "image/jpeg", extension: /\.(jpe?g)$/i },
    { mimeType: "image/png", extension: /\.png$/i },
    { mimeType: "image/webp", extension: /\.webp$/i },
];

export function ProfileSectionNavigation({ activeSection, onChange }) {
    return (
        <nav className="account-section-switcher" aria-label="Profile sections">
            <button
                type="button"
                aria-pressed={activeSection === "profile"}
                onClick={() => onChange("profile")}
            >
                My Profile
            </button>
            <button
                type="button"
                aria-pressed={activeSection === "security"}
                onClick={() => onChange("security")}
            >
                Account Security
            </button>
        </nav>
    );
}

function RemoveProfileImageDialog({ open, loading, error, onCancel, onConfirm }) {
    const dialogRef = useRef(null);
    const cancelButtonRef = useRef(null);
    const previousFocusRef = useRef(null);
    const onCancelRef = useRef(onCancel);
    const loadingRef = useRef(loading);

    useEffect(() => {
        onCancelRef.current = onCancel;
        loadingRef.current = loading;
    }, [loading, onCancel]);

    useEffect(() => {
        if (!open) return undefined;

        previousFocusRef.current = document.activeElement;
        cancelButtonRef.current?.focus();

        const handleKeyDown = (event) => {
            if (event.key === "Escape" && !loadingRef.current) {
                onCancelRef.current();
            }
            if (event.key === "Tab") {
                const controls = dialogRef.current?.querySelectorAll("button:not(:disabled)");
                const first = controls?.[0];
                const last = controls?.[controls.length - 1];

                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last?.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first?.focus();
                }
            }
        };

        const dialog = dialogRef.current;
        dialog?.addEventListener("keydown", handleKeyDown);
        return () => {
            dialog?.removeEventListener("keydown", handleKeyDown);
            previousFocusRef.current?.focus?.();
        };
    }, [open]);

    if (!open) return null;

    return (
        <div className="remove-profile-dialog-backdrop">
            <section
                ref={dialogRef}
                className="remove-profile-dialog"
                role="alertdialog"
                aria-modal="true"
                aria-labelledby="remove-profile-dialog-title"
                aria-describedby="remove-profile-dialog-message"
            >
                <button
                    type="button"
                    className="remove-profile-dialog-close"
                    onClick={onCancel}
                    disabled={loading}
                    aria-label="Close confirmation"
                >
                    <X size={19} aria-hidden="true" />
                </button>
                <p className="remove-profile-dialog-eyebrow">PROFILE IMAGE</p>
                <h2 id="remove-profile-dialog-title">Remove Profile Image?</h2>
                <p id="remove-profile-dialog-message">
                    Are you sure you want to remove your profile image? You can upload a new one anytime.
                </p>
                {error && <p className="remove-profile-dialog-error" role="alert">{error}</p>}
                <div className="remove-profile-dialog-actions">
                    <button
                        ref={cancelButtonRef}
                        type="button"
                        className="remove-profile-dialog-cancel"
                        onClick={onCancel}
                        disabled={loading}
                    >
                        Cancel
                    </button>
                    <button
                        type="button"
                        className="remove-profile-dialog-confirm"
                        onClick={onConfirm}
                        disabled={loading}
                    >
                        {loading ? "Removing…" : "Remove Image"}
                    </button>
                </div>
            </section>
        </div>
    );
}

export default function Profile() {
    const { user: profile, updateUser } = useAuth();
    const [activeSection, setActiveSection] = useState("profile");
    const [imageMessage, setImageMessage] = useState(null);
    const [selectedImage, setSelectedImage] = useState(null);
    const [previewUrl, setPreviewUrl] = useState("");
    const [imageLoadFailed, setImageLoadFailed] = useState(false);
    const [uploadingImage, setUploadingImage] = useState(false);
    const [deletingImage, setDeletingImage] = useState(false);
    const [removeDialogOpen, setRemoveDialogOpen] = useState(false);
    const fileInputRef = useRef(null);
    const uploadInProgress = useRef(false);
    const deleteInProgress = useRef(false);

    useEffect(() => {
        if (!previewUrl) return undefined;
        return () => URL.revokeObjectURL(previewUrl);
    }, [previewUrl]);

    const handleImageSelection = (event) => {
        const file = event.target.files?.[0];
        if (!file) return;

        setImageMessage(null);
        const matchedFormat = PROFILE_IMAGE_FORMATS.find((format) => format.extension.test(file.name));
        if (!file.size) {
            setSelectedImage(null);
            setPreviewUrl("");
            setImageMessage({ type: "error", text: "The selected image is empty." });
        } else if (file.size > MAX_PROFILE_IMAGE_SIZE) {
            setSelectedImage(null);
            setPreviewUrl("");
            setImageMessage({ type: "error", text: "Image size cannot exceed 5 MB." });
        } else if (!matchedFormat || (file.type && file.type !== matchedFormat.mimeType)) {
            setSelectedImage(null);
            setPreviewUrl("");
            setImageMessage({ type: "error", text: "Choose a JPG, PNG or WEBP image." });
        } else {
            setSelectedImage(file);
            setPreviewUrl(URL.createObjectURL(file));
            setImageLoadFailed(false);
        }

        event.target.value = "";
    };

    const handleImageUpload = async () => {
        if (!selectedImage || uploadInProgress.current) return;
        uploadInProgress.current = true;
        setUploadingImage(true);
        setImageMessage(null);

        try {
            const response = await uploadProfileImage(selectedImage);
            if (!response.success || !response.profile_image) {
                throw new Error(response.message || "Image upload failed.");
            }
            const imageData = { profile_image: response.profile_image };
            updateUser(imageData);
            setSelectedImage(null);
            setPreviewUrl("");
            setImageLoadFailed(false);
            setImageMessage({ type: "success", text: response.message || "Profile image updated." });
        } catch (uploadError) {
            const data = uploadError.response?.data;
            const imageErrors = data?.errors?.profile_image;
            if (imageErrors) {
                setImageMessage({ type: "error", text: Array.isArray(imageErrors) ? imageErrors[0] : imageErrors });
            } else notifyError(data?.message || "Could not upload your profile image.");
        } finally {
            uploadInProgress.current = false;
            setUploadingImage(false);
        }
    };

    const handleImageDelete = async () => {
        if (!profile?.profile_image || deleteInProgress.current) return;

        deleteInProgress.current = true;
        setDeletingImage(true);
        setImageMessage(null);
        try {
            const response = await deleteProfileImage();
            if (!response?.success) {
                throw new Error(response?.message || "Could not remove your profile image.");
            }
            const imageData = { profile_image: response.profile_image ?? null };
            updateUser(imageData);
            setSelectedImage(null);
            setPreviewUrl("");
            setImageLoadFailed(false);
            setImageMessage({ type: "success", text: response.message || "Profile image removed." });
            setRemoveDialogOpen(false);
        } catch (deleteError) {
            notifyError(deleteError.response?.data?.message || "Could not remove your profile image.");
        } finally {
            deleteInProgress.current = false;
            setDeletingImage(false);
        }
    };

    const openImageRemovalDialog = () => {
        if (!profile?.profile_image || uploadingImage || deletingImage) return;
        setImageMessage(null);
        setRemoveDialogOpen(true);
    };

    const closeImageRemovalDialog = () => {
        if (deleteInProgress.current) return;
        setRemoveDialogOpen(false);
    };

    return <MainLayout><main className="account-page account-profile-page">
        <div className="account-heading"><div><p className="account-eyebrow">MY ACCOUNT</p><h1>Your profile</h1><p>View and manage your personal details.</p></div><Link className="account-button" to="/edit-profile">Edit profile</Link></div>
        {!profile && <p>Loading your profile…</p>}
        {profile && <>
            <ProfileSectionNavigation activeSection={activeSection} onChange={setActiveSection} />
            <div hidden={activeSection !== "profile"}>
            <section className="account-card profile-image-card" aria-label="Profile image">
                <div className="profile-image-avatar">
                    {(previewUrl || profile.profile_image) && !imageLoadFailed ? (
                        <img
                            key={previewUrl || profile.profile_image}
                            src={previewUrl || profile.profile_image}
                            alt="Profile"
                            onError={() => setImageLoadFailed(true)}
                            onLoad={() => setImageLoadFailed(false)}
                        />
                    ) : (
                        <UserRound aria-hidden="true" />
                    )}
                </div>
                <div className="profile-image-content">
                    <h2>Profile image</h2>
                    <p>JPG, PNG or WEBP. Maximum size 5 MB.</p>
                    {imageMessage && !removeDialogOpen && (imageMessage.type === "error"
                        ? <p className="account-alert" role="alert">{imageMessage.text}</p>
                        : <FeedbackMessage
                            type="success"
                            message={imageMessage.text}
                            className="account-success"
                            onDismiss={() => setImageMessage(null)}
                        />)}
                    <input
                        ref={fileInputRef}
                        className="profile-image-file-input"
                        type="file"
                        accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                        aria-label="Choose a profile image"
                        onChange={handleImageSelection}
                    />
                    <div className="profile-image-actions">
                        <Button
                            type="button"
                            variant="outline"
                            onClick={() => fileInputRef.current?.click()}
                            disabled={uploadingImage || deletingImage}
                        >
                            {profile.profile_image ? "Change image" : "Choose image"}
                        </Button>
                        {selectedImage && (
                            <>
                                <Button
                                    type="button"
                                    onClick={handleImageUpload}
                                    loading={uploadingImage}
                                    disabled={uploadingImage || deletingImage}
                                >
                                    {uploadingImage ? "Uploading…" : "Upload image"}
                                </Button>
                                <button
                                    className="profile-image-cancel"
                                    type="button"
                                    disabled={uploadingImage}
                                    onClick={() => { setSelectedImage(null); setPreviewUrl(""); setImageMessage(null); }}
                                >
                                    Cancel
                                </button>
                            </>
                        )}
                        {profile.profile_image && !selectedImage && (
                            <button
                                className="profile-image-remove"
                                type="button"
                                onClick={openImageRemovalDialog}
                                disabled={deletingImage || uploadingImage}
                            >
                                {deletingImage ? "Removing…" : "Remove image"}
                            </button>
                        )}
                    </div>
                    {selectedImage && <p className="profile-image-filename">Selected: {selectedImage.name}</p>}
                </div>
            </section>
            <section className="account-card account-details">
                <div><span>Full name</span><strong>{profile.full_name || "—"}</strong></div>
                <div><span>Email address</span><strong>{profile.email}</strong></div>
                <div><span>Account type</span><strong>{profile.role}</strong></div>
                <Link to="/addresses">Manage saved addresses →</Link>
            </section>
            </div>
            <section className="account-security-view" aria-label="Account Security" hidden={activeSection !== "security"}>
                <button
                    className="account-back account-security-back"
                    type="button"
                    onClick={() => setActiveSection("profile")}
                >
                    ← Back to My Profile
                </button>
                <AccountSecuritySettings
                    currentEmail={profile.email}
                    onEmailChanged={updateUser}
                />
            </section>
        </>}
        <RemoveProfileImageDialog
            open={removeDialogOpen}
            loading={deletingImage}
            error={imageMessage?.type === "error" ? imageMessage.text : ""}
            onCancel={closeImageRemovalDialog}
            onConfirm={handleImageDelete}
        />
    </main></MainLayout>;
}
