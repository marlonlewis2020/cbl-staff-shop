import json
import sqlite3
import threading
from copy import deepcopy
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from test_app import system, seed, sale, buy, acknowledge
from app.database import connect
from app.domain import now
from app.order_workflow import reduce_schedule


def saved(app, order_id):
    with connect(app.config['DB']) as db:
        return json.loads(db.execute('SELECT payload FROM orders WHERE id=?', (order_id,)).fetchone()[0])


def approve(client, order, quantity=None):
    lines = [dict(line_id=line['line_id'], quantity=line['quantity'] if quantity is None else quantity)
             for line in order['lines']]
    response = client.post('/admin/orders/' + order['id'] + '/review',
                           json=dict(action='approve', version=order['order_version'],
                                     lines=lines, reason='Warehouse stock checked'))
    assert response.status_code == 200, response.json
    return response.json


def shortage(client, order, quantity=1):
    response = client.post('/api/orders/' + order['id'] + '/pickup', json=dict(
        version=order['order_version'], answer='missing',
        missing=[dict(line_id=order['approved_lines'][0]['line_id'], quantity=quantity)]))
    assert response.status_code == 200, response.json
    return response.json


def resolve(client, order, action, **kwargs):
    return client.post('/admin/orders/' + order['id'] + '/discrepancies/' + order['discrepancies'][-1]['id'],
                       json=dict(version=order['order_version'], action=action, reason='Recorded test reference', **kwargs))


def test_submission_approval_snapshots_and_operational_reports(system):
    app, client = system
    seed(app)
    sale(client, single_payment_threshold_cents=500000)
    order = buy(client, quantity=3).json
    original = deepcopy(order)
    assert order['approval_state'] == 'pending'
    assert len(order['documents']) == 1
    proforma = client.get('/orders/' + order['id'] + '/invoice')
    assert proforma.status_code == 200 and b'PROFORMA' in proforma.data.upper()
    workbook = load_workbook(BytesIO(client.get('/admin/reports/orders.xlsx').data))
    assert workbook['Payroll Schedule'].max_row == 1
    assert workbook['Pickup Sign-off'].max_row == 1
    assert client.post('/admin/orders/' + order['id'], json={'confirm_pickup': True}).status_code == 409
    assert client.post('/admin/orders/' + order['id'] + '/payroll-payments', json={'action': 'record'}).status_code == 409
    assert client.post('/api/orders/' + order['id'] + '/pickup', json={'version': 1, 'answer': 'yes'}).status_code == 409
    approved = approve(client, order, quantity=1)
    assert approved['total_cents'] == order['lines'][0]['unit_price_cents']
    assert len(approved['payments']) == len(order['payments']) == 4
    assert all(new['month'] == old['month'] and new['amount_cents'] <= old['amount_cents']
               for new, old in zip(approved['payments'], order['payments']))
    assert sum(p['amount_cents'] for p in approved['payments']) == approved['total_cents']
    assert approved['authorization'] == original['authorization']
    assert approved['original_lines'] == original['lines']
    assert approved['documents'][0] == original['documents'][0]
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT total FROM orders WHERE id=?', (order['id'],)).fetchone()[0] == approved['total_cents']
    assert client.get('/admin/orders/' + order['id'] + '/review').status_code == 200
    assert client.get('/orders/' + order['id'] + '/pickup').status_code == 200
    workbook = load_workbook(BytesIO(client.get('/admin/reports/orders.xlsx').data))
    assert workbook['Payroll Schedule'].max_row == 5
    assert workbook['Pickup Sign-off'].max_row == 2
    assert client.post('/admin/orders/' + order['id'] + '/review', json={
        'version': 1, 'action': 'approve', 'reason': 'stale', 'lines': []}).status_code == 409


