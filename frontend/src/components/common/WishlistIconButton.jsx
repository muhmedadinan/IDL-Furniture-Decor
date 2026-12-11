import { Heart } from "lucide-react";

function WishlistIconButton({ isSaved, disabled = false, busy = false, onClick, className }) {
    const label = isSaved ? "Remove from wishlist" : "Add to wishlist";

    return (
        <button
            className={className}
            type="button"
            onClick={onClick}
            disabled={disabled}
            aria-label={label}
            title={label}
            aria-pressed={Boolean(isSaved)}
            aria-busy={Boolean(busy)}
        >
            <Heart aria-hidden="true" fill={isSaved ? "currentColor" : "none"} />
        </button>
    );
}

export default WishlistIconButton;
