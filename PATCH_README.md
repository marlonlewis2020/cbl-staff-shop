# CBL order deletion, sale settings and emailed invoices patch

## Install

1. Stop Flask and back up your existing database.
2. Extract this archive into the project root (the folder containing wsgi.py), replacing the included code files. It contains no .env, database, company logo, product catalogue or product image files. Your current configuration and sales data are preserved.
3. Activate your virtual environment and run:

    pip install -r requirements.txt

4. Restart Flask:

    flask --app wsgi run

5. Refresh the browser with Ctrl+F5.

This cumulative code patch includes the previous login diagnostics and faster first-admin setup. Retain your CBL configuration:

    BAMBOOHR_PERMANENT_FIELD=employmentHistoryStatus
    BAMBOOHR_PERMANENT_VALUES=Full-Time

No database schema migration or reset is required. Deletion metadata and invoice delivery fields are added to existing order JSON when used.

## Delete orders

Employees can delete their own orders from My orders. Admins can delete any employee order from the Sales dashboard. A confirmation dialog includes an optional reason. Deleted orders disappear from the active view, while their original data, actor, timestamp, reason and audit event remain stored.

An unprocessed deleted order no longer uses the employee's sale spending or quantity allowance. If an order has been reported/confirmed collected, has a recorded COD receipt, has progressed beyond unsubmitted payroll, or was sent/is possibly being sent to SharePoint, it is flagged for reconciliation and still counts toward allowance. This prevents deletion from bypassing already-used purchase limits.

Deletion does not undo external payroll deductions, cash receipts, physical collections, previously emailed invoices or existing SharePoint rows. Admins must reconcile those separately. Until then the allowance stays reserved. This patch does not implement refunds or external reversal automation.

Employees can tick Include deleted orders. Admins can choose Active / Deleted / All orders and export that view. Deleted orders cannot be updated, marked collected or synced as new purchases. They are excluded from actionable payroll and pickup sign-off sheets; their archived Orders/Order Items rows remain available in exports with deletion/reconciliation information. Existing invoice pages and PDFs show DELETED. No hard erase or restore operation is provided.

## Sale settings UI

Sale settings are organized into sections for sale dates, overall employee limits, payment methods, eligibility and individual product limits. Labels and inputs have consistent spacing, full-width controls and mobile stacking.

Click + Add product limit. Select a product and use numeric controls for a maximum quantity and/or a JMD spending limit. Click Remove to delete a row. Existing limits load into the editor; duplicate products and rows with no limit are rejected. JMD values are converted to cents internally, with no JSON entry required. Existing sale API and stored product_limits data remain compatible.

## Order invoices and email delivery

Every order has a stable invoice reference and an authorized invoice page/PDF download. Employees can access their own invoices; admins can access all. The PDF shows the CBL logo, employee, sale, collection details, itemized quantities and prices, total, payment status and agreed COD or payroll schedule.

The application emails the employee's BambooHR-recorded work email automatically after a NEW live order has been committed. The message includes an HTML summary and an attached PDF invoice. It uses the existing SMTP_* settings in .env. No arbitrary recipient input is accepted. Demo orders send no emails. Previously saved orders can use Email invoice to request an invoice; this patch does not bulk-email historical orders.

If SMTP fails, the order remains saved and its invoice email status becomes failed. Existing orders are not duplicated when the same submission is retried. Invoice resend is protected by a 60-second cooldown. If a server terminates mid-send, delivery can remain marked sending; check the SMTP/mailbox evidence before controlled database maintenance resets that state, to avoid duplicate emails.

Use View invoice, Download PDF, Print invoice or Email invoice. A deleted order's invoice remains visibly marked DELETED. The order invoice is not proof of payment and does not replace the official warehouse invoice where that process requires one. No tax registration number or separate tax calculation has been invented.

## Validation

47 automated server tests passed. New coverage includes employee/admin deletion permissions, audit/idempotency, allowance release for unprocessed deletions, retained allowance for processed deletions, read-only deleted records, archived exports, invoice ownership and totals, deleted PDF markers, automatic invoice delivery after database commit, duplicate-submission email suppression, resend cooldown, delivery failure persistence, and PDF attachment creation.

JavaScript syntax checks passed. DOM interaction tests verified add/remove product limit rows, product selection, JMD-to-cent conversion, duplicate rejection, existing limit loading and saved request payloads. The generated invoice PDF was rendered and visually checked. Full browser layout testing was unavailable because the browser download failed; review the responsive sale page on your devices after installation. Live SMTP delivery and CBL BambooHR/Graph provider calls were not performed in this environment.

To run developer tests, install requirements-dev.txt (includes the PDF inspection dependency), then run python -m pytest -q.
