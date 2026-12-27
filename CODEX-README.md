# CODEX-README.md
# IDL FURNITURE & DECOR – Project Development Guidelines

## 1. Project Overview

IDL Furniture & Decor is a single-vendor furniture and home decor e-commerce web application.

The project is developed using:

- Frontend: React 19 + Vite
- Backend: Python + Django + Django REST Framework (DRF)
- Database: PostgreSQL
- API Authentication: JWT via SimpleJWT (with token blacklist support)
- Payment Provider: Razorpay Test Mode
- Media Storage: Cloudinary (`common.storage.CloudinaryImageStorage`)
- HTTP Client & Routing: Axios + React Router
- API Testing: Postman
- Styling: Existing project CSS architecture

The application allows customers to browse furniture and decor products, manage their accounts, carts, wishlists, wallets, orders, invoices, and returns.

Administrators manage customers, products, categories, inventory, orders, payments, coupons, offers, returns/refunds, store settings, and shipping configuration.

**Important:** This is an existing project with previously implemented features. Do not treat it as a new project. No production deployment is claimed by this document.

---

## 2. Project Architecture

Project root:

`IDL-Furniture-Decor/`

Main directories:

- `backend/` – Django REST Framework backend.
- `frontend/` – React + Vite frontend.

Follow the actual existing directory structure and import conventions.

### Backend

The backend uses Django and Django REST Framework, organized into 18 domain apps plus `common` and `config`.

- Domain apps live under `backend/apps/` (`auth`, `profile`, `addresses`, `category`, `products`, `cart`, `wishlist`, `inventory`, `orders`, `checkout`, `payments`, `wallet`, `coupons`, `offers`, `returns_refunds`, `invoices`, `dashboard`, `settings`).
- Shared constants and serializer validation helpers live under `backend/common/`.
- Project settings, root URL routing, and ASGI/WSGI live under `backend/config/`.

Do not move existing Django apps, models, serializers, views, URLs, or other files into a different structure without explicit approval.

### Frontend

The frontend uses React 19 and Vite with feature-based organization under `frontend/src/`.

- `features/` – Domain pages and components (auth, profile, addresses, products, cart, wishlist, checkout, orders, returns, wallet, coupons, offers, payments, inventory, dashboard, settings, storefront).
- `services/` – API client (`api.js`) and domain service modules.
- `components/` – Reusable UI components.
- `routes/` – Application routing and role-based route protection.

Follow the existing frontend folder structure, component organization, routing, and CSS conventions. Do not recreate existing pages or components unnecessarily.

---

## 3. Current Development Progress

This snapshot reflects the verified source code and completed backend reorganization (through local commit `f67ced6`). Always inspect current source and tests before making changes.

### 3.1 Current backend app ownership

All 18 local Django apps and 35 models reside in their intended domain apps. `common` holds shared technical helpers and constants, and `config` is the Django project package.