def test_review_table_respects_report_filters(system):
    app, client = system
    seed(app)
    sale(client)
    pending = buy(client).json
    other = approve(client, buy(client, key=str(uuid4())).json)
    other['location'] = 'Garmex'
    other['sale_id'] = 'other-sale'
    other['discrepancies'] = [{'status': 'pending'}]
    with sqlite3.connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(other), other['id']))

    def reviews(**filters):
        response = client.get('/admin/reports', query_string=filters)
        assert response.status_code == 200
        return response.get_data(as_text=True).split('<table id="report-reviews">', 1)[1].split('</table>', 1)[0]

    all_reviews = reviews()
    assert pending['id'] in all_reviews and 'Warehouse approval pending' in all_reviews
    assert other['id'] in all_reviews and 'Pickup discrepancy / reconciliation pending' in all_reviews
    assert pending['id'] in reviews(sale_id='test-sale', location='Head Office', view='active')
    assert other['id'] not in reviews(sale_id='test-sale', location='Head Office', view='active')
    assert other['id'] in reviews(sale_id='other-sale', location='Garmex')
    assert pending['id'] not in reviews(view='deleted')
    assert other['id'] not in reviews(view='deleted')


def test_sharepoint_table_exposes_order_filters_and_preserves_sync_gate(system):
    app, client = system
    seed(app)
    sale(client)
    pending = buy(client).json
    approved = approve(client, buy(client, key=str(uuid4())).json)
    pending.update(sale_id='other-sale', sale_name='Other sale')
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("UPDATE orders SET payload=?,sync_status='pending' WHERE id=?", (json.dumps(pending), pending['id']))
        db.execute("UPDATE orders SET sync_status='pending' WHERE id=?", (approved['id'],))
    html = client.get('/admin').get_data(as_text=True)
    assert 'id="sharepoint-sale"' in html and 'id="sharepoint-status"' in html and 'id="sharepoint-search"' in html
    table = html.split('<table id="sharepoint-orders">', 1)[1].split('</table>', 1)[0]
    assert 'data-sale-id="other-sale" data-status="awaiting_approval_or_inactive"' in table
    assert 'data-sale-id="test-sale" data-status="pending"' in table
    assert pending['id'] in table and approved['id'] in table
    assert f'data-sync="{approved["id"]}"' in table and f'data-sync="{pending["id"]}"' not in table


