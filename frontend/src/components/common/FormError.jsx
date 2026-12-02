import { AlertCircle } from "lucide-react";
import "./FormError.css";

function FormError({ message }) {
  if (!message) {
    return null;
  }

  return (
    <div className="form-error" role="alert">
      <AlertCircle size={18} />
      <span>{message}</span>
    </div>
  );
}

export default FormError;