| App | Responsibility |
|---|---|
| `auth` | User authentication, custom `User` model, OTP verification, password reset, email change, Google sign-in/linking (`app_label = 'accounts'`). |
| `profile` | Customer profile APIs, profile image management, and Admin customer management routes. |
| `addresses` | Customer address model and APIs (`db_table = 'accounts_address'`). |
| `category` | Product categories model and APIs (`db_table = 'catalog_category'`). |
| `products` | `Product`, `ProductImage`, product pricing, image validation/Cloudinary storage, and product visibility helper (`app_label = 'catalog'`). |
| `cart` | `Cart` and `CartItem` management (`db_table = 'catalog_cart'`, `'catalog_cartitem'`). |
| `wishlist` | `Wishlist` and `WishlistItem` management (`db_table = 'catalog_wishlist'`, `'catalog_wishlistitem'`). |
| `inventory` | `InventoryMovement`, `InventoryReservation` (retained for historical compatibility), stock buckets, and inventory lifecycle services (`db_table = 'catalog_inventory*'`). |
| `orders` | `Order`, `OrderItem`, `OrderStatusHistory`, `CommerceConfiguration`, COD order/collection, pre-shipment cancellation, and shipping serializers/views/URLs/services (`db_table = 'catalog_order*'`, `'catalog_commerceconfiguration'`). |
| `checkout` | `CheckoutIntent`, `CheckoutIntentItem`, checkout orchestration, and read-only checkout-attempt recovery (`db_table = 'orders_checkoutintent*'`). |
| `payments` | `PaymentAttempt`, `PaymentEvent`, `PaymentProviderOperation`, `RazorpayWebhookEvent`, `Refund`, Razorpay verification/webhooks/refund ops, and `admin_urls.py` / `razorpay_urls.py` (`db_table = 'catalog_*'`). |
| `wallet` | `Wallet`, `WalletTransaction` ledger, `WalletHold`, and balance/hold/credit/debit services. |
| `coupons` | `Coupon` model, Admin CRUD, eligibility validation, and customer preview API. |
| `offers` | `Offer` model, product/category M2M eligibility, and best-offer resolution. |
| `returns_refunds` | `ReturnRequest`, `ReturnRequestItem`, `CustomerRefundRequest` (`db_table = 'catalog_customerrefundrequest'`), return eligibility, Admin review, and restock/Wallet credit processing. |
| `invoices` | `InvoiceSequence`, `OrderInvoice`, GST allocation, and invoice JSON/PDF generation. |
| `dashboard` | Admin dashboard aggregation API. |
| `settings` | `StoreConfiguration` singleton and seller/invoice settings APIs. |
| `common` | Shared technical infrastructure (`constants.py`, `serializers.py`, `money.py`, `storage.py`). |

**Intentional legacy compatibility conventions (preserved by design — do not rename):**

- `apps.auth` uses Django `app_label = 'accounts'` (required to avoid collision with `django.contrib.auth`).
- `apps.products` uses Django `app_label = 'catalog'` for legacy migration and table compatibility.
- 20 models intentionally preserve legacy physical database table names via `Meta.db_table` (including `orders.CommerceConfiguration` → `catalog_commerceconfiguration`, `addresses.Address` → `accounts_address`, `checkout.CheckoutIntent*` → `orders_checkoutintent*`, and `cart`/`wishlist`/`inventory`/`orders`/`payments`/`returns_refunds.CustomerRefundRequest` → `catalog_*`).
- Canonical shared modules:
  - `backend/common/constants.py` (`MAX_CART_ITEM_QUANTITY`)
  - `backend/common/serializers.py` (`reject_unknown_fields`)
  - `backend/apps/orders/constants.py` (`MAX_COD_ORDER_TOTAL`, `CUSTOMER_CANCELLATION_REASONS`)
  - `backend/apps/products/visibility.py` (`is_customer_visible_product`)
  - `backend/apps/orders/shipping_serializers.py`, `shipping_views.py`, `shipping_urls.py`, and shipping helpers in `apps/orders/services.py`
  - `backend/apps/payments/admin_urls.py` and `razorpay_urls.py`

### 3.2 Completed architecture reorganization & migration history

The backend ownership reorganization (Stages 1–5B) is complete and recorded in local commit `f67ced6`:

- Separated payment and shipping URL ownership (`payments/admin_urls.py`, `payments/razorpay_urls.py`, `orders/admin_urls.py`, `orders/shipping_urls.py`) while keeping all public API paths, converters, and URL names unchanged.
- Extracted shared constants (`common/constants.py`, `apps/orders/constants.py`) and `reject_unknown_fields` (`common/serializers.py`).
- Extracted shipping serializers, views, and helpers from `apps.products` into `apps.orders`.
- Transferred `CommerceConfiguration` model ownership from `catalog` to `orders` via state-only migrations preserving physical table `catalog_commerceconfiguration`, existing data, `ContentType` ID `27`, and its four `auth_permission` rows:
  - `orders.0008_commerceconfiguration`
  - `catalog.0020_transfer_commerce_configuration_state`
  - Both migrations are already applied on the development database; do not rerun them or alter historical migrations (e.g., `catalog.0011`, `catalog.0012`).
