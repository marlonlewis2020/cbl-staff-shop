# Shop selection, unit spacing, pagination and basket quantities

Apply this patch after the order management / invoice UI patch. Existing .env values, database, sales, products and image assets are preserved. No database migration or new package installation is needed.

## Install

1. Stop Flask and back up your current application/database.
2. Extract this archive into the project root (the folder with wsgi.py), allowing the included code files to replace previous versions.
3. Restart Flask and refresh with Ctrl+F5.

## Valid sale selection

The employee shop loads no catalogue before a sale is selected. No selection, an unknown sale, a disabled sale, a future or closed sale, or failed employee-tenure eligibility exposes no product cards. The basket and product filters are hidden until valid products load. The server validates the selected sale and returns only its included products. Quote requests also reject products excluded from that sale.

Product management remains available to authorized admins without a sale, through the existing admin catalogue access. The admin-facing shop still starts empty until a valid sale is selected. Order history/invoices remain accessible regardless of the sale window.

Switching or clearing the sale resets the basket, authorization and selected page. The shop clears when the known sale window expires, and rechecks the selected catalogue every 60 seconds while the tab is visible so admin-disabled sales or eligibility changes are handled. Failed or late requests cannot repopulate cards for an old selection. Client clock changes may affect display timing; backend sale validation remains authoritative for catalogue and purchase requests.

## Product cards and pagination

The unit label and dropdown are separate, explicitly linked controls, with more spacing above and below. Selectors and Add buttons have comfortable touch heights. Narrow phone layouts use one product column to prevent cramped unit/price controls.

A page shows at most 30 products. Previous, Next and the page selector navigate filtered results. Search, category changes and sale changes return to page 1. Counts show the visible range and total. Pagination does not clear the basket. Pagination is applied to the selected-sale catalogue in the browser; it does not preload any catalogue before selection.

## Basket quantity controls

Each basket line includes minus/plus buttons, a numeric quantity field and an explicit Remove action. Employees can increase/decrease or directly enter a whole-number quantity from 1 to 100 per product/unit line, matching the existing backend line limit. Quantity changes request a new server quote and recalculate line totals and the order total. The sale's overall/product limits remain enforced at final order submission. Page/search/category changes retain basket contents.

Older in-flight quote responses cannot overwrite newer quantity changes. Checkout is disabled while a quote is pending, and invalid zero/fractional/out-of-range quantities are rejected. The minus button is disabled at 1; use Remove to delete the line.

## Compatibility

The cumulative backend route file retains earlier setup fixes, order deletion, invoice routes and email failure reporting. app/invoice_email.py is included to preserve the matching safe-error-code handler. This does not change SMTP credentials or automatically resend previous invoices. No source product descriptions/prices/images or saved sale restrictions are overwritten.

## Validation

52 automated server tests passed. Coverage includes selected-sale catalogue filtering, missing/unknown/disabled/future/expired sales, tenure failures and attempts to quote excluded products. JavaScript syntax and template rendering checks passed.

DOM interaction checks passed for no catalogue prefetch, empty/closed/ineligible selections, stale selection responses, sale expiry clearing, unit label association/spacing, 30-item pages, last-page counts, page selectors, filter resets, preserved basket contents, plus/minus/direct entry, zero rejection, live totals, stale-quote handling and item removal.

A full browser visual check was unavailable in this environment. Review the updated shop on desktop and mobile after installing. External BambooHR/SMTP/Graph services were not called with live credentials.
