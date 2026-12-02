import "./Button.css";

function Button({
  children,
  type = "button",
  variant = "primary",
  disabled = false,
  loading = false,
  onClick,
  fullWidth = false,
  className = "",
}) {
  return (
    <button
      type={type}
      className={`custom-button button-${variant} ${
        fullWidth ? "button-full-width" : ""
      } ${className}`}
      disabled={disabled || loading}
      onClick={onClick}
    >
      {loading ? "Please wait..." : children}
    </button>
  );
}

export default Button;