- Removed obsolete compatibility modules (`products/commerce_serializers.py`, `products/commerce_views.py`, `products/services.py`) and re-exports; zero `products → orders` non-test imports remain.
- Relocated `test_inventory_services.py` → `apps/inventory/tests/test_inventory_services.py` and `test_commerce_configuration.py` → `apps/orders/tests/test_commerce_configuration.py`.
- Extracted `is_customer_visible_product()` into `apps/products/visibility.py` (zero internal imports; imported by `cart/serializers.py` and `coupons/views.py`).

### 3.3 Current implementation snapshot

| Area | Current source status |
|---|---|
| Accounts, Profile & Addresses | Implemented: JWT/SimpleJWT auth, OTP/password/email flows, explicit Google sign-in/linking (never auto-links on email match alone), profiles, profile image uploads, saved addresses, and Admin customer APIs. |
| Storefront & Homepage | Catalog, product listing/detail, cart, wishlist, and storefront pages (including hero banner assets, About/Contact) exist. Verify each approved homepage requirement in Section 12.8 individually; do not assume planned ranking or merchandising sections are complete without inspecting current source. |
| Product Discounts & Offers | Implemented: `Product.discount_percentage`, `offers.Offer` with product/category M2M eligibility, non-stacking best-offer resolution after product discount, and Admin promotion management. |
| Coupons | Implemented: `coupons.Coupon`, Admin CRUD, preview API, strict `> ₹5,000` fixed `₹300` coupon, `₹10,000–₹15,000` inclusive `10%` coupon, no stacking, post-offer product subtotal excluding shipping. |
| Checkout & Orders | Implemented: `CheckoutIntent` for online Razorpay/Wallet checkout (no Order or stock reservation before verified payment), read-only checkout-attempt recovery endpoint, separate COD checkout, immutable snapshots, and status history. |
| Inventory | Implemented: physical, quarantined, and non-saleable buckets, available stock, append-only movement ledger, and locking services. Legacy 15-minute online reservations were removed (`inventory.0002`, `catalog.0018`). |
| Shipping | Implemented in `orders` (`CommerceConfiguration`, table `catalog_commerceconfiguration`, Admin & customer APIs, order snapshots). Model default seed is `₹50.00`; current development DB row (`id=1`) is `₹200.00` (preserved verbatim across Stage 4). |
| Razorpay | Implemented in **Test Mode**: order/payment verification, webhook handling, provider-operation idempotency, late-capture recovery command, and Admin payment/reconciliation views. Live Mode is not configured or claimed. |
| Wallet | Implemented: `Wallet`, immutable `WalletTransaction` ledger, `WalletHold`, credit/debit/hold/release/consume services, automatic credits for eligible stock-shortage/late-capture/pre-shipment cancellation cases, and customer read APIs. Non-withdrawable; no withdrawal/bank-transfer APIs exist. |
| Cancellation & Returns | Implemented: pre-shipment customer cancellation (within 7 calendar days of placement, mandatory reason, auto Wallet credit for eligible paid cancellations) and post-delivery returns (`ReturnRequest`, 7 calendar days in `Asia/Kolkata`, Day 0 = delivery date, partial quantities, Admin review, saleable restock, Wallet credit). |
| GST & Invoices | Implemented: `InvoiceSequence`, `OrderInvoice`, GST-inclusive product pricing (no double GST), shipping excluded from GST, and JSON/PDF generation from immutable order snapshots. |
| Admin & Settings | Implemented: Admin APIs for dashboard, products, categories, inventory, orders, payments/COD collection, coupons, offers, returns/refunds, and `settings.StoreConfiguration`. Do not assume every future settings request is implemented without checking `apps/settings/`. |

### 3.4 Verified development & testing status

Latest verified results prior to this documentation update:

