# CBL Staff Shop — draft project

Python 3.11+ / Flask application for employee product credit purchases. This is a reviewable draft, not a deployed or production-certified system.

## Included

- 202 products from the supplied workbook's **New Price List**. The order form's lookup formulas use this tab, not the older Price LIst tab.
- Pack and Bottle prices follow the form's case and bottle lookup columns. Bottle ordering is available only where the source supplies a numeric bottle price (49 products). Prices use integer cents and include the source's tax/deposit treatment; no extra GCT is added.
- 72 products now use images extracted from the supplied PCJ Product Portfolio 2026, bundled locally with PDF page references. Eight additional products retain online-sourced photos. Remaining products have labeled placeholders. Some portfolio images show a clearly labeled flavour/size range where individual bottles overlap in the original. Remote photos fall back gracefully if unavailable. Admins can replace every image URL and edit prices/descriptions/categories/units or add/remove products. See docs/image_sources.json. Obtain approved brand assets before public release.
- Admins can enter a new or existing family, category, product group, flavour and size/pack on the product form. Use **Add another flavour** to save multiple variants at once, including when editing an existing product. Each active product needs its own material code and Pack and/or Bottle prices. After deleting a product, admins can reuse its material code for a new product without inheriting the deleted product's details. Variants with the same category, family and group name appear together in the shop. Existing catalogue names still provide inferred family and flavour values until edited. Existing Case prices are shown as Pack; if both prices exist, Pack takes precedence. Historical order snapshots remain unchanged.
- The Administration page switches between **Sales** and **Products**. Under Products, download the Excel catalogue, edit it and upload the `.xlsx` file for bulk changes. The workbook includes inactive products and columns for material code, description, category, family, product group, flavour, size/pack, units per pack, Pack/Bottle prices in JMD, image details and **Inactive** (Yes or No). Material codes identify products: a new code creates a product, while an existing code updates it. Supply a description, category, at least one positive price and an inactive status for new rows; keep material codes as text. Set Inactive to Yes to hide a product or No to reactivate it. Deleting a row or leaving it unchanged does not update or deactivate that product. Keep the hidden original column for existing rows; it is required to detect unchanged rows and reject edits that conflict with newer catalogue changes. Copying a row to create a new material code is supported. Download a fresh workbook after a conflict. The whole upload is validated before any changes are saved; errors identify the row. Formulas are not accepted. Files are limited to 5 MB and 5,000 product rows.
- Email verification-code sign-in backed by live BambooHR API-key eligibility checks.
- When a session ends, protected pages return the user to the home page with a sign-in notice; API requests retain an unauthorized response.
- The configured master owner signs in using `MASTER_EMAIL` and `MASTER_VERIFICATION_CODE` and must match an active BambooHR employee. The master cannot be removed or blocked. Owners can manage administrators and other owners (maximum three owners including the master); owners and admins can block or unblock employees and admins. Blocking invalidates existing sessions.
- Configurable sales: enabled flag, opening/closing timestamps, pickup date, included products, per-employee maximum spend, distinct products, total quantity and optional product-specific quantity/cost limits. Set a dollar limit, a quantity limit or both. A zero dollar limit means no dollar cap; at least one sale-level limit must remain set. All limits accumulate across an employee's orders in a sale. Closing time is exclusive. Server-side rules apply even if a page stays open past closing.
- Server-calculated checkout, signed review token, recorded deduction authorization, protected order history and idempotent submissions.
- A mandatory employee declaration appears before site access, including the requested appeal-waiver disclaimer. Each point must be acknowledged for the browser session; signing out clears it. This session acknowledgement is not a permanent signed acceptance record. Obtain legal and HR review of the declaration and waiver before rollout.
- The Shop offers a collapsed, expandable product-family filter. A separate My orders page provides order history, invoices, pickup reporting and deletion.
- Basket edits are checked against sale limits and earlier orders before they are accepted; limits are rechecked when submitting an order.
- Separate employee pickup report and admin collection confirmation linked to a signed pickup sheet reference. Pickup never marks payroll paid.
- Unified admin Reports page with dashboard, sales history, shared filters and Excel downloads for orders, payment terms, and pickup, sorted by distribution centre and employee. A separate export includes a printable Pickup Sign-off sheet with blank employee signature/date/witness columns.
- Transactional SQLite, PostgreSQL, MySQL or MariaDB order store, audit records and delegated Microsoft Graph Excel append connector.

## Change requests and sprint backlog

Admins and owners can open **Change requests** in the navigation and submit proposals.
New proposals are **pending approval**, not accepted backlog items, including proposals
submitted by owners. Only an owner can approve or reject a proposal. Approval requires
owner-confirmed details, measurable success criteria, a reference/support contact and a
priority (P1 highest through P5 lowest). Rejection requires a reason.

