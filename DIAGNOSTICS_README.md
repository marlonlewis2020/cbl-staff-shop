# BambooHR login diagnostics patch

Stop Flask. Extract this archive into the project root (the folder containing wsgi.py and .env), allowing these code files to be replaced. It contains no .env, database, credentials, products or order records.

Run from the project root with your virtual environment activated:

    python diagnose_bamboohr.py marlonl@cbljm.co

This command reads the configured BambooHR API only. It does not send email, create codes or consume login rate limits. It reports email matching, API status, field availability and the permanent employment value. It never prints the API key or raw HTTP errors. If appropriate, it lists employment-related field metadata aliases for configuration review.

Interpret the output:
- BAMBOOHR_HTTP_401: check API key and company domain.
- BAMBOOHR_HTTP_403: check API-key owner access and directory sharing; check temporary API blocking.
- EMAIL_NOT_FOUND: exact work email is not in the published directory.
- DIRECTORY_EMAIL_UNAVAILABLE: directory sharing does not expose workEmail.
- ACTIVE_STATUS_UNAVAILABLE: status is blank or unreadable.
- EMPLOYEE_NOT_ACTIVE: current employee status is not Active.
- PERMANENT_FIELD_UNAVAILABLE: the configured field alias is wrong, blank or unreadable.
- PERMANENT_VALUE_MISMATCH: the returned value does not match BAMBOOHR_PERMANENT_VALUES.

The draft defaults BAMBOOHR_PERMANENT_FIELD to employmentHistoryStatus and BAMBOOHR_PERMANENT_VALUES to Permanent. Your tenant may use a different field/value. Only change them after confirming which field really identifies permanent employment. Do not classify Full-Time as permanent without confirming your company's policy/field semantics.

After fixing configuration, restart Flask. Wait out any login request cooldown and request one code. New server warnings include a safe reason code. Generic browser responses remain in place to avoid revealing employee eligibility publicly.

Chrome's /.well-known/appspecific/com.chrome.devtools.json 404 is unrelated.

Provider access cannot be tested without your local credentials. This patch has automated regression coverage; run python -m pytest -q if pytest is installed.
