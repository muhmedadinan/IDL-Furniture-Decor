import "./InputField.css";

function InputField({
  label,
  name,
  type = "text",
  placeholder = "",
  value,
  onChange,
  error,
  required = false,
  disabled = false,
  autoComplete,
}) {
  return (
    <div className="input-field-group">
      {label && (
        <label htmlFor={name} className="input-field-label">
          {label}
          {required && <span className="required-mark"> *</span>}
        </label>
      )}

      <input
        id={name}
        name={name}
        type={type}
        placeholder={placeholder}
        value={value}
        onChange={onChange}
        required={required}
        disabled={disabled}
        autoComplete={autoComplete}
        className={`input-field ${error ? "input-field-error" : ""}`}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${name}-error` : undefined}
      />

      {error && (
        <p id={`${name}-error`} className="input-error-message">
          {error}
        </p>
      )}
    </div>
  );
}

export default InputField;