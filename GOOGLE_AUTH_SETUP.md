# Google Identity Services setup

Google sign-in uses a Google Cloud **Web application OAuth Client ID**. The same client ID belongs in `VITE_GOOGLE_CLIENT_ID` in the frontend environment and `GOOGLE_OAUTH_CLIENT_ID` in `backend/.env`. The ID is public configuration; do not add a client secret to the frontend.

1. Create or select a Google Cloud project.
2. Configure OAuth branding and the consent screen. Add the application's authorized domain and accurate support/contact details.
3. Create an OAuth client with application type **Web application**.
4. Add the local Authorized JavaScript origins `http://localhost:5173` and `http://127.0.0.1:5173` (the Vite development server's standard port in this project).
5. Once deployment domains are selected, add their exact HTTPS origins and authorized domains. No production domain is assumed here.
6. Put the Web Client ID in the two environment variables described above. Use placeholders from `frontend/.env.example` and `backend/.env.example` as templates; keep actual environment files untracked.
7. Install the backend requirements and apply the accounts migration through the project's normal deployment workflow.

The frontend sends only the Google Identity Services ID-token credential to `/api/accounts/google-auth/` or the authenticated `/api/accounts/google-link/` endpoint. The backend verifies the signature, issuer, expiration, and audience before using identity claims. Google authentication is customer-only; Admin Login remains password-based.