def test_approval_report_filter_applies_to_reports_exports_and_bulk_actions(system):
    app, client = system
    seed(app)
    sale(client)
    pending = buy(client).json
    approved = approve(client, buy(client, key=str(uuid4())).json)
    legacy = deepcopy(approved)
    legacy.update(id='legacy-order', order_status='Submitted')
    legacy.pop('workflow_version')
    legacy.pop('approval_state')
    deleted_legacy = deepcopy(legacy)
    deleted_legacy.update(id='deleted-legacy', deleted_at='2026-01-01', order_status='Deleted')
    cancelled = deepcopy(pending)
    cancelled.update(id='cancelled-order', approval_state='cancelled', order_status='Cancelled')
    deleted = deepcopy(approved)
    deleted.update(id='deleted-approved', deleted_at='2026-01-01', order_status='Deleted')
    with sqlite3.connect(app.config['DB']) as db:
        for order in (legacy, deleted_legacy, cancelled, deleted):
            db.execute('INSERT INTO orders(id,employee,campaign,total,payload) VALUES(?,?,?,?,?)',
                       (order['id'], order['employee']['sub'], order['sale_id'], order['total_cents'], json.dumps(order)))

    def report_ids(**filters):
        response = client.get('/admin/reports', query_string=filters)
        assert response.status_code == 200
        table = response.get_data(as_text=True).split('<table id="report-orders">', 1)[1].split('</table>', 1)[0]
        return {order['id'] for order in (pending, approved, legacy, deleted_legacy, cancelled, deleted) if order['id'] in table}

    assert report_ids() == {o['id'] for o in (pending, approved, legacy, deleted_legacy, cancelled, deleted)}
    assert report_ids(approval='pending') == {pending['id']}
    assert report_ids(approval='approved') == {approved['id'], legacy['id'], deleted['id'], deleted_legacy['id']}
    assert report_ids(approval='approved', view='active', sale_id='test-sale', location='Head Office') == {approved['id'], legacy['id']}
    assert report_ids(approval='approved', view='deleted') == {deleted['id'], deleted_legacy['id']}
    assert report_ids(approval='pending', view='deleted') == set()
    page = client.get('/admin/reports', query_string={'approval': 'pending'}).get_data(as_text=True)
    assert 'value="pending" selected' in page and 'approval=pending' in page

    for path in ('/admin/export.xlsx', '/admin/reports/orders.xlsx'):
        workbook = load_workbook(BytesIO(client.get(path, query_string={'approval': 'pending', 'view': 'all'}).data))
        assert [row[0] for row in list(workbook['Orders'].values)[1:]] == [pending['id']]
        assert workbook['Pickup Sign-off'].max_row == 1
    workbook = load_workbook(BytesIO(client.get('/admin/reports/payments.xlsx', query_string={'approval': 'approved'}).data))
    assert {row[4] for row in list(workbook['Payment Terms'].values)[1:]} == {approved['id'], legacy['id'], deleted['id'], deleted_legacy['id']}
    workbook = load_workbook(BytesIO(client.get('/admin/reports/orders.xlsx', query_string={'approval': 'approved'}).data))
    assert {row[0] for row in list(workbook['Orders'].values)[1:]} == {approved['id'], legacy['id'], deleted['id'], deleted_legacy['id']}
    assert load_workbook(BytesIO(client.get('/admin/reports/pickup.xlsx', query_string={'approval': 'pending'}).data)).active.max_row == 1
    pickup_page = client.get('/admin/reports/pickup', query_string={'approval': 'pending'}).get_data(as_text=True)
    assert 'Approval filter: Pending orders.' in pickup_page
    assert 'name="approval" value="pending"' in pickup_page and 'approval=pending' in pickup_page
    assert 'No pickup items match these filters.' in pickup_page
    assert client.get('/admin/reports', query_string={'approval': 'unknown'}).status_code == 400
    assert batch(client, 'delete', [pending], approval='approved').status_code == 409
    assert saved(app, pending['id']) == pending


