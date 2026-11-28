# Draft validation

- 35 automated tests passed using pytest.
- Tests cover authorization, Marlon-only verified bootstrap, at least one initial admin, setup token and one-time setup, product create/edit/remove, source catalog count, per-sale spending/SKU/quantity restrictions across orders, idempotent order submission, disabled sales, opening/closing boundaries, unavailable units, invalid quantities, stale review protection, employee pickup ownership, signed-collection confirmation, dashboard rendering, Excel export content and CSRF enforcement.
- All Python application modules compile.
- All Jinja templates compile. Signed-out and signed-in home pages render with Flask's test client.
- JavaScript syntax checks passed for the shop, admin and shared scripts.
- Source catalogue has 202 distinct material codes and 49 numeric bottle prices.
- 72 products use supplied PCJ catalogue images bundled in the project; eight products retain source-linked online photos. Remote download availability and image licensing have not been verified for production.
- A real browser visual/interaction check could not run because the environment's Chromium launcher has no installed browser binary. Responsive layouts have not received visual sign-off.
- Live BambooHR API reads, SMTP delivery, Microsoft OAuth and SharePoint Graph writes were not tested against CBL accounts. No real employee order or deduction was created.

- New coverage includes each credit duration from 1–6 months, exact installment totals, forced COD with attempted credit bypass, employee choice, payment-method changes after review, COD receipt recording independent of pickup, COD export with no payroll rows, missing/insufficient/exact tenure, month-end anniversaries, quantity-only sale limits, and invalid payment policies/durations/tenure.

- Email verification checks cover single-use/browser-bound codes, correct and incorrect codes, attempt exhaustion, expiry, generic responses for unknown addresses, resend throttling, changed-email rejection, SMTP failure invalidation, API outages and eligibility revocation. Provider calls are mocked in tests; real SMTP and CBL BambooHR access still require integration testing.

- Local-image checks confirm all 72 PCJ-matched products resolve to bundled files, image URLs remain editable by admins, and traversal paths are rejected. All 202 source case prices and material codes reconcile to the uploaded workbook after the image update.