- **Stage 8 focused regression testing:** **365 passed, 0 failed, 0 skipped** across 22 focused backend modules (temporary PostgreSQL test DB created and destroyed cleanly).
- **Stage 5A / 5B focused tests:** **153 passed** (`test_catalog`, `cart.tests`) and **52 passed** (`test_inventory_services`, `test_commerce_configuration`, `cart.tests`, `test_preview_api`).
- **Django checks:** `manage.py check` passed (`0` issues); `manage.py makemigrations --check --dry-run` reported `No changes detected`.
- **Stage 4G / 4H migration & data preservation:** `orders.0008_commerceconfiguration` and `catalog.0020_transfer_commerce_configuration_state` applied cleanly on `idl_furniture_decor`; `catalog_commerceconfiguration` row (`id=1`, `₹200.00`), `ContentType` ID `27`, and all 4 permissions preserved.
- **Stage 6–9 audits:** architecture, URL ownership, import/cycle, cumulative diff, and commit-readiness reviews completed with zero Critical/High/Medium findings.
- **Latest local commit:** `f67ced6` — `refactor(backend): complete app and shipping ownership reorganization` *(local commit on `feature/admin-user-main`; **not pushed**, **not deployed**, and **not merged**).*

Do not assume a feature is production-ready because a model, route, or test exists. Verify end-to-end behavior in the target environment and report source inspection separately from tests actually executed.

---

## 4. Coding Standards

Always follow the existing project's coding architecture and conventions.

### General Rules

- Inspect existing code before making changes.
- Match the coding style of nearby files.
- Maintain consistent indentation, spacing, formatting, and naming.
- Follow existing naming conventions.
- Reuse existing utilities and reusable components.
- Avoid duplicate logic.
- Avoid unnecessary abstractions.
- Avoid unnecessary refactoring.
- Preserve existing formatter and lint configurations.
- Do not reformat unrelated files.
- Keep changes limited to the requested task.

### Backend Standards

Follow existing Django and DRF conventions.

- Use serializers for request validation and data serialization.
- Keep business logic organized according to existing architecture.
- Use appropriate authentication and permission classes.
- Use consistent API response structures.
- Handle validation errors properly.
- Use appropriate HTTP status codes.
- Prevent unauthorized access to protected resources.
- Avoid exposing sensitive user information.
- Follow existing model and database conventions.
- Use transactions where multiple related database operations require atomicity.
- Avoid unnecessary database queries.
- Prevent cross-user access to customer-owned resources.

### Frontend Standards

Follow existing React architecture.

- Use functional components and existing React patterns.
- Reuse existing components.
- Separate API communication from UI components according to existing conventions.
- Follow existing authentication state management.
- Maintain existing route protection.
- Handle API loading, success, and error states.
- Validate forms appropriately.
- Avoid unnecessary useEffect hooks.
- Avoid duplicate API requests.
- Maintain responsive layouts.
- Follow existing CSS organization.

---

## 5. Frontend UI and Design Standards

IDL Furniture & Decor must maintain its existing visual identity.

- Preserve the existing Figma-inspired design.
- Maintain the existing color palette and theme.
- Reuse existing CSS variables.
- Reuse existing buttons, inputs, layouts, and UI components.
- Maintain consistent typography.
- Maintain consistent spacing and alignment.
- Ensure responsive behavior across desktop, tablet, and mobile.
- Maintain consistent navigation and page layouts.
- Avoid introducing a completely different design system.

Do not redesign existing pages unless explicitly requested.

When implementing a new page, inspect related existing pages and reuse their design patterns.

---

## 6. Security Standards

Security is an important requirement throughout the project.

Whenever working on existing or new functionality, inspect relevant security concerns.

### Authentication and Authorization

- Verify JWT authentication correctly.
- Protect customer-specific endpoints.
- Protect admin-only endpoints.
- Prevent customers from accessing admin functionality.
- Prevent unauthorized access to another customer's data.
- Handle expired and invalid tokens correctly.
- Avoid storing sensitive credentials unnecessarily.
- Follow existing secure token handling practices.

### OTP Security

Review the following areas:

- OTP expiry.
- OTP attempt limits.
- OTP resend limits.
- Rate limiting.
- OTP verification logic.
- OTP purpose validation.
- Secure OTP storage.
- OTP invalidation after successful verification.
- Prevention of OTP reuse.
- Prevention of account enumeration where applicable.

Do not assume these protections are complete just because the OTP APIs work.

