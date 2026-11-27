# Invoice-email 502 diagnostic patch

This patch applies after CBL_Order_Management_Invoice_UI_Patch.zip. It retains order deletion, the improved sale UI, emailed PDF invoices, the previous login diagnostics and the faster admin setup. The invoice email handler previously returned a generic 502 for all failures. This patch logs/returns controlled reason codes instead of exposing raw exception text or credentials.

## Install

Stop Flask. Back up your code/database. Extract these files into the project root and allow file replacement. No .env or database files are included.

Activate the SAME virtual environment used to run the app, then run:

    python -m pip install -r requirements.txt
    python -m flask --app wsgi run

Wait at least 60 seconds since the previous invoice attempt, then click Email invoice once. The Flask warning and the browser Network response now identify the failure, for example REPORTLAB_MISSING, SMTP_AUTH_FAILED, SMTP_MESSAGE_REJECTED or RECIPIENT_MISSING. Orders remain saved on delivery failure; no retry creates a second order.

## Dry-run PDF check

From the project root:

    python diagnose_invoice_email.py YOUR_ORDER_REFERENCE

Use the UUID shown in My orders/the admin dashboard or the full CBL invoice reference. The command opens the database read-only and generates the PDF in memory. It sends no email and does not change the order, delivery status or rate limits. It checks whether a recipient is recorded, whether the company logo exists and whether PDF generation succeeds.

## Interpret the failure

- REPORTLAB_MISSING: install requirements.txt using the interpreter that runs Flask; restart.
- INVOICE_TEMPLATE_MISSING / INVOICE_FILE_MISSING: restore all invoice patch templates, app/invoice_pdf.py and app/static/logo.png from the project.
- RECIPIENT_MISSING: the saved order has no recorded email (for example a demo/older order). The app will not guess an address or send to a supplied arbitrary recipient. Check the order source and current verified BambooHR record before controlled data correction.
- SENDER_MISSING / SMTP_CONFIG_INVALID: configure the existing SMTP_* settings in .env and restart Flask.
- SMTP_AUTH_FAILED: use the full mailbox username and mailbox password, not the hosting account password.
- SMTP_TLS_FAILED: check SSL port 465 versus STARTTLS port 587.
- SMTP_CONNECTION_FAILED / SMTP_TIMEOUT: check host/port connectivity from the machine running Flask.
- SMTP_RECIPIENT_REFUSED / SMTP_SENDER_REFUSED / SMTP_MESSAGE_REJECTED: check provider mail logs, recipient address, sender permissions and sending/attachment limits. Raw provider responses are deliberately not shown to prevent data exposure.
- PDF_GENERATION_FAILED / INVOICE_DATA_INVALID: use the local dry-run check and verify invoice files and saved order structure.

If verification-code email is working from the same app, basic SMTP setup is already functioning; PDF dependencies, invoice data and attachment-specific delivery failures still need checking.

The code does not automatically resend failed invoices, alter employee recipients or reset stuck sending states. A timeout/disconnection may occur after a provider accepted a message; check the sending mailbox before retrying to avoid duplicates.

Validation: 49 automated server tests passed, including safe error classification and persisted/returned failure reasons. No live CBL/Hostinger credentials were available and no live email was sent during validation.
