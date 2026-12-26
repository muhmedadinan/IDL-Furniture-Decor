# Backend Domain App Mapping

The Django apps intentionally remain in their existing top-level folders so historical
migrations, table ownership, ContentTypes, foreign keys and import paths remain stable.

This is a responsibility map for the existing project:

| Target responsibility | Existing Django app |
| --- | --- |
| authentication, profiles, addresses | `accounts` |
| categories, products, store settings | `catalog` |
| wishlist | `wishlist` |
| cart | `cart` |
| checkout and checkout intents | `orders` |
| coupons | `coupons` |
| offers | `offers` |
| payments and Razorpay operations | `payments` |
| orders and order items | `orders` |
| inventory | `inventory` |
| returns and refund requests | `orders` |
| wallet | `wallet` |
| shared utilities | `common` |
| shared admin dashboard composition | `admin_dashboard` |

Moving these apps below `apps/` would change Django app names and migration dependencies.
That would require table-preserving migration work and does not improve runtime behavior,
so it is deferred rather than introducing schema churn.