def test_report_metrics_and_sales_history_follow_all_shared_filters(system):
    app, client = system
    seed(app)
    sale(client)
    sale(client, id='other-sale', name='Other sale')
    sale(client, id='empty-sale', name='Empty sale')
    pending = buy(client).json
    pending['employee'].update(sub='pending-1', department='Finance')
    second = deepcopy(pending)
    second.update(id='pending-2')
    second['employee']['sub'] = 'pending-2'
    deleted = deepcopy(pending)
    deleted.update(id='deleted-order', deleted_at='2026-01-01')
    deleted['employee'].update(sub='deleted-person', department='Deleted department')
    approved = deepcopy(pending)
    approved.update(id='approved-order', approval_state='approved', approved_at=approved['order_date'],
                    sale_id='other-sale', sale_name='Other sale', location='Garmex')
    approved['employee'].update(sub='approved-person', department='Other department')
    with sqlite3.connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(pending), pending['id']))
        for order in (second, deleted, approved):
            db.execute('INSERT INTO orders(id,employee,campaign,total,payload) VALUES(?,?,?,?,?)',
                       (order['id'], order['employee']['sub'], order['sale_id'], order['total_cents'], json.dumps(order)))

    def report(**filters):
        response = client.get('/admin/reports', query_string=filters)
        assert response.status_code == 200
        page = response.get_data(as_text=True)
        chart = json.loads(page.split('<script id="dashboard-chart-data" type="application/json">', 1)[1].split('</script>', 1)[0])
        popular = page.split('data-popular="location"', 1)[1].split('</table>', 1)[0]
        history = page.split('<h2>Sales history</h2>', 1)[1].split('</table>', 1)[0]
        orders = page.split('<table id="report-orders">', 1)[1].split('</table>', 1)[0]
        return page, chart, popular, history, orders

    page, chart, popular, history, _ = report()
    assert 'Participating employees · matching orders</small><h2>4</h2>' in page
    assert 'JMD 14,720.00' in page
    assert set(chart['departments']) == {'Finance', 'Deleted department', 'Other department'}
    assert 'Test sale</td><td>Head Office' in popular and '<td>3</td>' in popular
    assert 'Empty sale' in history

    page, chart, popular, history, orders = report(
        sale_id='test-sale', location='Head Office', view='active', approval='pending')
    assert 'Participating employees · matching orders</small><h2>2</h2>' in page
    assert 'JMD 7,360.00' in page
    assert chart['departments'] == ['Finance'] and chart['monthly'][-1]['balances'] == [736000]
    assert 'Head Office' in popular and '<td>2</td>' in popular
    assert 'Other sale' not in history and 'Empty sale' not in history
    assert pending['id'] in orders and second['id'] in orders and deleted['id'] not in orders
    assert 'data-map-detail="Garmex' not in page

    page, chart, popular, history, orders = report(
        sale_id='other-sale', location='Garmex', view='active', approval='approved')
    assert 'Participating employees · matching orders</small><h2>1</h2>' in page
    assert chart['departments'] == ['Other department'] and 'Garmex' in popular
    assert approved['id'] in orders and pending['id'] not in orders
    assert 'Other sale' in history and 'Test sale' not in history
    assert 'data-map-detail="Head Office' not in page

    page, chart, popular, history, orders = report(view='deleted')
    assert 'Participating employees · matching orders</small><h2>1</h2>' in page
    assert chart['departments'] == ['Deleted department'] and 'Head Office' in popular
    assert deleted['id'] in orders and pending['id'] not in orders and 'Other sale' not in history

    page, chart, popular, history, _ = report(view='deleted', approval='approved')
    assert 'Participating employees · matching orders</small><h2>0</h2>' in page
    assert not chart['departments'] and 'No orders match these filters.' in popular
    assert 'No sales match these filters.' in history


@pytest.mark.parametrize('bad_quantity', [-1, 4, True, 1.5])
def test_approval_rejects_increases_invalid_quantities_atomically(system, bad_quantity):
    app, client = system
    seed(app); sale(client)
    order = buy(client, quantity=3).json
    response = client.post('/admin/orders/' + order['id'] + '/review', json=dict(
        version=1, action='approve', reason='stock',
        lines=[dict(line_id=order['lines'][0]['line_id'], quantity=bad_quantity)]))
    assert response.status_code == 400
    assert saved(app, order['id']) == order


def test_preview_does_not_save_and_catalogue_changes_do_not_reprice(system):
    app, client = system
    seed(app); sale(client)
    order = buy(client, quantity=2).json
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("UPDATE products SET deleted=1 WHERE sku='AA583001'")
    body = dict(version=1, action='preview', lines=[dict(line_id=order['lines'][0]['line_id'], quantity=1)])
    result = client.post('/admin/orders/' + order['id'] + '/review', json=body)
    assert result.status_code == 200
    assert result.json['total_cents'] == order['total_cents'] // 2
    assert saved(app, order['id']) == order
    approved = approve(client, order, quantity=1)
    assert approved['total_cents'] == result.json['total_cents']


def test_single_order_default_cancellation_release_and_policy_warning(system):
    app, client = system
    seed(app)
    settings = sale(client)
    settings.pop('order_policy')
    settings['id'] = 'default-sale'
    assert client.post('/admin/sales', json=settings).json['order_policy'] == 'one'
    sale(client, order_policy='one')
    order = buy(client).json
    assert buy(client, key=str(uuid4())).status_code == 400
    cancelled = approve(client, order, quantity=0)
    assert cancelled['approval_state'] == 'cancelled'
    assert cancelled['total_cents'] == 0
    assert buy(client, key=str(uuid4())).status_code == 201
    settings = sale(client, order_policy='multiple')
    changed = dict(settings, order_policy='one')
    assert client.post('/admin/sales', json=changed).status_code == 409
    impact = client.get('/admin/sales/test-sale/order-policy-impact').json
    assert impact['affected_employees'] == 1
    assert client.post('/admin/sales', json=dict(changed, confirm_order_policy_change=True)).status_code == 200


