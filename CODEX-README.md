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

Always consider the following implementation status before starting a task.

### 3.1 Customer Authentication – Backend

| Feature | Status |
|---|---|
| Customer registration | Completed |
| Email OTP verification | Completed |
| Resend registration OTP | Completed |
| Customer login with JWT | Completed |
| Forgot password | Completed |
| Password reset OTP verification | Completed |
| Reset password | Completed |
| Change password | Completed |
| Email change with OTP | Completed |
| OTP rate limiting | Review required |
| OTP attempt protection | Review required |

### 3.2 Customer Profile Management – Backend

| Feature | Status |
|---|---|
| View customer profile | Completed |
| Edit customer profile | Completed |
| Upload profile image | Completed |
| Production-level image validation | Completed |
| Automatically delete old profile image | Completed |
| Remove profile image | Completed |
| Add customer address | Completed |
| View customer addresses | Completed |
| Edit customer address | Completed |
| Delete customer address | Completed |
| Set default address | Completed |

These features have already been implemented and tested through Postman.

**Important:** Do not recreate these APIs or replace their implementation without first inspecting the existing code and identifying a genuine issue.

If improvements or security corrections are necessary, explain the issue and propose the smallest appropriate change.

### 3.3 Frontend Progress

| Feature | Status |
|---|---|
| React + Vite setup | Completed |
| Registration page | Implemented |
| Login page | Implemented |
| Temporary home page | Implemented |
| Reusable frontend components | Partially implemented |
| Authentication API integration | In progress |
| OTP verification UI | Pending |
| Forgot password UI | Pending |
| Password reset UI | Pending |
| Customer profile UI | Pending |
| Address management UI | Pending |
| Remaining customer pages | Pending |

Do not assume that a feature is fully functional merely because its page or component exists.

Inspect the actual implementation and verify its functionality before reporting its status.

### 3.4 Remaining Development Areas

The following are planned development areas. Check the actual project before treating any of them as implemented or missing.

**Customer-side development**
- Complete authentication frontend.
- OTP verification and resend functionality.
- Forgot password and password reset.
- Customer profile management.
- Profile image management.
- Address management.
- Home page and navigation.
- Product listing and product details.
- Product categories.
- Search and filtering.
- Cart and wishlist.
- Checkout and order management.
- Order history and tracking.
- Additional customer-facing functionality.

**Admin-side development**
- Admin authentication.
- Protected admin routes.
- Admin dashboard.
- Customer management.
- Customer listing and search.
- Backend pagination.
- Sorting customers by registration date.
- Block and unblock customers with confirmation.
- Product management (add, edit, delete, view).
- Category management.
- Inventory management.
- Order management.
- Offers and coupon management.
- Expense management.
- Monthly expense dashboard.
- Additional administrative functionality.

This is a development roadmap, not permission to implement every feature at once.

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
