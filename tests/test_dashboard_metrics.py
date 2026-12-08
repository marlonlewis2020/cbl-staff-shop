from datetime import date

from app.dashboard_metrics import dashboard_metrics


def test_dashboard_metrics_count_people_and_recorded_balances():
    def order(subject, location, department, day, total, lines, **extra):
        return dict(employee={'sub': subject, 'department': department}, location=location,
                    order_date=day, total_cents=total, sale_id='sale', sale_name='Sale',
                    lines=[dict(sku=sku, description=sku, uom=unit) for sku, unit in lines], **extra)
    orders = [
        order('alice', 'Head Office', 'Finance', '2025-01-10', 10000, [('A', 'Case')],
              payment_method='credit', payroll_payments=[dict(date='2025-02-01', amount_cents=2000)]),
        order('alice', 'Head Office', 'Finance', '2025-02-10', 5000, [('A', 'Pack'), ('B', 'Bottle')]),
        order('alice', 'Manchester', 'Sales', '2025-02-15', 4000, [('A', 'Pack')],
              payment_method='cod', payment_received_at='2025-03-01T10:00:00'),
        order('bob', 'Manchester', None, '2025-01-01', 7000, [('B', 'Bottle')]),
        order('carol', 'Head Office', 'Sales', '2025-01-01', 9999, [('C', 'Bottle')],
              deleted_at='2025-01-02', deletion_requires_reconciliation=True),
    ]
    result = dashboard_metrics(orders, date(2025, 3, 15))
    assert result['participants'] == 2 and result['balance_cents'] == 20000
    locations = {item['name']: item for item in result['locations']}
    assert (locations['Head Office']['participants'], locations['Head Office']['balance_cents']) == (1, 13000)
    assert (locations['Manchester']['participants'], locations['Manchester']['balance_cents']) == (2, 7000)
    assert result['excluded_deleted'] == 1
    assert result['departments'] == ['Finance', 'Sales', 'Unknown']
    assert [row['balances'] for row in result['monthly']] == [
        [10000, 0, 7000], [13000, 4000, 7000], [13000, 0, 7000],
    ]
    head = [row for row in result['popular_location'] if row['group'] == 'Head Office']
    assert [(row['sku'], row['unit'], row['employees']) for row in head] == [('A', 'Pack', 1), ('B', 'Bottle', 1)]
    assert {row['group'] for row in result['popular_department']} == {'Finance', 'Sales', 'Unknown'}

    orders[0]['payroll_payments'][0]['voided_at'] = '2025-03-10'
    corrected = dashboard_metrics(orders, date(2025, 3, 15))
    assert corrected['balance_cents'] == 22000
    assert corrected['monthly'][1]['balances'][0] == 15000
