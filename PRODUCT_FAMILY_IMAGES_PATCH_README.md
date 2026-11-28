CBL Staff Shop — Product Family Images Patch

INSTALL
1. Stop the app. Back up app/static/shop.js, app/static/shop.css, app/templates/shop.html and app/templates/base.html.
2. Extract this ZIP into the existing project root, overwriting the included files and adding app/static/families/ plus the source manifest in docs/.
3. Restart the app and refresh the shop page (Ctrl+F5).
Apply to the current project with the earlier backend BIB/sale functionality. This bundle includes the latest category-aware family checkboxes and flavour/size controls. No database, .env, product price, stock, sale-rule or dependency changes are required.

WHAT CHANGED
Every one of the 27 catalogue families now has a bundled representative product/range image, shown beside its family checkbox and in its family heading. New online photographs supplement existing PCJ catalogue imagery; broken older external references were replaced for the family display.
All family images load from local /static/families/ files, avoiding runtime hotlinking. They are lazy-loaded. An image-error fallback displays the family name. Full family names remain available via label tooltips; short names and checkbox counts remain.
Category selection still limits the family checkbox list and its images. Selecting multiple families shows their combined products. Leaving all unchecked shows every family in that category. Search, alphabetical grouping and 30-card pagination remain in place.
Product cards keep their own product-specific photos and required flavour/size choices. Family-reference images do not replace a missing exact-SKU photo: Gin, Tequila, Whisky and Vodka contain multiple brands, while branded families can contain different flavours and packs. A family photo therefore illustrates the family rather than promising a specific bottle, pack or brand.

SOURCES
See docs/product_family_image_sources.json for each family image, source page, origin and dimensions. Family headings also include Image source links. The patch includes existing PCJ-sourced images and online images from brand sites and retailers, including Dragon Stout, Royal Jamaican, Loshusan, BevMo, Icon Megastore and others. Source credits do not transfer image ownership or constitute a reuse licence; replace any image with your company's approved brand artwork where required.
Original downloaded assets are bundled without altering the images. No generated replacement product images are used.

VALIDATION
All 27 files were decoded/verified as real images. JavaScript syntax passed. DOM interaction checks confirmed local images and source references for all 27 families, image-bearing checkboxes/headings under all five categories, multi-family filtering, reset-to-all behavior, 30-card page limits, required flavour/size selection with an exact-SKU basket addition, and active-sales filtering. No live order or email was submitted.
