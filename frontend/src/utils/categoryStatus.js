export function getCategoryStatusChange(isActive, name = "this category") {
    const active = Boolean(isActive);
    return {
        action: active ? "deactivate" : "activate",
        nextIsActive: !active,
        title: `${active ? "Deactivate" : "Activate"} Category?`,
        confirmation: active
            ? `Deactivate “${name}”? Its products will remain unchanged but will no longer be visible to customers while this category is inactive.`
            : `Activate “${name}”? Eligible products in this category can become visible to customers again.`,
        success: `Category ${active ? "deactivated" : "activated"} successfully.`,
    };
}