Owners create non-overlapping 14-calendar-day sprints (start and end dates inclusive),
assign accepted requests to past, current or future sprints, and specify a developer,
team or agent. Accepted requests can remain unscheduled, but must have a sprint before
work starts. Owners record delivery status: not started, in progress, blocked, completed
or cancelled. First start and completion dates are automatic; blocked, completed and
cancelled states require notes, with completion notes describing success-criteria
verification. Completion requires previously started work. Completed and cancelled
requests retain their final plan and history; submit a follow-up proposal for new work.
There is no separate developer/agent login role: owners record their delivery updates.

All admins and owners can search and filter by approval view, sprint, past/current/future
period, delivery status, priority, creator, assignee, contact and creation-date range.
Sorting includes priority, title, creation/update/start/completion dates and sprint start.
The sprint calendar also includes empty sprints. **Export filtered JSON** downloads a
review snapshot with full request history and associated sprint plans for developers
and agents; it does not update or replace the live backlog.

The live file is `instance/change_requests.json` by default (beside the SQLite database
when a custom SQLite path is used). Set `CHANGE_REQUESTS_PATH` in the deployment
environment, or the Flask configuration, to choose another path. It is created on startup
with schema version 1, a `requests` array and a `sprints` array. Each request preserves
its creator, approval decision/actor, priority, sprint, assignee, details, criteria,
contact, status, timestamps, version and actor-stamped change history. Writes use a
stable `.json.lock` sidecar, optimistic request versions and atomic file replacement.
Malformed or incompatible files fail explicitly rather than being reset.

Keep this file on durable local storage shared by all app processes on the same host;
the host filesystem must support advisory file locks and atomic replacement. Do not
use separate copies across hosts. Back up the JSON independently: database backup/restore
and database migration do **not** include it. During a maintenance window, stop all app
processes before restoring a compatible JSON backup. Protect the file and exported
snapshots, which contain employee contact information, and exclude them from source
control if using a custom location outside `instance`. Do not hand-edit the live file
while the app is running.

## Start locally

On Windows, run `Start_CBL_Shop.bat`. It creates `.env` from `.env.example` if
needed, installs dependencies, and guides you through missing settings. Existing
environment and `.env` values are retained. When using SQLite, the database prompt
defaults to the configured `DATABASE_PATH` (normally `instance/orders.sqlite`);
enter a SQLite path or a URL such as `sqlite:///instance/orders.sqlite` to choose
another file. A configured PostgreSQL, MySQL or MariaDB URL is used without displaying it.
Missing SQLite tables and the initial catalogue are created without deleting
existing records. An incompatible existing table stops startup; back up the
database and obtain migration guidance rather than deleting it. Choosing a new
file does not copy orders or other data from the old database.

`DATABASE_PATH` can instead contain a `postgresql://`, `postgres://`, or
`mysql://` connection URL. Set it privately in `.env` or the deployment environment; never put a
password in source control or command history. For remote databases, configure
verified TLS according to the provider's instructions. For live mode, set `APP_MODE=live` in
`.env` before starting and follow the BambooHR and SMTP prompts. The optional
Microsoft integration and public HTTPS URL can also be configured in the
wizard. Existing settings, including defaults in `.env`, are not re-prompted;
edit `.env` to change them. The wizard checks the database schema and, for
PostgreSQL, MySQL or MariaDB, the connection; it does not verify other external credentials.

The app automatically creates the `cbl_shop` PostgreSQL schema on first start
using `postgresql_schema.sql`; alternatively, run that file first on a database
where `cbl_shop` does not already exist. Existing incompatible schemas stop
startup without being overwritten. The connecting database role needs permission
to create the schema on first start and to read and write its tables afterward.
The schema revokes public access; grant only the needed database role access and
do not expose it through Supabase's Data API without appropriate permissions
and row-level security.

PostgreSQL does not have SQLite's implicit `rowid`. The orders and notification
jobs tables therefore have an explicit identity `rowid` for their existing
insertion-order queries. A future data migration must copy their SQLite rowids
and advance the identity sequences before adding new records. PostgreSQL primary
keys cannot contain nulls, unlike some SQLite primary keys; check the source
before migration. SQLite REAL timestamps use double precision in this schema to
preserve their range and precision. Selecting a PostgreSQL URL does not copy the
existing SQLite data: a fresh database is initialized with the default catalogue.
To move existing data, take a compatible SQLite backup, use a maintenance window,
start the PostgreSQL-backed app and sign in as its initial master owner, then
restore the backup using the owner controls described below. Restoring replaces
that initial owner with the backed-up access assignments. Verify the restored
data and sign in as an owner from the backup before switching users over.

### MySQL/MariaDB configuration and SQLite migration

