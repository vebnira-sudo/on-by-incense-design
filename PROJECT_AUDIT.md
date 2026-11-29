# Furniture Business Platform Audit

Audit date: 2026-11-29. This is a code, isolated-test, and local PostgreSQL audit. PostgreSQL connectivity and schema revision 0005_delivery_tracking were verified; existing counts were 3 customers, 11 quotations, and 3 orders. The admin UI was not exercised in a browser during this pass.

## Feature inventory

| Area | Status | What the project currently does / verified gap |
|---|---|---|
| Public storefront and pages | WORKING | Home, shop, product, about, contact, cart, checkout, and confirmation pages use the FastAPI-served static site and shared JS/CSS. Product and settings data are loaded from APIs. |
| PostgreSQL configuration | PARTIALLY WORKING | Root-based `.env` loading, Psycopg 3, SQLAlchemy sessions, health diagnostics, and Alembic are present. Business API tests use isolated SQLite; live PostgreSQL connectivity and current schema revision were not verified in this audit. |
| Product and category management | WORKING | Admin CRUD, category associations, descriptions, dimensions/materials, prices, image references, active state, basic stock/availability, and product paging/filtering are connected to SQLAlchemy in PostgreSQL mode. Product deletion archives records. |
| Product variants | MISSING | Options can be captured in checkout order snapshots, but there is no first-class variant/finish/size inventory model. Keep optional until the actual catalog needs variant-level pricing or stock. |
| Product images | PARTIALLY WORKING | Uploads enforce size, allowed extension/MIME and file signatures; names are generated and references are stored. Images live on local/persistent volume storage, not object storage. |
| Customer records and profiles | WORKING | A single Add Customer form, normalized-phone duplicate detection, editing, search, pagination, quotation/order counts, restorable soft archive, and profiles with payments, linked enquiries/activity, follow-ups, and notes are supported. Enquiry conversion remains a distinct, repeat-safe action that links the existing enquiry and preserves its history. |
| Enquiries and leads | WORKING | Website/manual leads, source, interested products, assignment, notes/activity, conversion to customers, search, status, and pagination exist. |
| Showroom visit management | RETIRED | Admin UI and API have been removed. The PostgreSQL visit tables are retained unchanged because one historical visit row exists; only the one-time legacy importer checks them to prevent overwriting existing records. |
| Follow-ups | WORKING | Customer/lead links, due dates, notes, pending/completed/cancelled states, and due-period filters exist. |
| Quotation calculations and storage | WORKING | Server validates inputs and calculates with `Decimal`/`Numeric`; item name/price and tax/discount values are persisted as snapshots. Draft edits recalculate on the server. |
| Quotation filtering | WORKING | API query filters cover number/customer/phone, status, dates, amount range, and pagination. Frontend request ordering, debounced text search, loading/error/empty states, page reset, and Clear filters are implemented and API-tested. |
| Quotation print/PDF | PARTIALLY WORKING | A standalone responsive print document uses the browser print dialog and A4/table-header print styling. It has not been visually checked in a browser. Product descriptions are taken from the currently loaded product catalog when available, not stored as a historical description snapshot. |
| Quotation lifecycle | PARTIALLY WORKING | Status transitions now follow Draft → Sent → Accepted/Rejected/Expired, and terminal statuses cannot be moved backwards. Duplicating preserves the old quotation and snapshots, but there is no formal revision chain/history identifier or Void status. |
| Quotation to showroom order | WORKING | Newly implemented: only Accepted quotes can convert; a unique nullable quote FK prevents duplicate orders; repeat requests return the existing order; customer and item price snapshots are copied; original quote remains unchanged. |
| Online checkout orders | PARTIALLY WORKING | Server prices checkout from current catalog/discount data, saves idempotently, and presents a WhatsApp confirmation request. These are unpaid requests, not payment captures. Existing admin statuses cover confirmation/processing/delivery/cancellation at a basic level. |
| Payments and balances | WORKING | Orders have an append-only payment ledger, idempotent recording, partial payments, and computed paid/balance totals shown in order and customer history. |
| Delivery management | PARTIALLY WORKING | Orders support pending/scheduled/out-for-delivery/delivered/cancelled states, scheduled dates, and delivery confirmation. A full immutable delivery event timeline is not present. |
| Inventory tracking | PARTIALLY WORKING | Product stock quantity and availability fields exist; there is no stock movement ledger or low-stock alert. Stock is not automatically deducted on quotation creation or conversion. |
| Suppliers and purchasing | MISSING | No supplier, purchase-order, receiving, or procurement workflow exists. Not required for the customer-facing flow until the owner confirms supplier operations are to be managed here. |
| Dashboard and reports | PARTIALLY WORKING | Dashboard counts and recent activity are database-derived. There are no date-filtered sales/payment reports, CSV exports, or reliable paid-sales metrics yet. |
| Staff accounts and permissions | MISSING | Admin access is one owner account; there are no staff roles or per-action permissions. |
| Activity/audit log | PARTIALLY WORKING | Lead activities and derived recent dashboard activity exist. Important business changes do not have a complete immutable audit trail. |
| Authentication and access control | PARTIALLY WORKING | Passwords are hashed; sessions are stored server-side in PostgreSQL; cookies use HttpOnly and SameSite Strict (Secure in production); admin endpoints check the session; write endpoints enforce same-origin when an Origin header is sent; login/recovery/public enquiry attempts have in-process limits. No CSRF token or multi-worker shared rate-limit store is configured. |
| Persistence and migrations | WORKING | PostgreSQL is the permanent configured mode, with explicit legacy JSON compatibility only. Forward migrations are non-destructive; local PostgreSQL is at 0005_delivery_tracking. |
| Backups and recovery | PARTIALLY WORKING | README contains `pg_dump`, image backup, and restore-to-new-database instructions. Automated scheduled backups are not configured by this codebase. |
| Responsive design and SEO | PARTIALLY WORKING | Responsive CSS, metadata, sitemap, and robots files exist. Mobile layout and actual page rendering were not browser-tested in this pass. |
| Deployment | PARTIALLY WORKING | Docker, Railway-oriented configuration, health checks, persistent-volume requirements, and manual migration instructions exist. Deployment still requires runtime secrets, PostgreSQL, a mounted image volume, and an operator-managed backup schedule. |

