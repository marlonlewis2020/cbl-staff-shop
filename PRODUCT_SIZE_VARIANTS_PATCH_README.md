CBL Staff Shop — Size Variants in Product Cards Patch

INSTALL
1. Stop the app and back up app/static/shop.js and app/static/shop.css.
2. Extract this ZIP into your existing project root, allowing those two files to be overwritten.
3. Restart the app and hard-refresh the shop page (Ctrl+F5).
Apply after CBL_Product_Families_BIB_Category_Patch.zip. This patch retains that patch's shop grouping and active-sales dropdown behavior. It does not contain its backend BIB category files, so install that preceding patch first.
No .env, database, server dependency or historical order changes are needed.

EMPLOYEE FLOW
General products now appear once, with a required size/pack selector in each card. No size is automatically chosen, including cards with only one available option. The Add button stays disabled until an option is selected.
For example, Pepsi has one card offering its permitted 20oz, 350ml, 500ml, 1.25L and 2L entries. Diet Pepsi and Pepsi Zero remain separate products. BIB remains a separate family/category. Different flavours and special ranges remain separate.
Size/pack options retain their original catalogue description AND material code so that packaging differences and duplicate-looking entries remain distinguishable. The selected variant reveals its material code, catalogue units-per-case, image/source where available, and order-unit prices. Units-per-case values are taken from the supplied catalogue; no missing volumes or pack details are invented.
Select a size/pack, select an order unit, and click Add selected size. To buy several sizes, choose and add each size in turn. Basket lines retain the exact variant SKU, quantity, order unit and price. Adding the same SKU/unit again increases that line's quantity. Case/bottle prices, sale restrictions and server-side limits continue to apply to their original material codes.
Chosen variants and order units survive filtering, page navigation and catalogue refresh while available. Changing sales clears card selections. A removed/unavailable selected variant requires a new selection.

SORTING AND PAGINATION
Alphabetical family and product-name ordering remains. Pagination now counts general-product cards rather than individual variant SKUs, with at most 30 cards per page. All available variants for one general product stay together in its card. A search by material code or size finds the card containing it; the selector still offers all sale-permitted variants of that product.
The supplied 202 entries currently form 111 cards. Future catalogue items use conservative name matching with explicit volume sizes removed. Unrecognized abbreviations or unusual future names may need an additional mapping in knownVariantNames in shop.js. Saved mappings only apply while the exact original product name still matches, avoiding stale labels after an admin renames/reuses a material code.

CHECKS
JavaScript syntax and DOM interaction checks passed for all 202 SKUs appearing exactly once in variant selectors, 30-card pagination, required selection, separate flavours/BIB, exact SKU and price, multiple sizes in the basket, quantity increments, remembered order units, unavailable variants and renamed-product fallback. Active-sale dropdown regression checks also passed. All 75 existing server tests passed. No real email was sent or live order submitted for validation.