def test_single_order_concurrent_submission_and_idempotent_retry(system):
    app, client = system
    seed(app); sale(client, order_policy='one')
    items = [dict(sku='AA583001', uom='Pack', quantity=1)]
    quote = client.post('/api/quote', json=dict(sale_id='test-sale', items=items)).json
    body = dict(sale_id='test-sale', items=items, location='Head Office', authorize=True,
                quoted_total_cents=quote['total_cents'], quote_token=quote['quote_token'])
    with client.session_transaction() as session:
        session_data = dict(session)
    barrier = threading.Barrier(2)
    results = []
    def submit():
        other = app.test_client()
        with other.session_transaction() as session:
            session.update(session_data)
        barrier.wait()
        result = other.post('/api/orders', json=dict(body, request_id=str(uuid4())))
        results.append(result)
    threads = [threading.Thread(target=submit) for _ in range(2)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=20)
    assert sorted(result.status_code for result in results) == [201, 400]
    successful = next(result.json for result in results if result.status_code == 201)
    retry = client.post('/api/orders', json=dict(body, request_id=successful['id']))
    assert retry.status_code == 200
    assert len(retry.json['documents']) == 1


def test_approved_cancellation_releases_slot_only_after_explicit_reconciliation(system):
    app, client = system
    seed(app); sale(client, order_policy='one')
    order = approve(client, buy(client).json)
    deleted = client.post('/api/orders/' + order['id'] + '/delete', json={'reason': 'Cancel request'}).json
    assert deleted['deletion_requires_reconciliation']
    assert buy(client, key=str(uuid4())).status_code == 400
    assert client.get('/admin/orders/' + order['id'] + '/review').status_code == 200
    body = dict(version=deleted['order_version'], reason='Invoice void and warehouse release checked',
                confirm_reconciled=True)
    response = client.post('/admin/orders/' + order['id'] + '/reconcile-cancellation', json=body)
    assert response.status_code == 200 and not response.json['deletion_requires_reconciliation']
    assert buy(client, key=str(uuid4())).status_code == 201


def test_shortages_replacement_rejection_and_no_automatic_balance_change(system):
    app, client = system
    seed(app); sale(client)
    order = approve(client, buy(client, quantity=3).json)
    order = shortage(client, order, quantity=1)
    original_total = order['total_cents']
    assert resolve(client, order, 'replace').status_code == 200
    order = saved(app, order['id'])
    assert order['total_cents'] == original_total
    assert order['documents'][-1]['kind'] == 'update'
    assert client.post('/admin/orders/' + order['id'], json={
        'confirm_pickup': True, 'collection_signature_reference': 'Sheet'}).status_code == 409
    response = resolve(client, order, 'fulfilled')
    assert response.status_code == 200
    order = response.json
    order = shortage(client, order, quantity=1)
    response = resolve(client, order, 'reject')
    assert response.status_code == 200
    assert response.json['total_cents'] == original_total
    assert client.get('/admin/orders/' + order['id'] + '/review').status_code == 200


