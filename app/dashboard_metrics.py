from calendar import monthrange
from collections import defaultdict
from datetime import date

from .domain import LOCATIONS
from .order_workflow import operational

# Approximate map positions; nearby markers are spread apart for readability.
LOCATION_MARKERS = {
    'Montego Bay': (119, 33), 'Savanna-La-Mar': (72, 90),
    'Manchester': (209, 130), 'St Ann': (277, 65),
    'Annotto Bay': (372, 79), 'Ferry': (335, 132),
    'Garmex': (354, 148), 'Logic One': (369, 127),
    'Head Office': (379, 154), 'Kingston': (395, 135),
}


def department(order):
    value = order['employee'].get('department')
    return value.strip() if isinstance(value, str) and value.strip() else 'Unknown'


def recorded_payments(order, through):
    refunded = sum(payment['amount_cents'] for payment in order.get('financial_refunds', [])
                   if date.fromisoformat(payment['at'][:10]) <= through)
    if order.get('payment_method') == 'cod':
        received = order.get('payment_received_at')
        return (order.get('cod_received_cents', order['total_cents'])
                if received and date.fromisoformat(received[:10]) <= through else 0) - refunded
    return sum(payment['amount_cents'] for payment in order.get('payroll_payments', [])
               if not payment.get('voided_at') and date.fromisoformat(payment['date']) <= through) - refunded


def recorded_balance(order, through):
    if date.fromisoformat(order.get('approved_at', order['order_date'])[:10]) > through:
        return 0
    total = order['total_cents'] + sum(adjustment['amount_cents'] for adjustment in order.get('financial_adjustments', [])
                                      if date.fromisoformat(adjustment['at'][:10]) > through)
    return total - recorded_payments(order, through)


def month_end(year, month):
    return date(year, month, monthrange(year, month)[1])


def popular_items(orders, group_by):
    counts = defaultdict(set)
    labels = {}
    for order in orders:
        group = order['location'] if group_by == 'location' else department(order)
        for line in order['lines']:
            unit = 'Pack' if line['uom'] == 'Case' else line['uom']
            key = (order['sale_id'], order['sale_name'], group, line['sku'], unit)
            counts[key].add(order['employee']['sub'])
            labels.setdefault(key, line['description'])
    groups = defaultdict(list)
    for key, employees in counts.items():
        sale_id, sale_name, group, sku, unit = key
        groups[(sale_id, sale_name, group)].append({
            'sku': sku, 'unit': unit, 'description': labels[key], 'employees': len(employees),
        })
    result = []
    for (_, sale_name, group), items in sorted(groups.items(), key=lambda entry: (entry[0][1].casefold(), entry[0][2].casefold(), entry[0][0])):
        highest = max(item['employees'] for item in items)
        for item in sorted((item for item in items if item['employees'] == highest), key=lambda item: (item['description'].casefold(), item['sku'], item['unit'])):
            result.append(dict(item, sale=sale_name, group=group))
    return result


def dashboard_metrics(orders, today):
    active = [order for order in orders if operational(order)]
    locations = []
    for location in LOCATIONS:
        matching = [order for order in active if order['location'] == location]
        x, y = LOCATION_MARKERS[location]
        locations.append({
            'name': location, 'x': x, 'y': y,
            'balance_cents': sum(recorded_balance(order, today) for order in matching),
            'participants': len({order['employee']['sub'] for order in matching}),
        })
    departments = sorted({department(order) for order in active}, key=str.casefold)
    monthly = []
    if active:
        first = min(date.fromisoformat(order['order_date'][:10]) for order in active)
        year, month = first.year, first.month
        while (year, month) <= (today.year, today.month):
            through = min(today, month_end(year, month))
            balances = defaultdict(int)
            for order in active:
                balances[department(order)] += recorded_balance(order, through)
            monthly.append({
                'month': f'{year:04d}-{month:02d}',
                'balances': [balances[name] for name in departments],
            })
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return {
        'participants': len({order['employee']['sub'] for order in active}),
        'balance_cents': sum(recorded_balance(order, today) for order in active),
        'locations': locations, 'departments': departments, 'monthly': monthly,
        'popular_location': popular_items(active, 'location'),
        'popular_department': popular_items(active, 'department'),
        'excluded_deleted': sum(bool(order.get('deleted_at')) for order in orders),
    }
