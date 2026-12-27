import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import "./PasswordField.css";

function PasswordField({
  label,
  labelAction = null,
  name,
  placeholder = "Enter your password",
  value,
  onChange,
  error,
  required = false,
  disabled = false,
  autoComplete = "current-password",
}) {
  const [showPassword, setShowPassword] = useState(false);

  return (
    <div className="input-group">
      <div className={labelAction ? "input-label-row" : undefined}>
        <label htmlFor={name} className="input-label">
          {label}
          {required && <span className="required-mark"> *</span>}
        </label>
        {labelAction}
      </div>

      <div className="password-input-wrapper">
        <input
          id={name}
          name={name}
          type={showPassword ? "text" : "password"}
          placeholder={placeholder}
          value={value}
          onChange={onChange}
          disabled={disabled}
          autoComplete={autoComplete}
          className={`form-input ${error ? "input-error" : ""}`}
          required={required}
        />

        <button
          type="button"
          className="password-toggle"
          onClick={() => setShowPassword((prev) => !prev)}
          disabled={disabled}
          aria-label={showPassword ? "Hide password" : "Show password"}
          aria-pressed={showPassword}
        >
          {showPassword ? (
            <EyeOff size={20} />
          ) : (
            <Eye size={20} />
          )}
        </button>
      </div>

      {error && <p className="error-message">{error}</p>}
    </div>
  );
}

export default PasswordField;