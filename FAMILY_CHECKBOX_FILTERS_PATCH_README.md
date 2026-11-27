CBL Staff Shop — Product Family Checkbox Filters Patch

INSTALL
1. Stop the app and back up app/static/shop.js and app/static/shop.css.
2. Extract this ZIP into your existing project root and overwrite those two files.
3. Restart the app and hard-refresh the shop page (Ctrl+F5).
Apply after the earlier family/BIB and size-variant patches. This replaces the expandable-family/accordion interface if installed; that accordion patch is not a prerequisite. The latest shop JavaScript/CSS is included, but backend BIB category files from the earlier patch are not repeated.
No .env/database changes, reseeding or dependencies are required.

BEHAVIOR
All family checkboxes are initially unchecked, showing every sale-permitted family. Check one or several families to show products belonging to any selected family. Uncheck the last checkbox, or click Show all families, to show all families again.
Search text and product category filters still apply alongside the family choices. If those combined filters find nothing, no products appear until the filters are adjusted. Family choices stay visible, so an empty search does not prevent clearing them.
The family choices cover the entire current sale, independent of pagination. Counts on checkboxes are counts of general product cards available in that sale, not sizes/SKUs and not search results. Only families actually available in the selected sale are offered.
There are no collapsible sections now: every matching product card on the current page is visible. Alphabetical family/general-product ordering and maximum 30 general product cards per page remain. Any family-checkbox change resets pagination to page 1.
Filtering preserves basket contents and chosen sizes/order units. These choices stay in the basket even while their family is hidden. A new sale resets family filters and shop selections. Unavailable family selections are discarded when refreshed catalogue data removes a family entirely.
Labels use short, recognizable names where clear: Mt Dew, D&G, BIB and 7UP; Other products is shortened to Other. Full brands such as Ocean Spray, Red Stripe and Royal Jamaican remain for clarity. Full family names are available in label/heading tooltips and the short names are searchable.
Existing required size/pack selections, variant-specific prices/material codes, BIB category separation and active-sale dropdown rules remain unchanged.

VALIDATION
JavaScript syntax check passed. DOM interaction checks passed for none-selected/all families, multi-family OR filtering, no accordion, short labels/tooltips/search, 30-card pagination, resetting pages, stable checkbox controls, basket and size preservation, search/category combinations, empty results, clear filters and sale reset.
Size-variant and active-sale regression interaction checks also passed. Backend files are unchanged. No live email or order was submitted.