def test_credit_and_actual_refund_reconciliation_preserve_final_invoice(system):
    app, client = system
    seed(app); sale(client, payment_methods=['cod'], enforced_payment_method='cod')
    order = approve(client, buy(client, quantity=2).json)
    original_invoice = deepcopy(order['documents'][-1])
    assert client.post('/admin/orders/' + order['id'], json={
        'cod_payment_received': True, 'payment_reference': 'Receipt 1'}).status_code == 200
    order = shortage(client, saved(app, order['id']))
    response = resolve(client, order, 'credit')
    assert response.status_code == 200, response.json
    order = response.json
    assert order['reconciliation_required']
    assert order['total_cents'] == order['original_total_cents'] // 2
    assert order['documents'][1] == original_invoice
    credit = order['documents'][-1]
    assert credit['snapshot']['order_version'] == order['order_version']
    assert credit['snapshot']['credit_for_invoice'] == original_invoice['number']
    assert resolve(client, order, 'reconciled', refund_amount_cents=0).status_code == 409
    refund = order['discrepancies'][-1]['refund_due_cents']
    response = resolve(client, order, 'reconciled', refund_amount_cents=refund)
    assert response.status_code == 200, response.json
    assert not response.json['reconciliation_required']
    assert response.json['financial_refunds'][0]['amount_cents'] == refund
    from app.dashboard_metrics import recorded_balance
    assert recorded_balance(response.json, now().date()) == 0


def test_shortage_validation_permissions_and_credit_without_prior_processing(system):
    app, client = system
    seed(app); sale(client)
    order = approve(client, buy(client, quantity=2).json)
    for missing in [[], [dict(line_id='other', quantity=1)],
                    [dict(line_id=order['lines'][0]['line_id'], quantity=3)]]:
        response = client.post('/api/orders/' + order['id'] + '/pickup', json={
            'version': order['order_version'], 'answer': 'missing', 'missing': missing})
        assert response.status_code == 400
    order = shortage(client, order, quantity=1)
    response = resolve(client, order, 'credit')
    assert response.status_code == 200, response.json
    assert not response.json.get('reconciliation_required')
    assert response.json['total_cents'] == order['total_cents'] // 2
    with client.session_transaction() as session:
        session['user'] = dict(sub='OTHER', name='Other')
    assert client.get('/admin/orders/' + order['id'] + '/review').status_code == 403
    assert client.post('/api/orders/' + order['id'] + '/pickup', json={}).status_code == 404


def test_legacy_is_preserved_until_explicit_review(system):
    app, client = system
    seed(app); settings = sale(client)
    new = buy(client).json
    legacy = {key: value for key, value in new.items() if key not in (
        'workflow_version', 'order_version', 'approval_state', 'documents', 'current_document_id')}
    with connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(legacy), legacy['id']))
        settings.pop('order_policy')
        db.execute('UPDATE sales SET payload=? WHERE id=?', (json.dumps(settings), settings['id']))
    assert saved(app, new['id']) == legacy
    assert client.post('/admin/sales', json=settings).json['order_policy'] == 'multiple'
    response = client.post('/admin/orders/' + new['id'] + '/review', json={
        'action': 'review_legacy', 'version': 0, 'reason': 'Explicit review'})
    assert response.status_code == 200, response.json
    assert response.json['legacy_original'] == legacy
    assert response.json['approval_state'] == 'pending'


def batch(client, action, orders, **filters):
    return client.post('/admin/reports/orders/bulk', query_string=filters, json=dict(
        action=action, reason='Warehouse batch checked',
        orders=[dict(id=order['id'], version=order.get('order_version', 0)) for order in orders]))


def test_bulk_approval_preserves_authorization_and_only_changes_selected_filtered_orders(system):
    app, client = system
    seed(app); sale(client)
    orders = [buy(client, key=str(uuid4()), quantity=2).json for _ in range(4)]
    with connect(app.config['DB']) as db:
        orders[2]['location'] = 'Garmex'
        orders[3]['sale_id'] = 'other-sale'
        for order in orders[2:]:
            db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    response = batch(client, 'approve', orders[:2], sale_id='test-sale', location='Head Office', view='active')
    assert response.status_code == 200, response.json
    assert response.json == dict(count=2, reconciliation_count=0)
    for original in orders[:2]:
        order = saved(app, original['id'])
        assert order['approval_state'] == 'approved'
        assert order['approved_by'] == 'DEMO'
        for field in ('lines', 'total_cents', 'payments', 'authorized_payments', 'authorization'):
            assert order[field] == original[field]
        assert order['documents'][0] == original['documents'][0]
        assert order['documents'][-1]['kind'] == 'invoice'
        assert order['documents'][-1]['snapshot']['order_version'] == order['order_version']
    for order in orders[2:]:
        assert saved(app, order['id']) == order
    assert batch(client, 'approve', orders[:2]).status_code == 409
    assert len(saved(app, orders[0]['id'])['documents']) == 2


