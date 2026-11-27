CBL Staff Shop — Restore Category-Aware Family Filters

INSTALL
1. Stop the app. Back up the four files listed below.
2. Extract this ZIP into the existing project root, overwriting the included files.
3. Restart the app, then hard-refresh the shop page (Ctrl+F5).

Included files:
app/static/shop.js
app/static/shop.css
app/templates/shop.html
app/templates/base.html

This repair bundle restores the category-aware family checkboxes, their styling and the shop template together. Versioned script/stylesheet URLs request refreshed assets. Apply to the existing project with the earlier backend sale/BIB functionality installed. No .env, database, backend API, dependency or catalogue reseed changes are needed.

EXPECTED RESULT
After selecting a valid active sale, the shop shows category/search controls followed by Product families checkboxes. Selecting a category restricts the family choices and their counts to that category's sale-permitted products. All categories restores the full family list. Valid family selections are retained; irrelevant selections are cleared. No families checked means all available families in that category, subject to the current search. Multiple families can be selected at once.
Filters remain available even when search has no matches. Products still require a valid sale. Size/pack selection, basket controls, alphabetical ordering, short family names and 30-card pagination remain. The accordion interface is not restored.

CHECKS
75 server tests passed. Rendered Flask shop-template checks verified exactly one filter container and versioned assets. DOM interaction checks using that rendered page passed for all five categories, matching counts, preserving valid selections, clearing invalid selections, none-selected/all, multi-select, search and All categories. Size-variant and active-sale regression checks also passed.
