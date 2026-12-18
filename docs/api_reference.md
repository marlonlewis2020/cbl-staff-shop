# API references

- BambooHR API-key authentication: https://documentation.bamboohr.com/docs/getting-started
- Employee directory lookup: https://documentation.bamboohr.com/reference/get-employees-directory
- Current employee fields: https://documentation.bamboohr.com/reference/get-employee
- Field aliases: https://documentation.bamboohr.com/reference/list-fields
- Graph Excel delegated permissions: https://learn.microsoft.com/en-us/graph/api/tablerowcollection-add?view=graph-rest-1.0
- Image sources: image_sources.json

The app uses BambooHR API-key data access and independent SMTP email-code verification. BambooHR OAuth/userInfo sign-in has been removed. Graph still uses delegated Microsoft authorization.

## Change requests

These routes require an active administrator or owner session and the employee
declaration. JSON POSTs require the existing `X-CSRFToken` header.

- `GET /admin/change-requests`: branded backlog and sprint workspace.
- `GET /admin/change-requests/data`: schema version, all requests and sprints,
  caller's owner flag, and today's date in Jamaica (used for sprint periods).
- `POST /admin/change-requests`: submit `title`, `details` and optionally
  `success_criteria` and `contact`. Returns the pending request with HTTP 201.
  Approval, planning and delivery fields cannot be set on submission.
- `POST /admin/change-requests/sprints` (owner only): `name` and `start_date`
  (`YYYY-MM-DD`); returns a 14-day sprint with HTTP 201. Overlap returns 409.
- `POST /admin/change-requests/<id>` (owner only): send the latest integer
  `version` and an `action`. A stale/missing version returns 409.
  - `approve`: pending only; supply `title`, `details`, `success_criteria`,
    `contact`, integer `priority` (1–5), nullable `sprint_id`, optional `assignee`.
  - `reject`: pending only; supply `decision_reason`.
  - `plan`: accepted/non-final only; same planning fields as approval.
  - `status`: accepted/non-final only; supply `status` and optional
    `completion_notes`. Notes are required for blocked/completed/cancelled.
    Starting requires a sprint; completion requires a prior start and a sprint.

Successful updates return the full versioned request, including activity history.
Invalid transitions/fields return 400, forbidden roles return 403, and unknown
request IDs return 404. The data endpoint is a read-only review source for authorized
developers/agents; all approval and delivery decisions remain owner-controlled.
