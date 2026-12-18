from datetime import datetime
from zoneinfo import ZoneInfo
LOCATIONS = ['Head Office','Garmex','Kingston','Logic One','Ferry','Manchester','St Ann','Montego Bay','Annotto Bay','Savanna-La-Mar']
def now(): return datetime.now(ZoneInfo('America/Jamaica'))
def requires_validation(order):return order.get('source')=='admin_request' and not order.get('validated_at')
def schedule(total, months, threshold):
    periods = months[:1] if total <= threshold else months
    base, extra = divmod(total, len(periods))
    return [{'month': m, 'amount_cents': base + (i < extra)} for i,m in enumerate(periods)]

def pack_prices(prices):
    return {('Pack' if unit=='Case' else unit):prices.get('Pack',price) if unit=='Case' else price for unit,price in prices.items()}

def quote(items, catalog):
    if not isinstance(items,list) or not 1 <= len(items) <= 100: raise ValueError('Select between 1 and 100 product lines.')
    result=[]; seen=set()
    for x in items:
        sku=x.get('sku'); uom=x.get('uom'); quantity=x.get('quantity')
        if uom=='Case':uom='Pack'
        product=catalog.get(sku)
        if not product or uom not in product['prices']: raise ValueError('Invalid product or unit.')
        if type(quantity) is not int or not 1 <= quantity <= 100: raise ValueError('Quantity must be a whole number from 1 to 100.')
        if (sku,uom) in seen: raise ValueError('Duplicate product and unit.')
        seen.add((sku,uom)); price=product['prices'][uom]
        description=product['name']
        for field in ('flavour','size_pack'):
            value=product.get(field,'')
            if value and value.casefold() not in description.casefold():description+=' · '+value
        result.append({'sku':sku,'description':description,'uom':uom,'quantity':quantity,'unit_price_cents':price,'total_cents':price*quantity})
    return result, sum(x['total_cents'] for x in result)


def completed_months(hire_date, as_of):
    """Completed calendar months, using month-end anniversaries for short months."""
    from datetime import date
    from calendar import monthrange
    try:
        hired = date.fromisoformat(hire_date)
    except (ValueError, TypeError):
        raise ValueError('A verified BambooHR hire date is required for this sale.')
    if hired > as_of:
        raise ValueError('Employee hire date is in the future.')
    months = (as_of.year - hired.year) * 12 + as_of.month - hired.month
    anniversary_day = min(hired.day, monthrange(as_of.year, as_of.month)[1])
    return months - (as_of.day < anniversary_day)


def check_tenure(employee, sale, as_of):
    minimum = sale.get('minimum_tenure_months', 0)
    if minimum and completed_months(employee.get('hire_date'), as_of) < minimum:
        raise ValueError(f'This sale requires at least {minimum} completed month(s) of service.')


def payment_terms(sale, method, total, employee_name):
    allowed = sale.get('payment_methods', ['credit'])
    policy = sale.get('payment_selection', 'enforced')
    enforced = sale.get('enforced_payment_method', allowed[0])
    if policy == 'enforced':
        if method and method != enforced:
            raise ValueError('The sale requires the enforced payment method.')
        method = enforced
    elif method not in allowed:
        raise ValueError('Choose an allowed payment method.')
    if method not in allowed:
        raise ValueError('This payment method is not allowed.')
    declaration = (f'I {employee_name}, hereby declare and agree that all products purchased through the Employee Product Credit facility are strictly for my personal and household consumption. '
                   'I will not resell, trade or commercially distribute these products under any circumstances. '
                   'This request is subject to warehouse approval and stock availability. I agree that unavailable items may be removed or quantities reduced before approval, '
                   'provided the total decreases. My original authorization and any reductions will remain recorded. ')
    if method == 'cod':
        return {'method': 'cod', 'label': 'Cash on delivery / collection', 'schedule': [], 'credit_months': 0,
                'authorization': declaration + f'I agree to pay JMD {total/100:,.2f} on delivery or collection for this order.'}
    months = sale['payroll_months']
    payments = schedule(total, months, sale.get('single_payment_threshold_cents', 0))
    return {'method': 'credit', 'label': 'Salary deduction', 'schedule': payments, 'credit_months': len(payments),
            'authorization': declaration + 'No scheduled deduction will increase or move earlier as a result of a stock reduction. I authorize Celebration Brands Limited to deduct the total order amount as outlined in the schedule below. In the event that my employment is terminated or separated for any reason prior to the full settlement, I agree that any remaining balance becomes immediately due and payable, and I authorize the company to withhold the outstanding amount from my final salary, severance or any other final emolument.'}


SALE_CATEGORIES = ('BREWED', 'CSD', 'NCSD', 'SPIRITS', 'BIB')

def product_category(product):
    """Treat bag-in-box as its own category, including existing saved catalogues."""
    import re
    if not product.get('category_explicit') and re.search(r'\bBIB\d*\b|\bBAG[ -]IN[ -]BOX\b', str(product.get('name') or ''), re.I):
        return 'BIB'
    return str(product.get('category') or '').strip().upper()

def product_selection(data, catalog, existing_categories=()):
    """Normalize new sale selectors and preserve legacy material-code selections."""
    skus=data.get('allowed_skus',[])
    if not isinstance(skus,list) or any(not isinstance(sku,str) for sku in skus):
        raise ValueError('Choose valid products from the list.')
    mode=data.get('product_selection_mode') or ('products' if skus else 'all')
    if mode not in ['all','categories','products']:
        raise ValueError('Choose all products, categories or specific products.')
    if mode=='all':return dict(product_selection_mode='all',selected_categories=[],allowed_skus=[])
    if mode=='products':
        if not skus:raise ValueError('Select at least one product, or choose All products.')
        if any(sku not in catalog for sku in skus):raise ValueError('A selected product is unavailable. Remove it or choose another product.')
        return dict(product_selection_mode=mode,selected_categories=[],allowed_skus=list(dict.fromkeys(skus)))
    categories=data.get('selected_categories',[])
    if not isinstance(categories,list) or any(not isinstance(c,str) for c in categories):
        raise ValueError('Choose valid product categories.')
    categories=list(dict.fromkeys(c.strip().upper() for c in categories))
    known=set(SALE_CATEGORIES)|{product_category(p) for p in catalog.values()}|set(existing_categories)
    if not categories or any(not c or c not in known for c in categories):
        raise ValueError('Select at least one available product category.')
    return dict(product_selection_mode=mode,selected_categories=categories,allowed_skus=[])

def product_in_sale(product, sale):
    skus=sale.get('allowed_skus',[])
    mode=sale.get('product_selection_mode') or ('products' if skus else 'all')
    if mode=='all':return True
    if mode=='products':return product['sku'] in skus
    if mode=='categories':return product_category(product) in sale.get('selected_categories',[])
    return False
