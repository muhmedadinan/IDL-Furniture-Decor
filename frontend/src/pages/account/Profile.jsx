import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { UserRound } from "lucide-react";
import MainLayout from "../../components/layout/MainLayout";
import AccountSecuritySettings from "./AccountSecuritySettings";
import Button from "../../components/common/Button";
import { useAuth } from "../../context/AuthContext";
import { deleteProfileImage, getProfile, uploadProfileImage } from "../../services/accountService";
import "./account.css";

const MAX_PROFILE_IMAGE_SIZE = 5 * 1024 * 1024;
const PROFILE_IMAGE_FORMATS = [
    { mimeType: "image/jpeg", extension: /\.(jpe?g)$/i },
    { mimeType: "image/png", extension: /\.png$/i },
    { mimeType: "image/webp", extension: /\.webp$/i },
];

export default function Profile() {
    const { updateUser } = useAuth();
    const [profile, setProfile] = useState(null);
    const [error, setError] = useState("");
    const [imageMessage, setImageMessage] = useState(null);
    const [selectedImage, setSelectedImage] = useState(null);
    const [previewUrl, setPreviewUrl] = useState("");
    const [imageLoadFailed, setImageLoadFailed] = useState(false);
    const [uploadingImage, setUploadingImage] = useState(false);
    const [deletingImage, setDeletingImage] = useState(false);
    const fileInputRef = useRef(null);
    const uploadInProgress = useRef(false);
    const deleteInProgress = useRef(false);

    useEffect(() => {
        if (!previewUrl) return undefined;
        return () => URL.revokeObjectURL(previewUrl);
    }, [previewUrl]);

    useEffect(() => {
        let active = true;
        getProfile().then((data) => {
            if (active) {
                setProfile(data.user);
            }
        })
            .catch((err) => { if (active) setError(err.response?.data?.message || "Could not load your profile."); });
        return () => { active = false; };
    }, []);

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
            setProfile((current) => ({ ...current, ...imageData }));
            updateUser(imageData);
            setSelectedImage(null);
            setPreviewUrl("");
            setImageLoadFailed(false);
            setImageMessage({ type: "success", text: response.message || "Profile image updated." });
        } catch (uploadError) {
            const data = uploadError.response?.data;
            const imageErrors = data?.errors?.profile_image;
            setImageMessage({
                type: "error",
                text: (Array.isArray(imageErrors) ? imageErrors[0] : imageErrors) ||
                    data?.message || uploadError.message || "Could not upload your profile image.",
            });
        } finally {
            uploadInProgress.current = false;
            setUploadingImage(false);
        }
    };

    const handleImageDelete = async () => {
        if (!profile?.profile_image || deleteInProgress.current) return;
        if (!window.confirm("Remove your profile image?")) return;

        deleteInProgress.current = true;
        setDeletingImage(true);
        setImageMessage(null);
        try {
            const response = await deleteProfileImage();
            const imageData = { profile_image: response.profile_image ?? null };
            setProfile((current) => ({ ...current, ...imageData }));
            updateUser(imageData);
            setSelectedImage(null);
            setPreviewUrl("");
            setImageLoadFailed(false);
            setImageMessage({ type: "success", text: response.message || "Profile image removed." });
        } catch (deleteError) {
            setImageMessage({
                type: "error",
                text: deleteError.response?.data?.message || "Could not remove your profile image.",
            });
        } finally {
            deleteInProgress.current = false;
            setDeletingImage(false);
        }
    };

    return <MainLayout><main className="account-page">
        <div className="account-heading"><div><p className="account-eyebrow">MY ACCOUNT</p><h1>Your profile</h1><p>View and manage your personal details.</p></div><Link className="account-button" to="/edit-profile">Edit profile</Link></div>
        {error && <p className="account-alert" role="alert">{error}</p>}
        {!profile && !error && <p>Loading your profile…</p>}
        {profile && <>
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
                    {imageMessage && (
                        <p className={imageMessage.type === "error" ? "account-alert" : "account-success"}
                            role={imageMessage.type === "error" ? "alert" : "status"}>
                            {imageMessage.text}
                        </p>
                    )}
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
                                onClick={handleImageDelete}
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
            <AccountSecuritySettings
                currentEmail={profile.email}
                onEmailChanged={(user) => setProfile((current) => ({ ...current, ...user }))}
            />
        </>}
    </main></MainLayout>;
}
