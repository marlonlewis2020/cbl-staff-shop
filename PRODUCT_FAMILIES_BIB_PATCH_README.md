CBL Staff Shop — Product Families & BIB Category Patch

INSTALLATION
1. Stop the web app and notification workers. Back up your project and database.
2. Extract this ZIP into the existing project root, allowing the included files to overwrite their previous versions.
3. Restart the app and workers, then hard-refresh the shop/admin pages (Ctrl+F5).
No .env changes, reseeding, database migration command or new dependencies are required.
Apply this patch after the preceding cumulative shop patches. The included shop.js also contains the active-sales-only dropdown change.

SHOP DISPLAY
Products are grouped under visible family headings. Families and product names are alphabetically sorted, case-insensitively, with natural numeric sorting and material-code tie breaking. Family names are derived from known product names. All 202 supplied catalogue items are covered; unrecognized future products appear under Other products until a family rule is added.
Families include Pepsi, D&G, BIB, Vodka, Tequila, Rum, Gin, Whisky, Ocean Spray, Gatorade, Red Stripe and others. BIB takes priority over brand, so Pepsi BIB appears in BIB. D&G rum appears in Rum rather than the D&G soft-drink family. Family names are also searchable.
Pagination remains a maximum of 30 products per page AFTER sorting/filtering. A family may span pages; its heading repeats with a continued label. Counts beside headings show the number on this page out of the matching family total.

BIB SALE CATEGORY — IMPORTANT
BIB is now independently selectable alongside Brewed, CSD, NCSD and Spirits in admin sale setup. Product editing also suggests BIB as a category.
Existing and new products with a BIB/BIB5 or Bag-in-box name are automatically treated as category BIB when the catalogue is loaded and during sale validation. This works with existing saved database products without reseeding or rewriting historical orders. Explicit category BIB is also supported.
CSD/NCSD-only category sales now EXCLUDE BIB. Edit any sale that should continue including these items and additionally select BIB. All-products sales still include BIB; specific-product sales retain their saved selections. Prices and historical order snapshots remain unchanged.
Backend category rules apply to catalogue visibility, quotations and order submission.

VALIDATION
72 existing server tests plus 3 new BIB tests passed. New tests cover old database products, new products, independent BIB sale selection and server rejection of excluded items.
JavaScript syntax and DOM interaction checks passed: all 202 products sorted/rendered exactly once across seven pages, max 30 items per page, family continuations, family search, BIB filtering and active-sale dropdown transitions.
DOM checks do not substitute for a visual check in your deployed browser.