MySQL 8.0.23 or later and MariaDB 11.8 or later are supported. Create a dedicated empty
database, and set `DATABASE_PATH` privately in `.env` or the deployment
environment to `mysql://USER:PASSWORD@HOST:3306/DATABASE` for either server. URL-encode special
characters in the username, password and database name. Query parameters are not
supported. Remote connections require TLS with certificate and hostname
verification using system trusted CAs. If the provider supplies a separate CA,
set `MYSQL_SSL_CA` to its certificate file. Loopback connections are intended
for local development. The database user needs table creation and read/write
permissions, and the ability to use MySQL/MariaDB named locks. Do not share shop tables
with other applications or bypass the app's locking protocol.
Each app process reuses up to eight MySQL/MariaDB connections, releasing
transaction locks between uses, so idle notification polling does not open a
new connection every three seconds. Database socket reads and writes time out
after 60 seconds. The provider's connection quota is shared
with other processes and clients; restarts, traffic spikes and dropped
connections can still consume it. If the quota is already exhausted, wait for
the provider to reset it or ask the provider to raise it.

On first start the app creates the tables from `mysql_schema.sql` in the
selected database and seeds the catalogue. Existing incompatible or partial
shop schemas stop startup. DDL is not transactional in MySQL or MariaDB: if first-time
creation is interrupted, have a database administrator inspect and repair the
partial schema before restarting. No existing data is copied automatically.
Indexed identifiers are limited to 255 characters, and null primary keys from
SQLite cannot be imported.

To migrate an existing compatible SQLite database using SQL:

1. Schedule a maintenance window, stop all application instances and workers,
   and securely back up both databases. Do not switch users until verification.
2. Create an empty, dedicated MySQL or MariaDB database. In a database client, select that
   database and run `mysql_schema.sql` **before** starting the app.
3. Generate a data script outside the repository, using an existing SQLite
   database or compatible backup. For example, from the project folder on
   Windows, after creating a secure `C:\secure` directory:

   ```powershell
   .\.venv\Scripts\python.exe .\export_sqlite_to_mysql.py --sqlite .\instance\orders.sqlite --output C:\secure\shop-migration.sql
   ```

4. Import that script into the same empty tables using a client configured
   to stop on the first error; do not use a force/continue-on-error option. The
   inserts are transactional. On any failure, roll back and investigate before
   retrying. Do not import into an app-seeded or populated database.
5. Configure `DATABASE_PATH`, start the app, and verify sales, orders, products,
   owners and reports before switching users. The import preserves order and
   notification ordering, invalidates existing sessions and login codes,
   revokes pickup links and cancels pending notifications. Reconcile external
   payments, emails and SharePoint data separately.

The export contains sensitive employee and business data. Protect its directory
and access permissions, never commit it, and securely remove it when no longer
needed. The exporter refuses to overwrite an existing file or save inside the
repository. Alternatively, an owner can restore a compatible SQLite backup
into an initialized MySQL- or MariaDB-backed app as described below.

Once Flask is listening, `logs/config-report.json` records the last successfully
started configuration. Secrets are marked as configured but never included;
the logs directory is excluded from Git. Stop the server with Ctrl+C. The Flask
development server is intended for local use, not production deployment.

