# CODEX-README.md
# IDL FURNITURE & DECOR – Project Development Guidelines

## 1. Project Overview

IDL Furniture & Decor is a single-vendor furniture and home decor e-commerce web application.

The project is developed using:

- Frontend: React + Vite
- Backend: Python + Django REST Framework (DRF)
- Database: PostgreSQL
- API Authentication: JWT (JSON Web Token)
- API Testing: Postman
- Frontend Routing: React Router
- Styling: Existing project CSS architecture

The application allows customers to browse furniture and decor products, manage their accounts, place orders, and manage their profiles.

Administrators will manage customers, products, categories, inventory, orders, offers, and business operations.

**Important:** This is an existing project with previously implemented features. Do not treat it as a new project.

---

## 2. Project Architecture

Project root:

`IDL-Furniture-Decor/`

Main directories:

- `backend/` – Django REST Framework backend.
- `frontend/` – React + Vite frontend.

Follow the actual existing directory structure and import conventions.

### Backend

The backend uses Django and Django REST Framework.

Existing backend responsibilities include:

- Customer authentication
- OTP verification
- Password management
- Customer profile management
- Address management
- API validation
- JWT authentication
- Authorization and permissions

Do not move existing Django apps, models, serializers, views, URLs, or other files into a different structure without my approval.

### Frontend

The frontend uses React and Vite.

Existing frontend implementation includes:

- Registration page
- Login page
- Temporary home page
- Reusable UI components
- Authentication-related services and API integration

Follow the existing frontend folder structure, component organization, routing, and CSS conventions.

Do not recreate existing pages or components unnecessarily.

---

## 3. Current Development Progress

This is an implementation snapshot, not a guarantee of correctness. Inspect current source and tests before relying on it. The approved policies in Section 12 supersede older status notes and any conflicting runtime behavior.

### 3.1 Current backend ownership

Installed Django business apps are `accounts`, `catalog`, and `common`; `config` is the Django project package and `devtools` contains developer utilities. The placeholder `addresses` and `profiles` apps were removed. Address, profile, and authentication functionality remains in `accounts`.

| App | Current responsibilities |
|---|---|
| `accounts` | Custom User, authentication, OTP/password/email security, Google identity verification/linking, customer profiles and image APIs, saved Address model/APIs, Admin customer management. |
| `catalog` | Product/category/product images and, in the current legacy implementation, cart, checkout/orders/status history, inventory, shipping configuration, payment attempts/events/refunds, Razorpay operations/webhooks, and customer refund requests. Wishlist ownership and its API have been extracted to `wishlist`. |
| `wishlist` | Wishlist and WishlistItem models, customer API, serializers, and tests. Wishlist items reference `accounts.User` and `catalog.Product`. Its genuine initial migration creates the existing `catalog_wishlist` and `catalog_wishlistitem` table names; `wishlist.0002` transfers legacy Wishlist content types in place, preserving their IDs and permission references. Wishlist migrations are irreversible to protect existing table data and content-type identity. |
| `common` | Shared technical infrastructure, including Cloudinary storage and API exception handling. Keep domain rules in domain apps. |
| `config` | Django settings, root URL routing, ASGI/WSGI, and isolated test settings. |

The target architecture separates business domains into purpose-specific apps (including orders, inventory, payments, returns, coupons, and wallet). Those apps are not all present yet. Do not silently create them or add new domain logic to `catalog` as a shortcut. When a task needs a missing app or schema, explain the architecture change and obtain approval before implementing it.

### 3.2 Current implementation snapshot

| Area | Current source status |
|---|---|
| Accounts | Customer authentication, OTP/password/email flows, Google sign-in/linking, profiles, image upload, saved addresses, and Admin customer APIs exist. Google account linking must remain explicit; matching email alone must never link accounts. |
| Storefront | React customer catalog, product detail, cart and wishlist flows exist. The current `HomePage.jsx` is only a title and welcome message; hero/banner management, room/category sections, featured-product sections, and homepage discount cards are not implemented. |
| Product discounts | Product pricing and Admin product create/edit/list APIs exist, but there is no `discount_percentage`, calculated discounted price, Admin discount control, or customer discount display. |
| Checkout and orders | Checkout, customer order APIs, snapshots, status history, COD and Razorpay payment-pending flows exist. The backend is authoritative for totals and shipping. |
| Inventory | Physical, reserved, quarantined and non-saleable buckets, available stock, movement ledger, locking services, and reservation expiry management command exist. The runtime still uses 15-minute online reservations, which conflicts with the latest approved policy below. |
| Shipping | Admin-managed configuration, customer read API, and order snapshots exist. Current source/migration seed is ₹50.00; approved policy is now ₹100.00. Runtime change is pending and the README does not change it. |
| Razorpay | Test Mode order/payment/webhook/refund-provider operations and Admin payment/reconciliation visibility exist. Do not infer Live Mode readiness or end-to-end readiness without checking configuration and verification. |
| Refund requests | `CustomerRefundRequest` and cancellation-related Admin review APIs exist. Current approval flow does not credit a wallet; a matching Admin refund-request UI is not implemented. |
| Coupons | Newly approved, but no coupon model, API, calculation, or UI currently exists. |
| Returns | The approved return rules are not fully implemented as a customer/Admin workflow. |
| Wallet | No wallet balance, transaction ledger, credit/debit service, customer wallet page, or checkout debit flow currently exists. |
| GST/invoices | Current order amounts are GST-inclusive snapshots. Approved jurisdictional GST breakdown/tax snapshots and invoice PDF workflow are not implemented. |

