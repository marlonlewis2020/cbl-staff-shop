CBL Staff Shop — Flavour & Size Selection Patch

INSTALL
1. Stop the app and back up the four included files.
2. Extract this ZIP into your existing project root, overwriting the included files.
3. Restart the app and refresh the shop page (Ctrl+F5).
Files: app/static/shop.js, app/static/shop.css, app/templates/shop.html, app/templates/base.html.
Apply to the current project after the previous backend family/BIB sale support. This bundle retains and includes the category-aware family-checkbox UI and size/pack UI; no accordion is reintroduced. Versioned asset URLs refresh cached JavaScript/CSS. No .env, database, dependency, price or historical order changes are needed.

EMPLOYEE FLOW
Recognized flavour variants now share one general product title. Employees explicitly choose a flavour, then choose one of that flavour's sale-permitted sizes/packs and its order unit. The Add button stays disabled until the required choices are made. Even where a sale offers only one mapped flavour, it must be selected explicitly.
Examples: Gatorade -> Orange / Fruit Punch / Grape / others; Tropicana -> Fruit Punch / Peach Papaya / others; Ciroc -> Original / Coconut / Redberry / Peach; Baileys -> Original / Strawberry / Colada. D&G soft-drink flavours, Smirnoff Ice, Rum Stripe, Royal Jamaican, Smirnoff Vodka, Crown Royal and Red Stripe also use flavour choices where mapped.
Changing flavour clears the selected size/pack, so an incompatible material code cannot remain selected. Only real flavour-size combinations in the current sale appear. Add one flavour/size, then select and add another to buy multiple combinations. Basket lines, invoices, sale limits and exports retain their original full descriptions, exact SKU, price, quantity and order unit. The size/pack choices retain original catalogue descriptions/material codes for packaging clarity.

DISTINCT PRODUCTS
Product ranges and formulations stay separate: Pepsi / Diet Pepsi / Pepsi Zero, Gatorade / Gatorade Energy, regular juice / 100% juice / explicitly labelled juice cocktail or juice drink, Red Stripe / Red Stripe Light, and spirit ages/grades/styles. Whisky label colours, tequila aging categories and similar product identities are not treated as flavours. BIB remains separate from bottled product categories.
Unflavoured products keep their existing size/pack selector without an unnecessary flavour field. Known catalogue flavour mappings are in knownFlavourNames in shop.js; future unknown product/flavour names remain separate rather than guessing their flavour. Mappings for original material codes only apply while the original product description matches, protecting renamed/reused codes.

FILTERS
Category-aware family checkboxes remain: choose multiple families, or leave all unchecked for all families in the chosen category. Size/flavour changes preserve the basket. Search includes original product descriptions and material codes. Filtering preserves selected flavours, sizes and order units while available. Selecting a new sale clears shop selections as before.
Alphabetical family/general-product sorting remains. Pagination stays at 30 general product cards per page; all flavours and sizes of each card stay together.

VALIDATION
75 server tests passed. JavaScript syntax and rendered Flask shop-template checks passed. DOM interaction checks covered all 202 catalogue SKUs exactly once through flavour/size combinations; required selections; dependent size availability; exact basket SKU/unit/price; multiple flavours; quantity increments; retained selections; restricted sales with a single available flavour/size; all five category-aware family filters; BIB separation; 30-card pagination; and active-sale filtering. No live order or email was submitted during validation.