## Prioritized gaps

1. **Implemented in this pass:** accepted quotation → linked, idempotent showroom order; enforce quotation status transitions; expose the resulting order in quotation and customer history.
2. **Next business-critical work:** add reporting and a fuller immutable activity log. The payment ledger and delivery scheduling/confirmation are implemented.
3. **Quotation history:** link revisions into a visible sequence and snapshot product descriptions. The existing duplicate action preserves amounts and the previous quotation but does not identify which revision supersedes another.
4. **Reliability/security:** verify the production PostgreSQL connection and apply the new migration; add a complete business audit trail; use shared rate limiting and a CSRF token for multi-worker deployments.
5. **Reporting:** add date-filtered sales/quotation/payment reports only after payment/order semantics are formalized, so unpaid WhatsApp requests are not counted as revenue.
6. **Future/optional:** variants, suppliers/purchasing, multi-location stock, automated messaging, and staff roles need business rules and should not be guessed into the data model.

## Migration and deployment notes

Migrations through `0005_delivery_tracking` were applied to the local PostgreSQL database. They are additive/forward-only; existing online orders remain unlinked and unchanged. For another deployment, take a verified backup and run:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

The application checks the Alembic revision at startup. The migrations do not drop tables or rows.

## Backup and recovery

Use the existing README **Backup and restore** procedure: create a custom-format `pg_dump`, copy the image directory, inspect the dump with `pg_restore --list`, then validate restoration into a new empty database and separate image directory. Keep the active database and image directory untouched until the restored copy has been reviewed. Configure scheduled PostgreSQL and image-volume backups in the hosting provider; the app does not schedule them itself.

