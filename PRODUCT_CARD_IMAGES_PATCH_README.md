CBL Staff Shop — Product Card Images Patch

INSTALL
1. Stop the app. Back up the four shop files included in this ZIP.
2. Extract this ZIP into the existing project root, overwriting the included files and adding app/static/families/ and docs/product_family_image_sources.json.
3. Restart the app and refresh the shop page (Ctrl+F5).
The patch includes all 27 family images and the latest shop templates, JavaScript and CSS, so it can replace the preceding family-image UI patch. The earlier backend sale/BIB functionality must already be installed. No database, .env, dependency, price or sale-rule changes are required.

PRODUCT CARD IMAGES
Every current catalogue item now has an image in its product card. Where a product/size has its own image, the shop keeps it. Where a product image is missing, the card immediately uses the locally bundled family image. If an existing image URL fails to load, the card switches to that local family image and updates its caption/source link. If the local fallback also fails, it stops retrying and shows an accessible unavailable message.
Family images are representative: a Gin, Vodka, Rum, Tequila or Whisky photo may depict a different brand, while other family images may depict another flavour, size or pack. Such images are explicitly labelled "Family reference; brand, flavour, size and pack may differ." They are not passed off as exact SKU photos. Product-specific descriptions, material codes and prices remain authoritative.
Before selection, an available variant image is labelled as a range reference. Selecting a flavour/size updates the card using the selected product's image where available. Image source links follow the displayed product or family image. Original image notes are preserved for product-specific images. Existing product records are not rewritten.

PRESERVED FEATURES
Category-aware family checkboxes and their thumbnails; none selected means all families in the selected category; multiple selected families; alphabetical grouping; required flavour and size/pack selection; exact SKU/unit/price basket entries; basket quantity controls; active-sales-only dropdown; and maximum 30 general product cards per page.

FILES
app/static/shop.js
app/static/shop.css
app/templates/shop.html
app/templates/base.html
app/static/families/ (27 original image files)
docs/product_family_image_sources.json

SOURCES
Source pages and image origins remain documented in the manifest and linked in the interface. Images include PCJ catalogue references and online brand/retailer references. Source credits do not transfer image ownership or grant a reuse licence; company-approved replacement artwork can be substituted at the mapped local paths.

VALIDATION
JavaScript syntax passed. DOM rendering checks covered all 202 SKUs, product-image preference, labelled family-reference images for missing photos, photo elements on every page, automatic broken-photo fallback with updated caption/source, final unavailable fallback without repeated retries, category-aware images/filters, flavour and size selection, exact-SKU basket addition, active-sale filtering and max-30-card pagination. The 27 bundled files were previously decoded and verified as image files. No live email or order was submitted.
