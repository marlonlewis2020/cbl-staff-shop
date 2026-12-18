CBL Staff Shop — Celebration Brands Visual Refresh

INSTALL
1. Stop the app and back up app/templates/base.html and app/templates/shop.html.
2. Extract this ZIP into your existing project root. Overwrite the two templates and add the new brand-theme stylesheet and brand assets.
3. Restart the app and refresh the shop page (Ctrl+F5).
Apply after the previous shop functionality/image patches. Those existing shop.js, shop.css, common.js and product/family assets remain required. This visual patch adds a separate stylesheet after shop.css, so existing functional styling and JavaScript remain available. No .env, database, dependencies, sale rules or price changes are needed.

DESIGN
A CBL green, lime and gold palette with a warm cream canvas; a new Pepsi/Red Stripe hero using your exact supplied transparent PNG artwork; the supplied official CBL logo in the header; the wording "A Red Stripe and Pepsi Cola company"; a clearer header/footer; three short shopping steps; better-spaced sale and payment fields; family-filter chips and thumbnails; roomier product cards and selectors; a stronger basket panel; and consistent login, checkout and admin form styling.
The header uses CSS to display the symbol area of the supplied full CBL logo alongside readable site text. The image file is not edited. All three supplied images are copied byte-for-byte without recolouring, redrawing or background modification. System fonts are used; no third-party font service or new remote theme assets are required.
Responsive rules adjust the hero artwork, header navigation, filters, product grid, basket and forms for smaller screens. The theme includes keyboard focus styles, a skip-to-content link, reduced-motion support and print overrides.

PRESERVED
Category-aware multi-family checkbox filters; none-selected/all behavior; alphabetical product grouping; required flavour and size/pack choices; exact material codes and prices; image fallbacks; 30-card pagination; active-sale selection; basket quantity controls; checkout, orders and admin controls. The existing element IDs were retained and checked. Navigation uses the signed-in session on admin pages as well as the shop.

FILES
app/templates/base.html
app/templates/shop.html
app/static/brand-theme.css
app/static/brand/cbl-official-logo.png
app/static/brand/pepsi-product-set.png
app/static/brand/red-stripe-product-set.png

VALIDATION
All 75 server tests passed. Existing shop DOM interaction checks passed for category-aware families, photos, flavour/size selection, basket additions, image fallback behavior, active-sales filtering and pagination. Rendered-template checks confirmed every previous shop element ID remains, no duplicate IDs, correct company wording, successful local asset responses and the new stylesheet link. The supplied image files were checksum-verified as unchanged.
Automated Chromium rendering could not be completed in this environment. Desktop/mobile visual layout and overflow were therefore not browser-verified here. After installing, check the home page at desktop and phone widths, the family filters, a product-card flavour/size choice, checkout, login and admin forms. Test against your configured development environment before your normal production rollout.

ROLLBACK
Restore the two backed-up templates to remove the theme stylesheet link and new layout. The new CSS/brand assets can then be removed if desired. Existing shop data and JavaScript are unaffected.