def test_bulk_deletion_preserves_history_and_flags_processed_orders(system):
    app, client = system
    seed(app); sale(client)
    pending = buy(client).json
    approved = approve(client, buy(client, key=str(uuid4())).json)
    response = batch(client, 'delete', [pending, approved], view='all')
    assert response.status_code == 200, response.json
    assert response.json == dict(count=2, reconciliation_count=1)
    for original in (pending, approved):
        order = saved(app, original['id'])
        assert order['deleted_by'] == 'DEMO'
        assert order['deletion_reason'] == 'Warehouse batch checked'
        assert order['documents'] == original['documents']
        assert order['deletion_requires_reconciliation'] == (original == approved)
    with connect(app.config['DB']) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='delete_order'").fetchone()[0] == 2
    assert batch(client, 'delete', [pending, approved]).status_code == 409


@pytest.mark.parametrize('filters', [
    dict(sale_id='other-sale'), dict(location='Garmex'), dict(view='deleted')])
def test_bulk_rejects_orders_outside_applied_filters_without_changes(system, filters):
    app, client = system
    seed(app); sale(client)
    order = buy(client).json
    response = batch(client, 'delete', [order], **filters)
    assert response.status_code == 409
    assert saved(app, order['id']) == order


@pytest.mark.parametrize('action', ['approve', 'delete'])
def test_bulk_rolls_back_earlier_orders_audit_and_document_jobs_when_later_order_is_blocked(system, action):
    app, client = system
    seed(app); sale(client)
    first = buy(client).json
    second = buy(client, key=str(uuid4())).json
    if action == 'delete':
        second = shortage(client, approve(client, second))
    with connect(app.config['DB']) as db:
        first['demo'] = False
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(first), first['id']))
        if action == 'approve':
            db.execute("UPDATE orders SET sync_status='synced' WHERE id=?", (second['id'],))
        counts = [db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                  for table in ('audit', 'notification_jobs')]
    response = batch(client, action, [first, second])
    assert response.status_code == 409, response.json
    assert saved(app, first['id']) == first
    assert saved(app, second['id']) == second
    with connect(app.config['DB']) as db:
        assert [db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                for table in ('audit', 'notification_jobs')] == counts


def test_bulk_validates_selection_versions_legacy_and_admin_access(system):
    app, client = system
    assert client.post('/admin/reports/orders/bulk', json={}).status_code == 403
    seed(app); sale(client)
    order = buy(client).json
    good = dict(id=order['id'], version=order['order_version'])
    invalid = [
        ([], 400), ([good, good], 400),
        ([dict(good, version=True)], 409), ([dict(good, version=0)], 409),
        ([dict(good, id='missing-order')], 409)]
    for entries, status in invalid:
        response = client.post('/admin/reports/orders/bulk', json=dict(
            action='approve', orders=entries, reason='Batch test'))
        assert response.status_code == status
        assert saved(app, order['id']) == order
    assert client.post('/admin/reports/orders/bulk', json=dict(
        action='approve', orders=[good], reason=' ')).status_code == 400
    legacy = {key: value for key, value in order.items()
              if key not in ('workflow_version', 'order_version', 'approval_state')}
    with connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(legacy), legacy['id']))
    assert batch(client, 'approve', [legacy]).status_code == 409
    assert saved(app, order['id']) == legacy
    assert batch(client, 'delete', [legacy]).status_code == 200


