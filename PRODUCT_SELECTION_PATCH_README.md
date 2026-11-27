# Sale product selection patch

Replaces Included material codes with three selection methods:

1. All products: every active catalogue product, including products added later.
2. Choose categories: select one or more of Brewed, CSD, NCSD and Spirits. All active products in those categories are included, including future additions to those categories.
3. Choose specific products: search by name/code/category and tick individual products. Selections persist while searching. Select shown products and Clear selection support bulk editing. New products are not automatically added to a specific-product sale.

A summary shows how many products are currently included. Empty category or specific-product selections are rejected so an accidental empty choice cannot silently become All products. All products must be selected explicitly when that is intended.

## Install

Stop Flask, back up your current code/database, and extract this archive into the project root (the folder with wsgi.py), allowing included code files to replace previous versions. Restart Flask and refresh the browser with Ctrl+F5. No new packages or database migration are needed. No .env, database, source catalogue or images are included or overwritten.

This is a code patch for the existing employee shop after the order-management/invoice patch. It retains the latest shop sale gate, 30-product pagination, basket quantity editing, unit-control spacing, order deletion, first-admin setup and invoice email diagnostics. Existing SMTP/BambooHR settings remain unchanged.

## Use

Open Manage shop, load or create a sale, and go to section 4: Eligibility & product selection. Choose one of the three methods, make the desired selections and save sale settings. Product-specific quantity/spending limits remain in section 5; a limit does not itself add a product to the sale.

The server applies selection to the shop catalogue, quote and order endpoints. Employees cannot order excluded products by bypassing the UI. Admin product management remains independent of an open sale.

Legacy compatibility: saved sales with allowed_skus load as Specific products; an empty legacy list loads as All products. No saved sale is rewritten until an admin saves it. Existing order item and price snapshots remain unchanged.

Product categories are matched without letter-case/outer-space differences. If products use an unknown custom category, All products or Specific products can still include them; the category selector offers the requested four standard categories only.

## Validation

56 automated server tests passed, including category selection (single/multiple), individual products, all mode, legacy selections, empty/unknown selection validation, included-product ordering, excluded-product rejection and automatic inclusion of new products in selected categories.

DOM interaction checks passed for all/category/product modes, searchable selections, multi-category counts, saved/legacy loading, select-shown and clear actions, empty-choice validation, saved request payloads and the existing per-product-limit row editor. JavaScript syntax and template rendering checks passed. Browser visual sign-off and live external integrations remain to be verified in your deployment.
