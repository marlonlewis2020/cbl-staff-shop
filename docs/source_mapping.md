# Source mapping

Source: Employee Product Credit Form - Dec 2026.xlsx.

## Catalogue

The Employee Credit Order Form uses New Price List lookups. Import uses rows 4–205 containing SKU codes (202 products). B = material code, C = description, E = Bottle price where numeric, G = category, H = pack quantity, I = Case price. The source's formulas use I for Case and E for Bottle. Other supporting price/deposit columns and the older Price LIst tab are not substituted into checkout prices. Each product retains source_row for review. Round decimal currency values to cents using ROUND_HALF_UP. Admin edits override the database catalogue without rewriting the source workbook.

## Sale fields

| Source field | Application field |
|---|---|
| Employee Name | Verified employee name |
| ID Number | Verified employee ID, not an editable checkout input |
| Date | Server timestamp in Jamaica time |
| Distribution Center | Validated collection centre selection |
| Pick Up Day | Admin-configured sale pickup date |
| Material Description / Code | Catalogue description and SKU snapshot |
| Quantity | Positive integer |
| UOM (Bottle/Case) | Only units with source prices |
| Unit Price / Total Price | Backend calculated cents |
| Sub Total / Grand Total | Sum of order lines; no added GCT/deposit |
| Employee Signature | Authenticated electronic deduction authorization name, wording, timestamp |
| P&C Officer | Admin official-field update |
| Customer Service Representative | Admin official-field update |
| Sales Order # | Admin official-field update |
| Physical pickup signature | Blank signature column in Pickup Sign-off report; admin records signed-sheet reference |

## Sale configuration

No arbitrary launch dates are inserted. Admin sets opening and closing timestamps, pickup date, maximum per-employee spend, SKU/quantity limits and payroll schedule. Initial form defaults are JMD 50,000, JMD 5,000 one-payment threshold and January–April 2027. The opening window is inclusive of opens_at and exclusive of closes_at. Restrictions apply across all orders for an employee in one sale.

## Payment and eligibility extensions

Sale-level policy now records allowed payment methods, employee-choice/enforced mode, enforced method, consecutive payroll months (1–6), optional one-payment threshold and minimum completed tenure months. COD has no payroll deductions. Zero minimum tenure allows all tenures within the existing active/permanent eligibility rule. Verified hire dates come from the current BambooHR employee record via the backend API key, not checkout inputs. Source December credit terms are retained as the initial admin form defaults; they can be changed per sale.