def test_reports_offer_selection_only_for_active_orders_matching_filters(system):
    from html.parser import HTMLParser
    app, client = system
    seed(app); sale(client)
    pending = buy(client).json
    approved = approve(client, buy(client, key=str(uuid4())).json)
    deleted = buy(client, key=str(uuid4())).json
    elsewhere = buy(client, key=str(uuid4())).json
    assert batch(client, 'delete', [deleted]).status_code == 200
    with connect(app.config['DB']) as db:
        elsewhere['location'] = 'Garmex'
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(elsewhere), elsewhere['id']))
    class Selection(HTMLParser):
        def __init__(self):
            super().__init__()
            self.boxes = {}
        def handle_starttag(self, tag, attributes):
            attributes = dict(attributes)
            if tag == 'input' and 'data-select-order' in attributes:
                self.boxes[attributes['data-select-order']] = attributes
    parsed = Selection()
    parsed.feed(client.get('/admin/reports', query_string=dict(
        sale_id='test-sale', location='Head Office', view='all')).get_data(as_text=True))
    assert set(parsed.boxes) == {pending['id'], approved['id']}
    assert parsed.boxes[pending['id']]['data-pending'] == 'true'
    assert parsed.boxes[approved['id']]['data-pending'] == 'false'
    assert parsed.boxes[approved['id']]['data-version'] == str(approved['order_version'])
    parsed = Selection()
    parsed.feed(client.get('/admin/reports?view=deleted').get_data(as_text=True))
    assert parsed.boxes == {}


def test_restore_cancels_queued_documents_and_requires_admin_review_of_uncertain_delivery(system):
    from app.order_documents import issue_document
    app, client = system
    seed(app); sale(client)
    order = buy(client).json
    with connect(app.config['DB']) as db:
        db.begin_write()
        db.execute("INSERT INTO settings VALUES('owners','[\"DEMO\"]')")
        order['demo'] = False
        interrupted = issue_document(db, order, 'proforma', 'DEMO', 'Interrupted delivery test')
        order['document_deliveries'][interrupted]['status'] = 'sending'
        queued = issue_document(db, order, 'update', 'DEMO', 'Queued update test')
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    before_documents = deepcopy(order['documents'])
    backup = client.get('/admin/database/backup')
    assert backup.status_code == 200
    restored = client.post('/admin/database/restore', data={
        'confirmation': 'RESTORE', 'backup': (BytesIO(backup.data), 'backup.sqlite')})
    assert restored.status_code == 302
    acknowledge(client); client.post('/auth/demo')
    order = saved(app, order['id'])
    assert order['documents'] == before_documents
    assert order['document_deliveries'][interrupted]['status'] == 'uncertain'
    assert order['document_deliveries'][queued]['status'] == 'skipped'
    assert b'Provider result' in client.get('/admin/orders/' + order['id'] + '/review').data
    url = '/admin/orders/' + order['id'] + '/document-deliveries/' + interrupted + '/review'
    response = client.post(url, json=dict(version=order['order_version'], sent=False,
                                         reason='Provider confirms no acceptance; log reference local-test'))
    assert response.status_code == 200, response.json
    assert response.json['document_deliveries'][interrupted]['status'] == 'failed'
    assert response.json['documents'] == before_documents


def test_schedule_reductions_preserve_dates_and_never_raise_a_deduction():
    for total in (1, 2, 7, 100, 999):
        order = dict(payments=[dict(month='2027-01', amount_cents=334),
                               dict(month='2027-02', amount_cents=333),
                               dict(month='2027-03', amount_cents=333)], payment_terms={})
        previous = deepcopy(order['payments'])
        reduce_schedule(order, total)
        assert sum(p['amount_cents'] for p in order['payments']) == total
        assert all(p['month'] == old['month'] and p['amount_cents'] <= old['amount_cents']
                   for p, old in zip(order['payments'], previous))