### Password Security

- Use Django's password hashing mechanisms.
- Apply password validation.
- Prevent unauthorized password changes.
- Verify the existing authentication flow before modifying it.
- Avoid exposing passwords or sensitive authentication information.

### File Upload Security

For profile image uploads:

- Validate actual file content, not just file extensions.
- Validate MIME type and image format.
- Apply appropriate file-size limits.
- Prevent unsafe file uploads.
- Avoid trusting client-provided filenames.
- Handle old image deletion safely.
- Preserve the existing production-level image validation implementation.

### API and Database Security

- Prevent SQL injection.
- Validate all user inputs.
- Apply appropriate object-level permissions.
- Prevent mass assignment vulnerabilities.
- Avoid exposing internal error details.
- Protect sensitive environment variables.
- Use secure database operations.
- Avoid leaking secrets in API responses or logs.

**Important:** Do not weaken existing security protections when fixing unrelated functionality.

---

## 7. Database and API Standards

Preserve the existing database architecture.

- Inspect existing models and migrations before modifying them.
- Avoid unnecessary model changes.
- Avoid unnecessary database migrations.
- Do not delete existing database records.
- Do not change relationships without approval.
- Maintain referential integrity.
- Use appropriate indexes and constraints when necessary.
- Maintain existing API endpoint behavior unless a change is required and approved.

### API Development

Follow existing API conventions.

Maintain consistency in:

- Endpoint naming.
- HTTP methods.
- Request body structures.
- Response structures.
- Status codes.
- Validation messages.
- Authentication requirements.
- Permission handling.

Test API behavior using Postman where appropriate.

Do not change a working API response format without understanding its frontend and other client dependencies.

---

## 8. Development Workflow – Mandatory

Follow this workflow for every implementation task.

### Step 1: Understand the Existing Project

Before writing or modifying code:

1. Inspect the relevant project directories.
2. Identify the relevant files.
3. Read the existing implementation.
4. Understand how related components and APIs work.
5. Identify existing reusable functions and components.
6. Check imports and dependencies.
7. Understand the current implementation status.

Never assume that a file or feature is missing without checking.

### Step 2: Identify Previous Implementation

Determine:

- What has already been implemented?
- What is currently working?
- What is partially implemented?
- What is incomplete?
- Where did the previous implementation stop?
- Are there existing bugs or security issues?

Preserve all working functionality.

Do not duplicate previous implementations.

### Step 3: Analyze Before Changing

Before implementing a requested task:

1. Explain the current implementation.
2. Identify the exact issue or missing functionality.
3. Identify the files that need modification.
4. Explain the proposed changes.
5. Mention possible effects on existing functionality.
6. Identify any security or compatibility concerns.

If significant architectural changes are necessary, ask for my approval first.

### Step 4: Wait for Approval

Do not start significant implementation before receiving my approval.

When presenting a plan, wait for my confirmation.

For small, clearly scoped corrections, follow the requested task while preserving the existing architecture.

### Step 5: Implement Incrementally

After approval:

- Implement only the requested functionality.
- Modify existing files where appropriate.
- Reuse existing code.
- Preserve previous working implementations.
- Avoid unnecessary new files.
- Avoid duplicate components and APIs.
- Avoid unrelated changes.
- Do not silently replace existing implementations.
- Do not make unnecessary environment or Git changes.

If an existing implementation must be replaced, explain why and preserve unrelated functionality.

### Step 6: Test and Validate

After implementation, run relevant checks.

**Backend changes:**
- Django system checks.
- Relevant Django tests.
- Serializer validation.
- API endpoint testing.
- Authentication and permission testing.
- Security-related validation.

**Frontend changes:**
- Frontend lint checks, if configured.
- React component validation.
- API integration checks.
- Responsive UI checks where appropriate.
- Production frontend build.

Do not claim a test passed unless it was actually executed successfully.

If a test cannot be executed, clearly report that limitation.

### Step 7: Report All Changes

After every implementation, provide a clear development report.

Use the following format:

**Implementation Summary**

1. Requested feature or issue.
2. What was implemented or corrected.
3. How the implementation works.