Alternatively, start manually:

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS/Linux instead: source .venv/bin/activate
pip install -r requirements.txt
python init_config.py
flask --app wsgi run
```

Open http://localhost:5000. `.env.example` contains blank credentials. `init_config.py` generates missing session and encryption secrets without displaying them. Keep `.env` private and never commit credentials.

Demo mode previews the employee sign-in and catalogue. It cannot initialize the master owner or place orders before real owner setup. There is no default master account, code or automatic sale window.

## Configure BambooHR, email delivery and first setup

1. Set `BAMBOOHR_COMPANY_DOMAIN` and `BAMBOOHR_API_KEY` in .env. BambooHR client ID, client secret, OAuth callback and company ID are no longer required. The key is used only on the backend with HTTP Basic authentication (key as username, `x` as password).
2. Give the API-key owner access to the employee directory and fields `firstName`, `lastName`, `workEmail`, `employeeNumber`, `status`, `hireDate` and `location`. Missing active status or work email fails closed.
3. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (`starttls` on port 587, or `ssl` on port 465 as supported by your provider), `SMTP_USERNAME`, `SMTP_PASSWORD` and `SMTP_FROM`. Use your approved transactional SMTP account. Microsoft Graph credentials do not automatically configure email delivery. These SMTP settings are separate from Graph's Excel connection.
   If the sale notification worker repeatedly logs `Notification worker unavailable`, it normally retries every three seconds. For `DATABASE_MYSQL_1226` (provider account resource limit), it retries every five minutes; check the provider's quota and wait for it to reset. The bracketed diagnostic code identifies the failure without exposing the connection URL: `DATABASE_MYSQL_1045` indicates rejected database credentials or host access; `DATABASE_MYSQL_2003_TLS`, `_DNS`, `_TIMEOUT`, and `_REFUSED` indicate certificate, name resolution, network timeout, or connection-refused problems. Check the deployment's own database configuration and network access. Other database codes identify the database driver error; `UNEXPECTED_WORKER_ERROR` needs application support. Check notification job status before retrying or resending, since some jobs may already have been claimed.
4. Run `python init_config.py` to generate missing application and encryption secrets. Set `APP_MODE=live`, `MASTER_EMAIL` to the master's BambooHR work email, and `MASTER_VERIFICATION_CODE` to a long, unique secret. Store the code securely; it is a reusable credential, unlike employee email codes. Use HTTPS and `SESSION_COOKIE_SECURE=true` in deployment.
5. Employees open /login and enter their work email. The backend finds exactly one matching directory record, reads its current employee record using the API key and checks active eligibility. The code is sent only to the work email returned by that record. Unrecognized addresses receive the same generic response, with no code email. No user-entered address can override the BambooHR delivery address. The configured master uses the master code instead of an emailed code.
6. Verification challenges expire after 10 minutes, are browser-session-bound and single use, and allow five attempts. Employee email codes are single use; the master code remains reusable. Requests have a 60-second per-email cooldown, five requests per email/hour and ten per source IP/15 minutes. Only an HMAC digest is stored; codes are not logged or returned by the live app. New requests revoke previous challenges for the address. Configure a trusted reverse-proxy/rate-limit setup before rollout: `request.remote_addr` must represent the appropriate client boundary without trusting arbitrary forwarded headers.
7. Eligibility and work email are rechecked when a correct code is submitted. Every protected request reads the current employee record again; inactive or changed-email users lose access. BambooHR API failures deny access rather than fall back to a stale roster. This draft directory lookup covers published employees only; employees hidden from the directory cannot sign in until the adapter is extended using an approved roster API. An absent directory entry is not proof that no employee exists.
8. The master signs in using the configured email and master code. The first successful sign-in records the master owner and retains existing administrator assignments. Use **Employee access** to manage roles and blocks; the list is alphabetical and can be filtered by role, block status or employee, or searched by name or email. Removing an admin or another owner makes them an employee; removing an owner also removes any admin assignment. Owners cannot block or remove the master.
9. The master identity is bound to the BambooHR employee record on first sign-in. Changing `MASTER_EMAIL` to a different employee does not transfer ownership; resolve any necessary recovery through controlled database administration. The master still loses access if inactive or unverifiable. Never delete the database, which also stores orders and audit records.
10. In /admin create the sale and set its terms. Enable `LIVE_ORDERS_ENABLED=true` only after review. Upgrading a previously configured OAuth draft requires mapping saved admin subject IDs to `bamboo:<company-domain>:<internal-employee-id>` with controlled database maintenance, and rotating SECRET_KEY to invalidate old sessions. No old OAuth session is accepted as email verification.

## Source purchase rules and unresolved details

The source form specifies permanent employees only, but the current shop policy allows all active employees. It also specifies a JMD 50,000 limit subject to approval and collection between 9 AM and 4 PM. Orders at or below JMD 5,000 are recovered in January 2027. Larger orders are recovered January–April 2027. Configure these defaults in your first sale; the form pre-fills them.

**Equal allocation over January–April is a draft assumption**, because the source does not define installment amounts. Remainder cents are allocated to earlier installments. Review that rule with Payroll. Deduction consent is electronic checkbox authorization; the pickup sheet separately requires a physical signature.

At checkout, credit orders use the employee's authenticated name in the personal-use, no-resale and payroll/final-emoluments declaration. COD orders use the personal-use and no-resale commitment with their COD payment agreement instead of payroll authorization. The reviewed declaration is saved with each order; existing order snapshots are not changed.

The uploaded filename says December 2026, while the form heading says December 2025. The conditions refer to December 2026 and January–April 2027. Order deadline and pickup dates are blank in the source and are not invented here. Confirm dates, pricing and the source heading before enabling the sale. Existing sample quantities in the workbook are not imported as real purchases.

One quantity unit means one ordered pack or bottle. Distinct-product limits count SKU, so different units of the same SKU count as one product. Per-product quantity caps combine ordered packs and bottles as units; they do not convert packs into bottle equivalents. Set sale rules accordingly. Order limit is cumulative per employee per sale.
Each sale has a One order / Multiple orders policy. New sales default to One; existing sales without a saved policy retain Multiple. Pending and approved orders consume the single-order allowance. Full cancellation releases it only after any required reconciliation. Partial reductions do not release it. Switching an existing sale to One requires an impact confirmation and preserves existing orders. Limits remain cumulative in both modes.

Admins can disable individual collection locations in each sale's settings. Existing sales allow every location by default, and existing orders retain their chosen location. Employees can select only locations enabled for that sale; availability is checked again on submission. If all locations are disabled, new orders cannot be submitted until an admin re-enables one.

When the shop page opens with exactly one enabled sale within its opening and closing times, that sale is selected automatically and its products and payment options load. With multiple active sales, employees choose a sale; with none, ordering remains unavailable.

## Warehouse approval, documents and pickup discrepancies

New self-service orders save the original item prices, quantities, payment authorization and schedule. Submission issues a **proforma**, not a final invoice. In Reports, choose **Review order**, reduce quantities (0 removes an item), preview the revised total and schedule, supply a reason, then approve. Products cannot be added or substituted and unit prices cannot be changed. All items removed cancels the order. The final invoice is issued only on approval. No employee reconfirmation is needed for stock reductions within the displayed agreement: totals decrease and no scheduled deduction increases or moves earlier. Existing installment dates are retained, even if a reduction crosses the sale's one-payment threshold. Review the revised consent wording with Finance/HR before live use.

For bulk actions, apply the Reports filters, then select individual orders or the Orders table's select-all checkbox (all active orders matching those filters). Enter a batch reason and choose **Approve selected pending orders** or **Delete selected orders**. Bulk approval keeps quantities unchanged and issues final invoices; approved, cancelled and legacy orders are not included in approval. Deletion retains history and existing reconciliation safeguards. Each batch is atomic: a changed order or failed safeguard prevents the entire batch from being saved. Refresh and reselect after a conflict.

Documents are immutable snapshots with separate numbers and delivery states. Review order and the document toolbar expose earlier versions. Proformas, final invoices, credit notes and status-only order updates use the existing durable notification queue; SMTP acceptance is not proof of inbox delivery. Status updates are not new invoices or charges. Approval is committed independently of sending. Failed deliveries remain visible and can be requeued after the cooldown. A job left processing/sending after interruption is not automatically replayed: inspect provider logs before recovery to avoid duplicate emails. A restore skips queued deliveries and flags interrupted sending as uncertain; an admin must record the provider-verified outcome in Review order before a controlled resend. Demo mode creates documents but does not send emails. Keep the notification worker enabled for live delivery.

Employees use **My orders > Confirm pickup / report missing items**, or an emailed pickup confirmation, to report all received, not collected, or individual missing quantities. Quantities refer to approved order lines, not the current catalogue. Pending/accepted claims cannot exceed the approved quantity. Reports flags unresolved claims; **Review order** lets admins reject with a reason, accept replacement goods and later record delivery, or accept a financial adjustment. Reporting a shortage alone does not change the invoice or balance. Each decision queues an employee document update.

A financial adjustment issues a separate credit note and retains the original final invoice. Recorded COD receipts and payroll deductions are never silently reversed. Where payment, payroll or exported records need correction, the claim remains in reconciliation; enter the actual completed refund amount and a reconciliation reference only after doing the external work. This records a completed action, not a money transfer or payroll API operation. Previously exported adjustments remain outside the append-only Graph queue and must be reconciled in Excel separately. Signed collection cannot be confirmed while a claim remains unresolved.

Existing orders are **legacy**: no automatic approval, document replacement or email replay occurs. Unprocessed legacy orders can enter review only through an explicit admin action with a reason; the original legacy payload is retained. Processed legacy orders require external reconciliation before amendment. Deleting an approved/processed order retains its history and requires explicit cancellation reconciliation before its allowance is released. Resolve outstanding discrepancies before deletion.

No SQL schema migration is required: order/sale workflow fields, versioned snapshots and financial adjustments use existing JSON payloads; delivery jobs and audit events use existing tables on SQLite, PostgreSQL and MySQL/MariaDB. Backups preserve these fields. A database restore cancels pending email jobs; reconcile document delivery state and external effects before resending.

## Configure Microsoft 365 / SharePoint Excel

1. Register a **confidential web application** in Microsoft Entra ID in your tenant. Set MICROSOFT_TENANT_ID, MICROSOFT_CLIENT_ID, MICROSOFT_CLIENT_SECRET and MICROSOFT_REDIRECT_URI. Register the exact redirect URI. Set MICROSOFT_ALLOWED_ACCOUNT to the authorized workbook-writing account.
2. Configure delegated Microsoft Graph Files.ReadWrite permission and obtain consent as required by your tenant. Excel row-add does not support application permissions: client ID/secret alone is insufficient. A designated authorized Microsoft work account must connect through the admin page. Employees do not need Microsoft sign-in.
3. Run `python create_graph_workbook.py`. Upload the generated workbook to your SharePoint document library. Set SHAREPOINT_DRIVE_ID, EXCEL_FILE_ID and EXCEL_TABLE_NAME. SHAREPOINT_SITE_ID is supplied as a discovery/reference placeholder; the implemented calls address the drive and item directly.
4. The destination must be a **flat Excel Table** with columns exactly matching data/graph_columns.json. Do not write rows directly into the original merged order-form worksheet. Each record contains OrderID and LineID.
5. A configured shop admin opens /admin and selects Connect Microsoft account. The authorized Microsoft account must match MICROSOFT_ALLOWED_ACCOUNT. Delegated tokens are kept in an encrypted server-side MSAL cache using TOKEN_ENCRYPTION_KEY. Reconnect if consent or refresh authorization expires.
6. Use the admin sync button to append a pending order's lines. The database saves the order before any Graph write. A failed/uncertain write is not automatically retried because a timeout may occur after Excel accepted it. Reconcile LineID values in Excel before manually resetting an uncertain status. Back up the database before manual maintenance.
7. This draft connector appends the initial order snapshot. Later collection/official-field changes are available in the dashboard and fresh Excel exports; they are **not automatically patched into previously appended Graph rows**. Finish the Graph upsert/reconciliation worker before requiring live status mirroring. The dashboard's Excel status tracks the initial append, not ongoing synchronization.

Graph line exports repeat order subtotal/grand total on every line. Deduplicate by OrderID when totaling orders. The downloadable workbook avoids that issue by providing one Orders row per order and a separate Order Items sheet.

## Pickup and reporting

Employees use My orders to confirm pickup or report missing quantities. This records an employee report, not final signed collection. An admin uses /admin/reports → Confirm signed collection and enters the reference for the employee's physical signature on the pickup sheet. This marks collection complete, not payroll deducted. The same page allows P&C officer, customer service representative and sales order number to be recorded.

The dashboard counts distinct employees overall and per pickup location, and shows popular items per sale by location or department (including ties), using all orders matching the selected report filters. Its Jamaica map shows parish outlines; pickup markers are approximate, spread apart where necessary, and are not addresses. Hover, focus or tap a map marker or monthly chart point for the corresponding table values. Balances and the monthly department chart include pending, cancelled and deleted orders when those orders match the filters; these calculated balances are not necessarily amounts owed. Recorded credits and completed refunds affect balances from their recorded dates. The monthly chart uses the current status filter for every month, not each order's historical status.

The local parish map is derived from the [geoBoundaries Jamaica ADM1 dataset](https://www.geoboundaries.org/api/current/gbOpen/JAM/ADM1/), based on OpenStreetMap contributors and Wambacher (2011). The source geometry was simplified, projected and converted to SVG; this adapted map is shared under [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/). OpenStreetMap data is also subject to its [copyright and license terms](https://www.openstreetmap.org/copyright). The [specific source geometry](https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/JAM/ADM1/geoBoundaries-JAM-ADM1_simplified.geojson) is hosted by geoBoundaries.

Admins can record payroll deductions on each credit order using the actual deduction date, amount and an order-unique reference. This is a manual record, not a payroll-system transaction. Duplicate references and amounts above the remaining recorded balance are rejected. Incorrect entries can be voided with a reason; the original entry, actor and correction remain visible and audited, and voids correct all historical months. Deleting an order with recorded deductions flags it for reconciliation; deletion does not reverse payments. COD receipts continue to be recorded separately.

Recorded balances are order value minus payroll deductions and COD receipts recorded in the shop. They are **not verified payroll balances**: scheduled installments are not payments, and historical or other unrecorded deductions can make the displayed balance higher than the amount actually owed. Ensure past deductions are recorded and reconcile externally before acting on the figures.

New live orders attempt to snapshot BambooHR's current `department` field. Give the API-key owner access to that field. If it is unavailable or the lookup fails, the order is still accepted, the failure is logged and the employee is notified; the dashboard groups it under Unknown. Existing orders without a department remain Unknown and are not backfilled.

Filter by sale/location before Download Excel + pickup sign-off. The workbook contains all matching orders and their line details. Print Pickup Sign-off in landscape A3, with repeated headers. Signature cells remain blank for actual employee signatures. Excel exports are admin-only, and cell text is escaped against spreadsheet formula injection.

The admin Reports page combines the dashboard and sales history, including closed or disabled sales with no orders when no order-specific filters are applied, and shows each employee's ordered items and quantities alongside order actions. Its shared sale, location, deletion-status and approval-status filters apply to the dashboard, warehouse review queue, order list and downloads; the default is all orders, including deleted orders. With a location, deletion-status or approval-status filter, sales history lists only sales with matching orders. Approved includes unchanged legacy orders without an approval state; cancelled orders appear only under All approval statuses. The warehouse queue and orders table also have independent searches by name, order reference or other displayed details; these searches do not filter downloads. The Orders table scrolls with at most three rows visible; select-all includes every active order matching the search, even outside the scroll area. Bulk selection applies only to active orders, and changing the search clears selections that no longer match. The SharePoint reporting table on the admin page scrolls with at most eight rows visible. Pickup items remain active-only regardless of status. The order and payment exports are sorted by location and employee. The orders workbook lists individual products and quantities on the Order Items sheet and retains deleted orders and items but excludes them from its operational payroll and pickup sheets. The separate payment workbook includes terms for credit and COD orders, including deleted orders marked with deletion and reconciliation status, but excludes deleted orders from its payment schedule. Scheduled installments are not proof of payroll deduction; COD has no payroll schedule. Existing /admin/dashboard links redirect to Reports and retain their filters.

The administration page shows the latest 20 notification jobs initially, with sale, status and notification-type filters applied to those loaded jobs. Queued times are shown in Jamaica time. Admin notifications and pickup requests appear under All notification types. Newly queued jobs and their status updates appear without a page reload. The SharePoint order table can be filtered by sale and sync status or searched by order reference or employee; its sync action retains the existing approval and reconciliation checks.

The separate Pickup items report and Excel download show approved active orders and unchanged legacy orders, including already collected orders. Payroll schedules and pickup sign-off sheets use the same approval gate. They combine quantities for matching material code, item description and order unit across each employee's orders at a location, sorted by location and employee. Filter by sale and location to prepare a particular pickup; different variants and units remain separate.

## Database backup and restore

Owners can download a SQLite-format backup or restore a compatible backup from Employee access. For SQLite this covers the whole database; for PostgreSQL it covers the shop's tables in `cbl_shop`, and for MySQL/MariaDB it covers the shop's tables in the selected database, not other database objects. These files contain sensitive employee and business data; protect them and keep copies outside the server. The backup contains the shop data only, not environment settings, sessions, Microsoft credentials, uploaded files or external systems. The download and upload limit is 256 MiB, and restores require a backup with the same database schema as the running app. PostgreSQL, MySQL and MariaDB restores accept compatible SQLite backups and preserve order and notification ordering.

Restore replaces all current shop records, including owners, administrators, sales, orders and audit history. Download and securely store a current backup first. Plan a maintenance window, use one application process and ensure no external process is accessing the database. The app rejects restores while another request or its notification worker is active, and rejects new requests during restore. This guard is process-local: stop other app instances, workers and database clients before restoring. After restore, all existing sessions and login challenges are invalidated, pickup response links are revoked, and queued or processing notifications are cancelled to avoid replaying emails. The restore is recorded in the restored audit log. Reconcile payments, emails and SharePoint data separately; restoring the database does not reverse those external actions.

Backups do not make Render's filesystem persistent. Configure persistent storage as described below, and do not rely on an on-server copy as the only backup.

## Files

- app/__init__.py — routes, access management, catalog/sale management, orders, restrictions, collection and dashboard.
- app/domain.py — pricing, locations, installment allocation.
- app/integrations.py — BambooHR and Microsoft delegated connections, initial Graph append.
- app/reporting.py — styled Excel reports and collection signature sheet.
- app/templates and app/static — responsive shop, admin and dashboard.
- data/catalog.json — 202 source products, price provenance rows and image mappings.
- data/graph_columns.json — required destination table schema.
- docs — source mapping, image sources and draft limitations.
- tests — meaningful server-side authorization, limit, order and export checks.

## Validation and deployment boundary

Run `python -m pytest -q`. Live BambooHR/Microsoft authorization and Graph writes require your credentials and tenant configuration and have not been end-to-end tested against CBL. Do not paste real secrets into chat.

For a single-server draft deployment: `gunicorn --workers 1 --threads 1 --bind 0.0.0.0:8000 wsgi:app`. Attach persistent storage for instance/ and the BambooHR API employee fields. Never deploy SQLite/session/token files on ephemeral storage. Keep one worker until you move sessions and token locking to shared services. Use HTTPS, restrict server file access, establish backups, and install organization-approved monitoring/rate limiting. Production multi-instance operation, approval routing, inventory reservations, cancellation/refund workflows, payroll-system posting and electronic pickup signatures are outside this draft. No payroll deduction is executed by this application.

Server-side sessions use Flask-Session's CacheLib backend with a file cache in `instance/sessions`. Existing filesystem sessions remain readable and keep the 30-minute lifetime. App-factory overrides use `SESSION_CACHE_DIR` to select the cache directory instead of the deprecated `SESSION_FILE_DIR`.

## Admin-prepared employee purchases

From **Reports → Prepare employee order**, administrators can select an existing
BambooHR employee, sale, items, payment method and collection location, then review
the proposal and send it to the employee's verified work inbox. Live ordering,
SMTP and `SHOP_PUBLIC_URL` (public HTTPS address) must be configured. Delivery
failures remain visible in the dashboard and review emails can be retried after
60 seconds. Mail-server acceptance does not guarantee inbox delivery.

The email opens an authenticated employee review page. Employees can also find
requests in **My orders**. Only the named employee can approve, reject, or flag a
fraudulent purchase. Approval requires explicit confirmation of both the complete
payment/personal-use terms and the shop declaration. GET requests never record
consent. Rejections and fraud reports remain visible in the admin dashboard;
administrators can record an investigation note without authorizing the purchase.
Requests appear in the Orders table, where the source filter shows admin-prepared
purchases. Unaccepted requests are excluded from order totals, exports and bulk
actions; after acceptance the corresponding order appears instead. The pending
filter includes requests awaiting employee approval; expired, cancelled, rejected
and fraud-reported requests appear under all approval statuses. Admins can cancel
awaiting requests with a reason; the employee cannot subsequently approve them.
For accepted purchases, Cancel order uses the existing deletion and reconciliation
safeguards. Cancellation does not reverse payments, collections or external records.

Admin entry and employee approval are permitted from sale opening through the
end of the scheduled pickup day in Jamaica (midnight of the following day is
exclusive). Disabled sales remain closed. Without a pickup date, the normal
closing timestamp applies. Employee self-service ordering keeps its original
closing time. Rejection and fraud reporting remain available after expiry.

Unapproved requests are stored separately and do not reserve sale allowance or
enter order totals, payment schedules, invoices, pickup lists or SharePoint.
Approval rechecks current employee eligibility, blocked access, tenure and all
cumulative sale/product limits transactionally. Changes to the sale, products,
prices or displayed employee terms require a new proposal, not silent acceptance
of revised terms. An approved request becomes an order **awaiting admin
validation** and sends a proforma invoice. Repeated approval does not create
another order or automatically resend its invoice. Admin validation is required
before recording payments, pickup or SharePoint synchronization for these orders.
These purchases retain their separate employee-approval/admin-validation flow;
they are excluded from operational payroll and pickup sheets until validated.
Validation does not automatically convert their proforma into a versioned final
invoice. After validation, an unprocessed order may enter the warehouse workflow
through the explicit legacy-review action described above.

Existing SQLite, PostgreSQL and MySQL/MariaDB installations create the additive
`order_requests` table on startup. Back up before upgrading. Database backups now
include these requests; older backups without the table require migration before
restoring into this version.

## Configurable payment terms and tenure

On the sale form, allow **salary deduction credit**, **COD**, or both. Choose **Employee chooses from allowed options** to let the employee select a method, or **Enforce one payment option** to require the selected allowed method even when both are enabled. Checkout only displays and accepts permitted choices. A changed method or sale policy invalidates the signed review and requires new authorization.

For credit, choose the first payroll month and a duration from **1 to 6 consecutive months**. The server validates month order/count and splits the amount into integer-cent installments. The optional one-payment threshold can retain the source offer's JMD 5,000 rule; set it to **0** to apply the configured duration to every positive-value credit order. Existing orders preserve the agreed schedule even if the admin later changes the sale.

COD creates an agreement to pay the full amount on delivery/collection. It creates **no payroll schedule** and marks payroll as not applicable. The dashboard can record COD receipt with a receipt reference; this is a staff confirmation, not an online payment transaction. Employee pickup reports and admin collection confirmation do not automatically mark COD paid.

Eligibility can require **all tenures (0 months)** or a minimum number of completed months (the UI offers 1–60 months; the validated API supports 0–1200). The API-key owner must be able to read BambooHR `hireDate` for restricted sales. A missing, invalid or future hire date blocks a tenure-restricted purchase. Tenure is evaluated on the order date in Jamaica time and rechecked on submission. Month-end anniversaries use the final day of the shorter month: January 31 reaches one month on February 28 (or 29). Active employee status still applies. Tenure never comes from employee-entered form data.

Excel exports and pickup sheets now identify payment method, payment terms and collection payment receipt references. The Orders sheet also includes credit duration, minimum tenure and the verified hire-date snapshot. Fresh exports contain current COD receipt status. The Graph table schema has new payment/tenure columns; existing destination tables must be updated to match data/graph_columns.json before new appends. The initial-snapshot Graph limitation described above still applies.

## Supplied PCJ portfolio images

The project includes the supplied 29-page PCJ portfolio under `app/static/catalogues/` and 39 extracted product/range image assets under `app/static/products/`. Source SKU/page/crop mappings are recorded in `data/pcj_image_mappings.json`. 72 shop products are matched to those assets, including equivalent nominal 20 fl oz / 591 mL, 15 fl oz / 445 mL and 64 fl oz / 1.89 L labels. Do not substitute 591 mL images for explicitly listed 500 mL or 600 mL products. Overlapping groups are retained as group images and identified in product notes, rather than presenting a clipped bottle as an exact standalone image. Pricing, units and pack quantities still come from the order workbook; the PDF adds no new priced items.

For an existing installation, back up the database, then run `python apply_catalog_images.py` and restart the app. The script changes only product image fields, preserves custom admin image URLs, and logs the update. New installations seed the local images automatically. Historical orders retain their original product/price snapshots.
