import "./LoadingSpinner.css";

function LoadingSpinner({
  size = "medium",
  message = "",
  fullScreen = false,
}) {
  return (
    <div
      className={`loading-container ${fullScreen ? "loading-fullscreen" : ""}`}
      role="status"
      aria-live="polite"
    >
      <div className={`loading-spinner spinner-${size}`} />

      {message && (
        <p className="loading-message">{message}</p>
      )}

      <span className="sr-only">Loading...</span>
    </div>
  );
}

export default LoadingSpinner;