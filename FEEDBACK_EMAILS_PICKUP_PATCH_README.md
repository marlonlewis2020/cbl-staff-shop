# Feedback, sale announcements and pickup response patch

This cumulative code patch adds action feedback and all three sale-email flows while retaining prior sale selection, 30-item pagination, basket quantities, product-limit editing, order deletion, invoice emails and admin setup.

## Install

1. Stop Flask. Back up your current code and database.
2. Extract this archive into the project root (the folder containing wsgi.py), allowing code-file replacement. It contains no .env, database, product catalogue, logo or product image files.
3. Activate the same virtual environment used by Flask and install existing dependencies if needed:

    python -m pip install -r requirements.txt

4. Add these settings to your existing .env:

    SHOP_PUBLIC_URL=https://YOUR-ACTUAL-STAFF-SHOP-HOST
    NOTIFICATION_WORKER_ENABLED=true

SHOP_PUBLIC_URL must point to THIS app at a reachable public HTTPS address. Do not use 127.0.0.1 or localhost for employee response links: those point at the employee's own device. HTTPS is required for pickup email links. Admin and employee sale announcements can omit the link if no public URL is configured, but pickup reminders cannot be queued without it.

Retain your existing SMTP_* and BambooHR API-key settings, including:

    BAMBOOHR_PERMANENT_FIELD=employmentHistoryStatus
    BAMBOOHR_PERMANENT_VALUES=Full-Time

5. Restart:

    python -m flask --app wsgi run

6. Refresh your browser with Ctrl+F5.

New notification/token tables are created automatically. Do not reset/delete your database. Existing sales and orders are retained. Demo mode sends no sale, pickup or invoice emails.

## Action feedback

Employees and admins get success, warning or failure toasts and processing indicators for asynchronous actions. A floating processing status and busy buttons explain what is happening. Duplicate identical mutations and repeated native form submits are blocked. Errors remain until dismissed and also appear inline when appropriate. Toast messages use safe text, keyboard-accessible dismiss controls and screen-reader status/alert roles; reduced-motion settings are respected.

Successful save/delete/sync messages survive their page reload. Email/code sign-in, logout, setup and pickup confirmation responses have feedback across native form navigation. File downloads show preparation and report that the download is ready, rather than claiming the browser saved it. Background catalogue refreshes are quiet. Stale catalogue/quote results do not emit misleading success messages.

## New-sale admin emails

Creating a NEW sale queues an individual email to each configured admin. It includes sale dates, pickup date, product selection, spending/quantity limits, payment terms, tenure and enabled/draft status. Editing an existing sale does not resend this creation email. The event and its original sale details are saved transactionally with the sale.

Current admin identity and active Full-Time eligibility are verified through BambooHR before sending. Removed, inaccessible or unresolved admin records are not sent private sale details; the job status reports failures/exclusions. Addresses are not exposed to other recipients.

## Share a sale with eligible employees

Load a saved sale in Manage shop and click Share sale with eligible employees. Any configured admin may do this. Only enabled upcoming or active sales may be announced. Unsaved form edits are not shared.

The background job reads employees visible to the configured BambooHR integration and checks active Full-Time status and the sale tenure rule. For upcoming sales, completed tenure is evaluated at the opening date; for active sales, at the send date. Purchase eligibility is checked again when ordering. Employees absent from the published directory or unreadable through the API cannot be included; ensure the API-key account has complete intended directory/employee-field access.

Changing, disabling or closing a sale during a queued announcement stops remaining sends rather than silently sending obsolete terms. Results show sent, failed and unattempted counts where relevant. Repeating a share while a job is running or within five minutes is blocked to prevent accidental duplicate mail.

## Pickup-date confirmation requests

On or after the saved pickup date, load the sale and click Ask order holders to confirm pickup. This emails all reachable current employee order holders for that sale, excluding deleted orders. Orders belonging to one employee are grouped in one message. Separate employees never receive each other's orders or email address lists. Each message includes Collected and Not yet collected links for each order.

Employees respond through those email buttons and a secure web confirmation page, without a full sign-in. Plain-text replies to the sender mailbox are NOT parsed into pickup responses. Opening an email or GET link never changes an order, so mail scanners cannot accidentally mark pickup. A POST confirmation with CSRF protection is required.

Links are signed, scoped to one order/employee, expire after 72 hours by default and can be used once. Current BambooHR identity/email is rechecked before recording a response. New reminders invalidate older unused links. Deleted orders, expired/tampered tokens and changed recipient identities are rejected. To change an already recorded answer later, employees can use the authenticated app where available or ask an admin for a new reminder.

Collected records an employee-reported pickup. It does not mark cash received, payroll deducted or replace signed collection confirmation. Not yet collected updates the tracking status; if an admin had already confirmed collection, the order is flagged as disputed for review. Admins can reconfirm against signed evidence. A later employee Yes matching an existing admin-confirmed collection resolves the disagreement while preserving the audit trail. Excel reports include answer, date, source and unresolved-dispute status.

## Email processing and status

The Sale email notifications section shows queued, processing, sent, partial, failed or not-sent status and counts. Successful SMTP acceptance is called sent; it is not a guarantee of inbox delivery. Full provider calls and actual delivery still need testing with your credentials.

The default live-app background worker polls the persistent SQLite queue while Flask is running, keeping long employee lookups and bulk sends outside page requests. Leave the app running until jobs finish. Sends are individual, with a default one-second interval; adjust SALE_EMAIL_SEND_INTERVAL_SECONDS to your provider's limits. No automatic resend occurs after a failure or ambiguous SMTP timeout.

For a separately managed worker, set NOTIFICATION_WORKER_ENABLED=false in the web process and run:

    python notification_worker.py

Use the same persistent DATABASE_PATH and configuration in both processes. The queue claim is transactional. Existing project guidance to use one web worker/persistent storage still applies. If a process is terminated mid-job, a job may remain processing or a delivery sending. Check notification_deliveries and provider logs before controlled recovery; blindly resetting/replaying can duplicate emails. UI polling warns after ten minutes and does not pretend the job finished.

Optional settings:

    SALE_EMAIL_SEND_INTERVAL_SECONDS=1
    PICKUP_RESPONSE_TTL_HOURS=72

Response TTL is constrained to 1-168 hours. Do not share SECRET_KEY; rotating it invalidates existing signed response links and sessions.

## Validation

72 automated server tests passed. Coverage includes one-time new-sale admin notifications, no duplicate emails on edits, any-admin share authorization, employee tenure filtering including upcoming opening dates, partial SMTP failures, changed-sale cancellation, recipient privacy, grouped pickup emails, no GET side effects, CSRF, single-use/expired/revoked/tampered links, deleted orders, changed email ownership, No/Yes tracking and disputed collection review.

DOM checks passed for processing indicators/button restoration, duplicate suppression, success/error toasts, persistent/dismissible errors, safe text, reload persistence, stale-result suppression, native form feedback, queued-to-completed sale-share feedback, product selection, limit-row editing, pagination and basket quantities. Templates and JavaScript compile. Full browser visual sign-off and live BambooHR/SMTP/Graph delivery were not available in this environment.

For developer tests:

    python -m pip install -r requirements-dev.txt
    python -m pytest -q