**Modified Files**

| File | Change | Reason |
|---|---|---|
| Actual file path | Description of modification | Reason for change |

**Testing Results**

| Test | Result |
|---|---|
| Relevant validation | Actual result |
| Backend/frontend checks | Actual result |
| Build or API testing | Actual result |

**Security Review**
- Security issues identified.
- Security corrections implemented.
- Remaining concerns.

**Remaining Work**
- Incomplete functionality.
- Known issues.
- Next recommended step.

Clearly distinguish between completed, partially completed, and untested work.

---

## 9. Strict Rules for AI Coding Assistants

These rules must always be followed.

1. Treat this as an existing project, not a new project.
2. Read the actual project files before making assumptions.
3. Identify exactly where the previous implementation stopped.
4. Preserve existing architecture and working functionality.
5. Never overwrite existing code unnecessarily.
6. Never duplicate previously implemented features.
7. Never reorganize the project structure without approval.
8. Never refactor unrelated code.
9. Never change database architecture unnecessarily.
10. Never remove existing functionality without approval.
11. Never introduce unnecessary dependencies.
12. Never modify environment configuration or Git-related files unnecessarily.
13. Never expose credentials, secrets, tokens, or sensitive data.
14. Review security issues whenever relevant.
15. Follow the existing frontend design system.
16. Follow existing backend and frontend coding conventions.
17. Ask before significant architectural changes.
18. Continue only with the remaining work after my approval.
19. Report every file modified and every important change.
20. Never claim successful implementation or testing without verification.

---

## 10. Codex Working Instructions

When I provide a development task, use the following process:

**First:** Inspect the existing implementation.

**Second:** Identify the previous implementation and current progress.

**Third:** Find the actual issue or missing functionality.

**Fourth:** Explain the proposed solution and affected files.

**Fifth:** Wait for approval when significant changes are required.

**Sixth:** Implement only the approved changes.

**Seventh:** Run relevant checks and tests.

**Finally:** Provide a complete implementation report.

### Most Important Instruction

Do not start coding blindly.

Understand the existing project, preserve previous work, identify the exact stopping point, and continue from there.

**Your responsibility is to improve and complete the existing IDL Furniture & Decor project, not reorganize or rebuild it.**

---

## 11. Project-Specific Instructions

Additional requirements, implementation progress, API documentation, Figma designs, and feature specifications will be provided separately when necessary.

When additional instructions are provided:

- Follow the latest task-specific requirements.
- Keep this document's coding and preservation standards.
- Check existing implementation before making changes.
- Do not assume a feature is incomplete merely because it appears in the roadmap.
- Ask questions if an important requirement is unclear.

**Final Development Principle:**

Inspect → Understand → Identify → Plan → Get Approval → Implement → Test → Report.

Always preserve existing work and implement only what is necessary.

---

## 12. Latest Approved Business Policies, Architecture & Open Decisions

This section records the verified implemented rules alongside remaining approved requirements and open decisions. Clearly distinguish **implemented** behavior from **planned or unresolved** decisions.

### 12.1 Verified backend domain architecture

All 18 local apps (`auth`, `profile`, `addresses`, `category`, `products`, `cart`, `wishlist`, `inventory`, `orders`, `checkout`, `payments`, `wallet`, `coupons`, `offers`, `returns_refunds`, `invoices`, `dashboard`, `settings`) plus `common` and `config` match Section 3.1.

- Legacy Django `app_label`s (`accounts`, `catalog`) and legacy physical `db_table` names (20 models, including `catalog_commerceconfiguration`, `accounts_address`, and `orders_checkoutintent*`) are **intentionally preserved** to protect migrations, foreign keys, `ContentType` IDs, and historical data. Do not treat them as pending rename work.
- Do not create/move apps, alter historical migrations, or change table mappings without explicit approval.

### 12.2 Pricing, GST, offers, coupons, shipping, and invoices

