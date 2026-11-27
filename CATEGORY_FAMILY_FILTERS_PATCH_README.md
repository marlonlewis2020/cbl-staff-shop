CBL Staff Shop — Category-Aware Family Filters Patch

Install after CBL_Product_Family_Checkbox_Filters_Patch.zip.
1. Stop the app and back up app/static/shop.js.
2. Extract this ZIP into the project root, overwriting app/static/shop.js.
3. Restart the app and hard-refresh the browser (Ctrl+F5).
No database, .env, dependency or CSS changes are needed.

Selecting a category now shows only family checkboxes associated with sale-permitted products in that category. Counts also reflect that category. Choosing All categories restores the complete family list for the selected sale.
Family selections that remain available are retained; selections outside the new category are cleared. If no family remains selected, all products in that category are shown, subject to the search text. Search does not remove the family choices. Multiple family selections, pagination, basket contents and size choices continue to work.

Validation: JavaScript syntax passed. DOM interaction checks passed across Brewed, CSD, NCSD, Spirits and BIB, including counts, retaining valid selections, removing invalid selections, empty selections, multiple families, search and All categories. Size-variant and active-sale regression interaction checks also passed. Backend files are unchanged.
