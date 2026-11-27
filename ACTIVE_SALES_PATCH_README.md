CBL Staff Shop — Active Sales Dropdown Patch

Install
1. Stop Flask and back up app/static/shop.js.
2. Extract this ZIP into your existing project folder, overwriting app/static/shop.js.
3. Restart Flask and hard-refresh the shop page (Ctrl+F5).

Behavior
Only enabled sales whose ordering window is currently open appear in the shop sale selector. Opening time is inclusive; closing time is exclusive. Disabled, upcoming and expired sales are hidden. When none qualify, the selector is disabled and shows "No active sales available".

The page checks cached opening/closing times every second, refreshes sale availability from the server every 60 seconds, and refreshes when the tab becomes visible. Valid selections are preserved. If a selected sale becomes unavailable, its products, basket and checkout authorization are cleared. Products are never loaded without selecting a valid sale.

Scope
This patch changes only the shop JavaScript. Admin sale management, server ordering checks, database, .env and dependencies are unchanged. Apply on top of the previous cumulative shop patches; it includes the existing basket, pagination, invoice and feedback behavior.

Validation
JavaScript syntax check passed. DOM interaction checks passed for active-only options, opening/closing transitions, disabled sales, no-active-sales state, preserving valid selections, clearing invalid selections and avoiding catalogue loading before selection.