Do not assume a feature works because a route, model, management command, or test exists. Verify the relevant end-to-end behavior and report source inspection separately from tests actually executed.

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

## 12. Latest Approved Business Policies and Architecture

This section records the latest approved direction. It supersedes conflicting older policy or progress statements in this file. Approval of a policy is not evidence that it has been implemented. Keep the current implementation snapshot in Section 3 accurate and call out any policy/source mismatch before changing behavior.

### 12.1 Target domain architecture

The approved target backend app boundaries are:

| Domain | Target responsibility |
|---|---|
| `accounts` | Custom user, authentication, profile, Google identity/linking, and saved addresses. |
| `catalog` | Products, categories, and product images. |
| `wishlist` | Wishlist and wishlist items. |
| `orders` | Order and item snapshots, checkout orchestration, order status/history, and cancellation. |
| `inventory` | Product inventory buckets, reservations, append-only movements, and stock services. |
| `payments` | Payment attempts/events, Razorpay operations/webhooks, and provider reconciliation. |
| `returns` | Return requests/items, review, inspection, and approved-return processing. |
| `coupons` | Admin-managed coupons and validated discount application. |
| `wallet` | Non-withdrawable customer balances, immutable transaction ledger, and wallet payment allocation. |

`common` remains for shared technical infrastructure; `config` remains project configuration. Cart and several commerce domains remain in `catalog` (Section 3). Do not move or create apps as part of an unrelated task; follow an approved migration plan and preserve existing data, APIs, and history.

### 12.2 Pricing, GST, shipping, coupons, and invoices

- Product prices and shipping charges are GST-inclusive. Never add GST on top of those configured inclusive amounts.
- Approved GST rates: intra-state sales use 9% CGST + 9% SGST; inter-state sales use 18% IGST. Determine jurisdiction from authoritative business/customer address data and retain a per-item tax snapshot and breakdown on the order/invoice.
- Do not invent seller legal details, GST registration data, product tax classifications, tax rounding/allocation rules, or missing authoritative address data. Obtain those inputs and approval before implementing calculations.
- Shipping is a fixed per-order, Admin-configurable, GST-inclusive amount of ₹100. Do not add GST again, introduce location-based rates or free-shipping thresholds, or accept a client-supplied amount. Backend configuration is authoritative; each order snapshots the exact amount used. Existing source/migration seed remains ₹50 until separately changed and verified.
- Coupons are approved. Admin can create, view, activate, and deactivate percentage or fixed-amount coupons. A coupon is eligible only when the product subtotal is **greater than ₹5,000**. Apply the discount to eligible product subtotal, never shipping. Backend validates and computes discounts; customer may remove the coupon. No coupon model/calculation currently exists.
- Preserve Decimal arithmetic and define deterministic rounding before implementing tax/discount allocation. Do not trust frontend totals.
- Customer invoice PDFs are approved. Invoices must be generated from immutable order snapshots and include invoice identifier/date, seller legal details, customer/order details, item descriptions and quantities, inclusive prices, applicable GST split, shipping, coupon discount, payable amount, payment method/status, and the required legal fields. Missing legal details are a blocker to final invoice generation, not a reason to fabricate them.

### 12.3 Online payments and inventory reservation

- The earlier 15-minute reservation duration is revoked. No replacement duration has been approved. Do not describe 15 minutes as current policy, silently keep it as an approved default, disable expiry and risk indefinite holds, or invent a longer duration.
- Current code still creates 15-minute reservations and has an expiry management command; this is a known policy gap. Review checkout, payment retries/callbacks, expiry, cancellation, concurrency and late-capture handling together. Present the replacement reservation lifecycle for approval before changing it. `backend/docs/online-reservation-expiry.md` also documents periodic expiry scheduling and must be reviewed with that design so it does not imply the revoked duration is current policy.
- Razorpay Test Mode is the current provider mode. Keep credentials backend-only; amounts, currency, provider identifiers, verification, and payment state must be server-authoritative.
- Confirm online orders and commit reserved stock only after backend verification. Late or duplicate captures must never allocate unavailable stock; preserve audited compensation and reconciliation protections.
- Payment retries must honor reservation eligibility, provider-operation idempotency, and reconciliation state.

