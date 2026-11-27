# Admin setup loading patch

Stop Flask. Extract this archive into the project root (the folder containing wsgi.py), allowing the supplied files to replace their previous versions. No .env, database, order or product files are included.

The previous setup route checked the full current employee record for every directory entry before rendering the page. On a large directory this causes many sequential network calls, potentially resulting in very long requests or cancellation.

This patch loads directory candidates once and verifies only the selected administrator records before saving. Marlon's own session is reverified, and his initial setup identity, private setup token, one-time setup, and at-least-one-admin protections remain in effect. Non-eligible directory candidates cannot gain access.

Keep these CBL settings in your existing .env:
BAMBOOHR_PERMANENT_FIELD=employmentHistoryStatus
BAMBOOHR_PERMANENT_VALUES=Full-Time

Restart Flask. Sign in with a fresh email code if necessary. Open http://127.0.0.1:5000/setup directly. Select at least yourself if you should retain admin access, enter the BOOTSTRAP_TOKEN from .env, and submit once.

If the request is still canceled, capture whether GET or POST /setup is canceled and the matching Flask terminal output. A canceled browser request alone does not identify a server error. This patch removes the directory-wide eligibility loop, but individual BambooHR network calls may still take time or fail.

Regression tests verify a 501-candidate setup list requires only one directory lookup plus the current signed-in user's verification. Submitting checks only selected candidates and rejects inactive/non-permanent records before any administrator is saved.