- **Calculation order (server-authoritative, `Decimal` with `ROUND_HALF_EVEN`):**
  1. Product discounts (`Product.discount_percentage`).
  2. Best eligible active Offer (offers do not stack; applied after product discount).
  3. Coupon discount (applied to post-offer discounted product subtotal, never shipping; no stacking).
  4. Shipping (fixed per-order, Admin-configurable, GST-inclusive; no additional GST).
  5. Wallet contribution (optional; validated against available balance excluding active holds).
  6. Final payable amount.
- **GST:** Product prices are GST-inclusive. Intra-state sales use 9% CGST + 9% SGST; inter-state sales use 18% IGST. Shipping does not receive additional GST. Never introduce double GST.
- **Coupons (`apps.coupons`):**
  - ₹300 fixed coupon is eligible only when the post-offer discounted product subtotal is **strictly greater than ₹5,000** (`subtotal <= Decimal('5000.00')` is rejected).
  - 10% percentage coupon is eligible for discounted product subtotals from **₹10,000 through ₹15,000** inclusive.
  - Coupons cannot be stacked, exclude shipping, and use `ROUND_HALF_EVEN` rounding.
- **Shipping (`apps.orders.models.CommerceConfiguration`):**
  - Owned by `orders`; physical table remains `catalog_commerceconfiguration`.
  - Backend configuration is authoritative and snapshotted on each order/intent. Model/migration seed default is `₹50.00`; the live development DB row (`id=1`) is `₹200.00` (preserved verbatim).
  - Note: an earlier policy note referenced `₹100.00` as a target value; always treat the live Admin-configured database value as authoritative and verify before changing configuration.
- **Invoices (`apps.invoices`):** `InvoiceSequence` and `OrderInvoice` generate JSON/PDF invoices from immutable order and seller (`settings.StoreConfiguration`) snapshots. Never fabricate missing seller legal/GST details.

### 12.3 Online Razorpay / Wallet checkout lifecycle

- **No 15-minute reservation or automatic timer expiry:** Legacy 15-minute online reservations were removed. `CheckoutIntent` expires **only** on an explicit customer cancellation action (`Back to Checkout`), never on a timer.
- **Before verified online payment:**
  - `CheckoutIntent` is created to snapshot prices, discounts, coupon, shipping, and tender allocation.
  - **No `Order` is created** and **no inventory is reserved**.
  - Failed or abandoned payment leaves cart and stock unchanged.
  - Explicit cancellation via `Back to Checkout` expires the intent and releases any active `WalletHold`.
- **After verified capture:**
  - Server verifies Razorpay signatures, webhook/event payloads, amounts, currency, and durable idempotency records outside database locks.
  - Inventory is checked and committed atomically when fulfilling the intent.
  - If stock is unavailable after successful capture, **no `Order` is created** and the captured amount is automatically credited to the customer's `Wallet`.
  - Read-only checkout-attempt recovery (`GET /api/orders/checkout-attempts/<uuid:idempotency_key>/`) inspects outcome evidence safely without mutating records or creating duplicate intents.
- **Razorpay Test Mode** is the active provider mode. Credentials remain backend-only.

### 12.4 COD checkout and collection

- COD follows a separate checkout path (`apps.orders.services.create_cod_order_with_items`).
- `Order` creation and inventory commitment happen at checkout.
- The **₹10,000 COD limit** (`apps.orders.constants.MAX_COD_ORDER_TOTAL`) is evaluated against final payable after applying any Wallet contribution and including shipping.
- COD payment remains `PENDING` until an active, unblocked Admin records verified collection via `Order.record_cod_collection(actor=..., idempotency_key=...)` with full audit and idempotency protection. Never treat an unverified COD order as collected.

### 12.5 Wallet functionality (`apps.wallet`)

- Separate non-withdrawable, non-transferable customer Wallet app (`Wallet`, immutable `WalletTransaction` ledger, `WalletHold`).
- Supports `credit`, `debit`, `hold`, `release`, and `consume` operations; available balance subtracts active `WalletHold` rows.
- Ledger `Reason` types include: `stock_shortage_auto_refund`, `expired_intent_late_capture`, `additional_capture_auto_refund`, `pre_shipment_cancellation_auto_refund`, `admin_approved_refund`, and `checkout_wallet_debit`.
- Customer read APIs expose wallet summary and paginated transaction history.
- **No withdrawal, bank transfer, or payout APIs exist.** Never allow negative balances or duplicate credits/debits.