### 12.4 Cancellation, returns, and refunds

- Customer cancellation is allowed only before shipment/courier handoff. The reason is mandatory and must be one of: `Ordered by mistake`, `Found a better price`, `Delivery taking too long`, `No longer needed`, or `Other`. `Other` requires a separate non-empty explanation after trimming whitespace. Preserve the selected reason and explanation in the audit history.
- Admin cancellation before shipment also requires a reason. Do not allow ordinary cancellation after handoff.
- Returns are allowed within seven calendar days; delivery date is Day 0, and the deadline is 11:59:59 PM on Day 7 in `Asia/Kolkata`. Each returned item requires its own reason. Partial returns are supported. Admin reviews requests; rejection requires a reason. Only accepted quantities qualify for refund, and only accepted saleable quantities may be restored to saleable stock after required inspection. Do not invent unapproved pickup/disposition workflow.
- Approved eligible refunds are credited to the internal IDL wallet only after Admin approval. Rejection requires a reason. This policy applies to eligible Razorpay and COD refunds; do not automatically submit a Razorpay refund for a request handled by the wallet policy.
- Wallet is non-withdrawable and non-transferable, and can only be used for future IDL Furniture & Decor purchases. Every credit/debit must have an auditable ledger entry. Prevent duplicate approvals/credits and negative balances.
- Cancelled-order refunds: an eligible paid Razorpay cancellation creates one Admin-reviewed wallet-refund request. An uncollected COD cancellation creates no refund request. Collected COD orders are excluded from this cancelled-order workflow; preserve verified COD collection records. Never treat an unverified COD order as collected.
- Preserve the already completed historical ₹12,198 Razorpay refund and its payment history. Do not backfill, resubmit, convert it into wallet credit, or otherwise mutate it as part of the new wallet policy.
- Shipping refund rules: full original shipping amount for company/courier fault, pre-dispatch cancellation, or wrong/damaged products. No shipping refund for customer preference after dispatch. For partial returns, refund full original shipping only for company/courier fault; no shipping refund for customer preference. Never recalculate historical shipping from current configuration.

### 12.5 COD and wallet checkout

- COD limit is ₹10,000. Evaluate the limit against final payable after applying an optional wallet contribution and including GST-inclusive shipping. Reject ineligible COD server-side.
- COD order/payment and verified collection records remain separate. COD payment is not considered collected until authorized collection verification is recorded.
- Partial wallet payment is approved. Validate available balance and atomically debit it with order/payment handling. The remaining payable may use Razorpay or eligible COD; COD eligibility applies to the remaining amount. The wallet must never become negative.
- No wallet model, immutable wallet ledger, approval-credit service, customer wallet page, or checkout debit integration currently exists. Do not display a requested/approved refund as credited until the authoritative ledger transaction exists.

### 12.6 Accounts and Google identity

- Continue using the existing `accounts.User` and `accounts.Address`; do not duplicate them in new domain apps.
- Google sign-in/linking must preserve verified identity and existing provider/domain rules. Never automatically link an account solely because email values match. Linking requires an authenticated user and an explicit linking action.

### 12.7 Migration and implementation safeguards

- Use Django `DecimalField` for money, database constraints for enforceable invariants, and atomic transactions with stable row-lock order for concurrent financial/inventory work.
- Keep payment-provider network calls outside database transactions. Verify provider responses before recording completion. Use durable idempotency and reconciliation records; do not infer provider completion from submission acceptance.
- Preserve immutable order, address, contact, item, price, shipping, discount, tax, and invoice snapshots so changes to live accounts/products/configuration cannot rewrite history.
- Add migrations only for approved schema changes. Inspect dependencies, existing data and reverse behavior; never apply migrations to a database without explicit approval. Test PostgreSQL locking/concurrency using the project's disposable PostgreSQL test database; SQLite does not prove PostgreSQL concurrency correctness.
- Keep system services, configuration and secrets out of frontend bundles and responses. Never print secrets, signatures, raw payment payloads, or unnecessary personal data in diagnostics or logs.

### 12.8 Decisions and implementation gaps

The approved reservation duration/lifecycle replacement is unresolved; existing 15-minute runtime behavior is not compliant with the latest policy. The following approved features still need implementation: ₹100 shipping configuration update, coupon rules, wallet schema/ledger and approval-credit workflow, wallet checkout allocation, complete returns workflow, tax snapshots/calculation inputs and rounding policy, and invoice PDF/legal details. Treat missing tax classifications, seller legal data, or other authoritative calculation inputs as blockers requiring clarification. Do not silently decide these values or expand a task beyond its approved scope.
