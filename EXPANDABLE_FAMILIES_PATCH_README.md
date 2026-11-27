CBL Staff Shop — Expandable Product Families Patch

INSTALL
1. Stop the app and back up app/static/shop.js and app/static/shop.css.
2. Extract this ZIP into the existing project root, overwriting those two files.
3. Restart the app and hard-refresh the shop page (Ctrl+F5).
Apply after the previous product-family/BIB and size-variant patches. This includes their latest shop JavaScript/CSS, but not their backend files.
No .env or database changes and no new dependencies are required.

BEHAVIOR
All families start collapsed when a sale is selected. Click a family heading to show its product cards. Opening another family automatically collapses the previously open family. Clicking an open family collapses it; zero or one family can be open.
The whole header, including its title and chevron, is clickable. Headers are native buttons supporting Tab, Enter and Space, with visible focus styling, aria-expanded and linked labelled product regions. Collapsed product controls are hidden from keyboard navigation.
Expanding/collapsing does not reset the basket or size/unit choices. The open family is preserved during a redraw while it remains on the current page. Search/category/page changes that remove that family collapse it. Selecting another sale resets the expanded family and existing shop selections, as before.
Families and general product cards remain alphabetically sorted. Existing pagination remains at 30 general product cards per page; the page shows headers for the families represented on that page. Families spanning pages repeat with a continued label. Header counts show the number of matching product cards on this page and the family total.
Size/pack selectors, exact SKU pricing, multiple-size basket entries, BIB separation and active-sales-only dropdown remain in place.

VALIDATION
JavaScript syntax check passed. DOM interaction checks passed for initial collapse, one-family exclusivity, header/chevron clicks, clicking again to collapse, ARIA links, selection preservation, redraw preservation, search/sale resets and behavior on all four current catalogue pages.
The previous size-variant and active-sales interaction checks also passed. Backend files are unchanged; no live email or order was submitted for validation.