### 12.6 Cancellation and returns / refunds

Keep these two policies strictly distinct:

- **Pre-shipment customer cancellation:**
  - Allowed only before shipment/courier handoff and within **7 calendar days of order placement**.
  - Requires a mandatory reason from `CUSTOMER_CANCELLATION_REASONS` (`Ordered by mistake`, `Found a better price`, `Delivery taking too long`, `No longer needed`, `Other`); `Other` requires a non-empty explanation.
  - Eligible paid cancellations automatically credit the customer's Wallet (`pre_shipment_cancellation_auto_refund`). Uncollected COD cancellations create no refund credit.
- **Post-delivery returns & refunds (`apps.returns_refunds`):**
  - Return eligibility is **7 calendar days from delivery** in `Asia/Kolkata`: delivery date is **Day 0**, deadline is **23:59:59.999999 on Day 7 IST**.
  - One return request per order; partial item quantities are supported; each returned item requires its own reason.
  - Admin reviews return requests (rejection requires a reason).
  - Approved eligible refunds are credited to the internal **IDL Wallet** (`admin_approved_refund`). **No automatic Razorpay provider refund is submitted** by the return workflow.
  - Only accepted **saleable** returned items are restored to saleable stock after inspection.
  - Preserve historical completed Razorpay refunds (including the completed ₹12,198 refund and its payment history); do not backfill or convert them to Wallet credit.
- **Shipping refund policy:** Full original shipping for company/courier fault, pre-dispatch cancellation, or wrong/damaged products; no shipping refund for customer preference after dispatch. Never recalculate historical shipping from current configuration.

### 12.7 Accounts, Google identity, Admin & store settings

- Use existing `accounts.User` and `addresses.Address`; do not duplicate them.
- Google sign-in/linking must preserve verified identity; never auto-link accounts solely on matching email.
- Admin manages products, categories, inventory, orders, payments/COD collection, coupons, offers, returns/refunds, dashboard analytics, and `settings.StoreConfiguration`. Do not assume requested settings features beyond the implemented `StoreConfiguration` fields exist without inspecting `apps/settings/models.py`.

### 12.8 Preserved homepage & storefront requirements and unresolved decisions

The following previously approved **homepage and storefront requirements** remain preserved (clearly verify each against current frontend/backend source before claiming full completion):

- Editable Cloudinary hero banner.
- Four room sections.
- Featured products.
- Best Sellers, New Arrivals, and Special Deals sections.
- Product-card pricing and discount display.
- Admin-managed discounts.
- GST-consistent pricing.
- Cart, checkout, order, and invoice pricing consistency.

**Unresolved / open decisions (do not silently invent answers):**

- **Best Sellers ranking:** Exact ranking formula/window remains an open product decision.
- **Coupon / discount stacking edge cases:** Current implemented rules apply product discount → best single active offer → single coupon (no offer stacking, no coupon stacking); confirm before changing any interaction between product discounts, offers, and coupons.
- **Production / Live Mode readiness:** Razorpay remains strictly in Test Mode; do not enable Live Mode or assume production deployment configuration is finalized without explicit approval.
- **Missing legal/tax inputs:** Never invent missing seller legal details, GSTIN, or tax classifications for invoice generation.

### 12.9 Migration and implementation safeguards

- Use Django `DecimalField` for money, database constraints for enforceable invariants, and atomic transactions with deterministic row-lock ordering.
- Keep payment-provider network calls outside database transactions; verify provider responses and enforce durable idempotency.
- Preserve immutable order, address, contact, item, price, shipping, discount, tax, and invoice snapshots.
- Never apply migrations without explicit approval, never rewrite historical migrations, and test PostgreSQL locking/concurrency against Django's disposable PostgreSQL test database.
- Keep secrets, tokens, raw payment payloads, and `.env` contents out of frontend bundles, logs, and reports.
