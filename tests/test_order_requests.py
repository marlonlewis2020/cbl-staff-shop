import json
import re
import sqlite3
import uuid
from io import BytesIO
from datetime import datetime
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import pytest
from itsdangerous import TimestampSigner, URLSafeTimedSerializer
from openpyxl import load_workbook

from test_app import acknowledge, sale
from test_email_auth import login_system


@pytest.fixture
def requests_system(login_system, monkeypatch):
    import app as app_module
    import app.order_requests as module
    app, admin, _, owner = login_system
    monkeypatch.setenv('LIVE_ORDERS_ENABLED', 'true')
    monkeypatch.setenv('SHOP_PUBLIC_URL', 'https://staff.example')
    monkeypatch.setenv('SMTP_FROM', 'shop@example.test')
    clock = [datetime.fromisoformat('2026-12-17T12:00:00-05:00')]
    monkeypatch.setattr(module, 'now', lambda: clock[0])
    monkeypatch.setattr(app_module, 'now', lambda: clock[0])
    target = dict(owner, sub='bamboo:cbl:456', bamboo_id='456', employee_id='E456', name='Employee Two', email='employee@example.test')
    users = {'123': owner, '456': target}
    bamboo = app.extensions['bamboohr']
    bamboo.employee = lambda bid: dict(users[bid])
    bamboo.admin_candidates = lambda: list(users.values())
    with admin.session_transaction() as session:
        session['user'] = dict(owner)
        session['verified_email'] = owner['email']
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("INSERT INTO settings VALUES('admins', ?)", (json.dumps([owner['sub']]),))
    sale(admin, closes_at='2026-12-16T16:00:00-05:00', pickup_date='2026-12-20')
    employee = app.test_client()
    acknowledge(employee)
    with employee.session_transaction() as session:
        session['user'] = dict(target)
        session['verified_email'] = target['email']
    emails, invoices = [], []
    app.config['ORDER_REQUEST_EMAIL_SENDER'] = lambda prepared, link: emails.append((prepared, link))
    app.config['INVOICE_EMAIL_SENDER'] = invoices.append
    return app, admin, employee, target, emails, invoices, clock


def prepare(admin, **changes):
    body = dict(sale_id='test-sale', bamboo_id='456', payment_method='credit', location='Head Office',
                items=[dict(sku='AA583001', uom='Pack', quantity=1)])
    body.update(changes)
    quote = admin.post('/admin/order-requests/quote', json=body)
    assert quote.status_code == 200, quote.data
    body.update(request_id=str(uuid.uuid4()), quote_token=quote.json['quote_token'])
    result = admin.post('/admin/order-requests', json=body)
    assert result.status_code == 201, result.data
    return result.json


def decide(employee, prepared, decision='accept', **changes):
    path = '/employee-order-requests/' + prepared['id']
    page = employee.get(path)
    assert page.status_code == 200, page.data
    token = re.search(rb'name="review_token" value="([^"]+)"', page.data)
    body = dict(decision=decision, authorize='yes', confirm_shop='yes', review_token=token.group(1).decode() if token else '')
    body.update(changes)
    return employee.post(path, data=body)


def submit_shop_order(employee, request_id):
    items = [dict(sku='AA583001', uom='Pack', quantity=1)]
    quote = employee.post('/api/quote', json=dict(sale_id='test-sale', items=items, payment_method='credit'))
    assert quote.status_code == 200, quote.data
    result = employee.post('/api/orders', json=dict(
        request_id=request_id, sale_id='test-sale', items=items, location='Head Office',
        payment_method='credit', authorize=True, quote_token=quote.json['quote_token'],
        quoted_total_cents=quote.json['total_cents'],
    ))
    assert result.status_code == 201, result.data
    return result.json


def test_employee_approval_promotes_once_then_admin_validates(requests_system):
    app, admin, employee, target, emails, invoices, _ = requests_system
    prepared = prepare(admin)
    assert len(emails) == 1 and emails[0][0]['employee']['email'] == target['email']
    assert prepared['status'] == 'awaiting_employee'
    assert employee.get('/api/orders').json == [] and not invoices
    assert employee.get('/orders/' + prepared['id'] + '/invoice').status_code == 404
    assert b'Review request' in employee.get('/my-orders').data
    result = decide(employee, prepared)
    assert result.status_code == 302 and result.location.endswith('/invoice')
    order = employee.get('/api/orders').json[0]
    assert order['employee_signature'] == target['name']
    assert order['order_status'] == 'Submitted - awaiting validation'
    assert order['invoice_kind'] == 'proforma' and order['shop_terms_confirmed_at']
    assert len(invoices) == 1 and invoices[0]['employee']['sub'] == target['sub']
    assert b'Proforma invoice' in employee.get(result.location).data
    import fitz
    pdf = employee.get(result.location + '.pdf')
    with fitz.open(stream=pdf.data, filetype='pdf') as document:
        assert 'PROFORMA INVOICE' in ''.join(page.get_text() for page in document)
    assert decide(employee, prepared).status_code == 302 and len(invoices) == 1
    assert employee.post('/api/orders/' + prepared['id'] + '/pickup', json={}).status_code == 409
    assert employee.get('/orders/' + prepared['id'] + '/pickup').status_code == 409
    assert admin.post('/admin/orders/' + prepared['id'], json={'confirm_pickup': True, 'collection_signature_reference': 'sheet 1'}).status_code == 409
    assert admin.post('/admin/orders/' + prepared['id'] + '/payroll-payments', json={'action': 'record'}).status_code == 409
    assert admin.post('/admin/orders/' + prepared['id'] + '/review', json={
        'action': 'review_legacy', 'version': 0, 'reason': 'Warehouse review',
    }).status_code == 409
    from app.reporting import pickup_groups
    from app.order_workflow import operational
    from io import BytesIO
    from openpyxl import load_workbook
    assert not operational(order)
    assert pickup_groups([order]) == []
    workbook = load_workbook(BytesIO(admin.get('/admin/reports/orders.xlsx').data))
    assert workbook['Payroll Schedule'].max_row == 1
    assert workbook['Pickup Sign-off'].max_row == 1
    assert b'Validate employee-approved order' in admin.get('/admin/reports').data
    assert admin.post('/admin/orders/' + prepared['id'] + '/validate').status_code == 302
    validated = employee.get('/api/orders').json[0]
    assert operational(validated) and len(pickup_groups([validated])) == 1
    assert employee.post('/api/orders/' + prepared['id'] + '/pickup', json={}).status_code == 200
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute('SELECT sync_status FROM orders WHERE id=?', (prepared['id'],)).fetchone()[0] == 'pending'
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1


def report_order_rows(admin, query=''):
    page = admin.get('/admin/reports' + query)
    assert page.status_code == 200
    table = page.data.decode().split('<table id="report-orders">', 1)[1].split('</table>', 1)[0]
    return re.findall(r'<tr [^>]*data-search-row.*?</tr>', table, re.DOTALL)


def test_request_appears_in_orders_table_until_accepted(requests_system):
    from io import BytesIO
    from openpyxl import load_workbook
    _, admin, employee, target, _, _, _ = requests_system
    prepared = prepare(admin)
    rows = report_order_rows(admin)
    row = next(row for row in rows if prepared['id'] in row)
    assert target['name'] in row and 'AA583001' in row
    assert 'Purchase request (not an order)' in row and 'awaiting employee' in row
    assert 'Not authorized' in row and 'data-select-order' not in row
    assert 'id="request-' + prepared['id'] in row
    assert 'data-source="admin_request"' in row and 'data-cancel-request' in row
    assert 'Resend verification email' in row
    assert b'id="order-source"' in admin.get('/admin/reports').data
    assert b'Orders (0 orders, 1 requests)' in admin.get('/admin/reports').data
    workbook = load_workbook(BytesIO(admin.get('/admin/export.xlsx').data))
    assert workbook['Orders'].max_row == 1
    assert len(report_order_rows(admin, '?view=active')) == 1
    assert len(report_order_rows(admin, '?approval=pending')) == 1
    assert not report_order_rows(admin, '?approval=approved')
    assert not report_order_rows(admin, '?view=deleted')
    assert not report_order_rows(admin, '?location=Other')
    assert not report_order_rows(admin, '?sale_id=other')

    assert decide(employee, prepared).status_code == 302
    rows = [row for row in report_order_rows(admin) if prepared['id'] in row]
    assert len(rows) == 1
    assert 'Purchase request (not an order)' not in rows[0]
    assert 'data-select-order' in rows[0]
    assert 'data-source="admin_request"' in rows[0] and 'Cancel order' in rows[0]


def test_admin_cancels_pending_request_and_blocks_employee_approval(requests_system):
    app, admin, employee, _, _, invoices, _ = requests_system
    prepared = prepare(admin)
    path = '/admin/order-requests/' + prepared['id'] + '/cancel'
    assert employee.post(path, json={'reason': 'No longer needed'}).status_code == 403
    assert admin.post(path, json={'reason': '  '}).status_code == 400
    result = admin.post(path, json={'reason': 'No longer needed'})
    assert result.status_code == 200 and result.json['status'] == 'cancelled'
    assert decide(employee, prepared).status_code == 409
    assert admin.post('/admin/order-requests/' + prepared['id'] + '/resend', json={}).status_code == 409
    assert admin.post(path, json={'reason': 'Again'}).status_code == 409
    row = next(row for row in report_order_rows(admin) if prepared['id'] in row)
    assert 'cancelled' in row and 'No longer needed' in row
    assert not any(prepared['id'] in row for row in report_order_rows(admin, '?view=active'))
    assert any(prepared['id'] in row for row in report_order_rows(admin, '?view=deleted'))
    assert 'data-cancel-request' not in row and not invoices
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='admin_cancelled_order_request'").fetchone()[0] == 1


def test_accepted_request_cancellation_uses_existing_order_safeguards(requests_system):
    app, admin, employee, _, _, _, _ = requests_system
    prepared = prepare(admin)
    assert decide(employee, prepared).status_code == 302
    assert admin.post('/admin/order-requests/' + prepared['id'] + '/cancel', json={'reason': 'Stale'}).status_code == 409
    with sqlite3.connect(app.config['DB']) as db:
        order = json.loads(db.execute('SELECT payload FROM orders WHERE id=?', (prepared['id'],)).fetchone()[0])
        order['payment_received_at'] = '2026-12-17'
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), prepared['id']))
    result = admin.post('/api/orders/' + prepared['id'] + '/delete', json={'reason': 'Cancelled by admin'})
    assert result.status_code == 200 and result.json['deletion_requires_reconciliation']
    assert result.json['deletion_reason'] == 'Cancelled by admin'
    row = next(row for row in report_order_rows(admin) if prepared['id'] in row)
    assert 'Deleted' in row and 'Review payment / collection / SharePoint' in row


@pytest.mark.parametrize('decision,status', [('reject', 'rejected'), ('fraud', 'fraud reported')])
def test_decided_requests_show_only_in_all_approval_view(requests_system, decision, status):
    _, admin, employee, _, _, _, _ = requests_system
    prepared = prepare(admin)
    assert decide(employee, prepared, decision, note='Not my purchase', authorize='', confirm_shop='').status_code == 302
    assert status in next(row for row in report_order_rows(admin) if prepared['id'] in row)
    assert not report_order_rows(admin, '?approval=pending')


def test_expired_request_shows_only_in_all_approval_view(requests_system):
    _, admin, _, _, _, _, clock = requests_system
    prepared = prepare(admin)
    clock[0] = datetime.fromisoformat('2026-12-21T00:00:00-05:00')
    assert 'Expired - approval closed' in next(row for row in report_order_rows(admin) if prepared['id'] in row)
    assert not report_order_rows(admin, '?approval=pending')
    assert not any(prepared['id'] in row for row in report_order_rows(admin, '?view=active'))
    assert any(prepared['id'] in row for row in report_order_rows(admin, '?view=deleted'))


@pytest.mark.parametrize('missing', ['authorize', 'confirm_shop', 'review_token'])
def test_approval_requires_all_displayed_terms(requests_system, missing):
    app, admin, employee, _, _, invoices, _ = requests_system
    prepared = prepare(admin)
    response = decide(employee, prepared, **{missing: ''})
    assert response.status_code == 400
    assert employee.get('/api/orders').json == [] and not invoices


@pytest.mark.parametrize('decision,status', [('reject', 'rejected'), ('fraud', 'fraud_reported')])
def test_rejection_and_fraud_never_authorize_purchase(requests_system, decision, status):
    app, admin, employee, _, _, invoices, _ = requests_system
    prepared = prepare(admin)
    response = decide(employee, prepared, decision, note='Not my purchase', authorize='', confirm_shop='')
    assert response.status_code == 302
    assert employee.get('/api/orders').json == [] and not invoices
    dashboard = admin.get('/admin/reports')
    assert status.replace('_', ' ').encode() in dashboard.data
    assert b'Not my purchase' in dashboard.data
    assert decide(employee, prepared).status_code == 409
    if decision == 'fraud':
        assert admin.post('/admin/order-requests/' + prepared['id'] + '/review', data={'note': 'Investigated with employee'}).status_code == 302
        assert b'Investigated with employee' in admin.get('/admin/reports').data
    with sqlite3.connect(app.config['DB']) as db:
        saved = json.loads(db.execute('SELECT payload FROM order_requests').fetchone()[0])
        assert saved['status'] == status


def test_requests_do_not_reserve_allowance_and_acceptance_rechecks(requests_system):
    app, admin, employee, _, _, invoices, _ = requests_system
    sale(admin, max_total_quantity=1, closes_at='2026-12-16T16:00:00-05:00')
    first, second = prepare(admin), prepare(admin)
    assert decide(employee, first).status_code == 302
    result = decide(employee, second)
    assert result.status_code == 409 and b'Total quantity limit' in result.data
    assert len(employee.get('/api/orders').json) == 1 and len(invoices) == 1


def test_previous_self_service_orders_count_toward_admin_request(requests_system):
    app, admin, employee, target, _, _, _ = requests_system
    sale(admin, max_total_quantity=1)
    from test_app import buy
    assert buy(employee).status_code == 201
    result = admin.post('/admin/order-requests/quote', json=dict(
        sale_id='test-sale', bamboo_id='456', location='Head Office',
        items=[dict(sku='AA583001', uom='Pack', quantity=1)]))
    assert result.status_code == 400 and 'Total quantity limit' in result.json['error']


def test_pickup_day_cutoff_only_extends_admin_workflow(requests_system):
    app, admin, employee, _, _, _, clock = requests_system
    clock[0] = datetime.fromisoformat('2026-12-20T23:59:59-05:00')
    prepared = prepare(admin)
    assert employee.post('/api/quote', json=dict(sale_id='test-sale', items=[dict(sku='AA583001', uom='Pack', quantity=1)])).status_code == 400
    assert decide(employee, prepared).status_code == 302
    clock[0] = datetime.fromisoformat('2026-12-21T00:00:00-05:00')
    result = admin.get('/admin/order-requests/catalog?sale_id=test-sale')
    assert result.status_code == 400


def test_expired_request_can_be_reported_but_not_approved(requests_system):
    app, admin, employee, _, _, invoices, clock = requests_system
    prepared = prepare(admin)
    review = employee.get('/employee-order-requests/' + prepared['id'])
    token = re.search(rb'name="review_token" value="([^"]+)"', review.data).group(1).decode()
    clock[0] = datetime.fromisoformat('2026-12-21T00:00:00-05:00')
    path = '/employee-order-requests/' + prepared['id']
    assert b'Expired' in employee.get(path).data
    assert employee.post(path, data=dict(decision='accept', authorize='yes', confirm_shop='yes', review_token=token)).status_code == 409
    assert decide(employee, prepared, 'fraud').status_code == 302 and not invoices


def test_non_admin_and_wrong_employee_cannot_authorize(requests_system):
    app, admin, employee, _, _, invoices, _ = requests_system
    prepared = prepare(admin)
    assert employee.post('/admin/order-requests', json={}).status_code == 403
    path = '/employee-order-requests/' + prepared['id']
    assert admin.get(path).status_code == 404
    assert admin.post(path, data=dict(decision='accept')).status_code == 404
    anonymous = app.test_client()
    acknowledge(anonymous)
    assert anonymous.get(path).location == '/login'
    assert anonymous.post(path, data={'decision': 'reject'}).status_code == 401
    assert not invoices


def test_email_login_returns_employee_to_review(requests_system):
    app, admin, _, target, emails, _, _ = requests_system
    prepared = prepare(admin)
    client = app.test_client()
    acknowledge(client)
    path = '/employee-order-requests/' + prepared['id']
    link = emails[0][1]
    link_path = urlsplit(link).path + '?' + urlsplit(link).query
    client.get(link_path)
    codes = []
    app.config['EMAIL_CODE_SENDER'] = lambda email, code: codes.append(code)
    app.extensions['bamboohr'].find_email = lambda email: dict(target)
    assert client.post('/auth/email/request', data={'email': target['email']}).status_code == 200
    assert client.post('/auth/email/verify', data={'code': codes[0]}).location == link_path
    assert client.get(link_path).status_code == 200


def test_delivery_failure_is_visible_and_resend_does_not_duplicate(requests_system):
    import app.order_requests as module
    app, admin, employee, _, emails, invoices, _ = requests_system
    def fail(prepared, link):
        raise TimeoutError
    app.config['ORDER_REQUEST_EMAIL_SENDER'] = fail
    prepared = prepare(admin)
    assert prepared['email_status'] == 'failed' and prepared['email_error_code'] == 'SMTP_TIMEOUT'
    assert b'SMTP_TIMEOUT' in admin.get('/admin/reports').data
    assert not invoices
    with sqlite3.connect(app.config['DB']) as db:
        prepared['email_attempt_epoch'] = 0
        db.execute('UPDATE order_requests SET payload=? WHERE id=?', (json.dumps(prepared), prepared['id']))
    app.config['ORDER_REQUEST_EMAIL_SENDER'] = lambda prepared, link: emails.append((prepared, link))
    path = '/admin/order-requests/' + prepared['id'] + '/resend'
    assert admin.post(path, json={}).json['email_status'] == 'sent'
    assert admin.post(path, json={}).status_code == 429
    assert len(emails) == 1 and employee.get('/api/orders').json == []


def test_employee_can_request_fresh_email_after_24_hour_link_expires(requests_system):
    import app.order_requests as module
    app, admin, _, target, emails, _, _ = requests_system
    prepared = prepare(admin)
    original_link = emails[0][1]
    original_token = parse_qs(urlsplit(original_link).query)['token'][0]
    serializer = URLSafeTimedSerializer(app.secret_key, salt='admin-order-request')
    signed = serializer.loads(original_token, max_age=module.EMAIL_LINK_MAX_AGE)
    assert signed['id'] == prepared['id']

    class ExpiredTimestampSigner(TimestampSigner):
        def get_timestamp(self):
            return super().get_timestamp() - module.EMAIL_LINK_MAX_AGE - 1

    expired_token = URLSafeTimedSerializer(
        app.secret_key, salt='admin-order-request', signer=ExpiredTimestampSigner,
    ).dumps(signed)
    parts = urlsplit(original_link)
    expired_link = urlunsplit(parts._replace(query=urlencode({'token': expired_token})))
    link_path = parts.path + '?' + urlsplit(expired_link).query
    employee = app.test_client()
    acknowledge(employee)
    employee.get(link_path)
    codes = []
    app.config['EMAIL_CODE_SENDER'] = lambda email, code: codes.append(code)
    app.extensions['bamboohr'].find_email = lambda email: dict(target)
    assert employee.post('/auth/email/request', data={'email': target['email']}).status_code == 200
    assert employee.post('/auth/email/verify', data={'code': codes[0]}).location == link_path
    page = employee.get(link_path)
    assert page.status_code == 200 and b'email link has expired' in page.data
    assert b'Request a new verification email' in page.data
    assert b'Accept all terms' not in page.data

    with sqlite3.connect(app.config['DB']) as db:
        saved = json.loads(db.execute('SELECT payload FROM order_requests WHERE id=?', (prepared['id'],)).fetchone()[0])
        saved['email_attempt_epoch'] = 0
        db.execute('UPDATE order_requests SET payload=? WHERE id=?', (json.dumps(saved), prepared['id']))
    response = employee.post('/employee-order-requests/' + prepared['id'] + '/resend')
    assert response.status_code == 302 and len(emails) == 2
    refreshed_token = parse_qs(urlsplit(emails[1][1]).query)['token'][0]
    assert serializer.loads(refreshed_token, max_age=module.EMAIL_LINK_MAX_AGE) == signed
    assert employee.get('/api/orders').json == []


def test_employee_cannot_request_new_email_after_pickup_date(requests_system):
    _, _, employee, _, _, _, clock = requests_system
    prepared = prepare(requests_system[1])
    clock[0] = datetime.fromisoformat('2026-12-21T00:00:00-05:00')
    response = employee.post('/employee-order-requests/' + prepared['id'] + '/resend')
    assert response.status_code == 409


@pytest.mark.parametrize('change', ['sale', 'email', 'price', 'blocked'])
def test_changed_terms_identity_or_access_fail_closed(requests_system, change):
    app, admin, employee, target, _, invoices, _ = requests_system
    prepared = prepare(admin)
    if change == 'sale':
        sale(admin, max_total_quantity=1, closes_at='2026-12-16T16:00:00-05:00')
    elif change == 'email':
        target['email'] = 'changed@example.test'
    elif change == 'price':
        with sqlite3.connect(app.config['DB']) as db:
            row = db.execute("SELECT payload FROM products WHERE sku='AA583001'").fetchone()
            product = json.loads(row[0]);product['prices'] = {'Pack': 1}
            db.execute("UPDATE products SET payload=? WHERE sku='AA583001'", (json.dumps(product),))
    else:
        with sqlite3.connect(app.config['DB']) as db:
            db.execute('INSERT INTO access_blocks VALUES(?,1,1)', (target['sub'],))
    if change in ('email', 'blocked'):
        assert employee.get('/employee-order-requests/' + prepared['id']).status_code == 403
    else:
        assert decide(employee, prepared).status_code == 409
    assert not invoices


def test_real_review_email_contains_employee_link_and_no_invoice(requests_system, monkeypatch):
    import app.order_requests as module
    app, admin, _, target, _, invoices, _ = requests_system
    app.config.pop('ORDER_REQUEST_EMAIL_SENDER')
    messages = []
    monkeypatch.setattr(module, 'send_message', messages.append)
    prepared = prepare(admin)
    assert len(messages) == 1 and messages[0]['To'] == target['email']
    html = messages[0].get_body(preferencelist=('html',)).get_content()
    assert '/employee-order-requests/' + prepared['id'] in html
    assert 'expires 24 hours after delivery' in html
    assert 'request a new verification email' in html
    assert 'fraudulent purchase' in html and not list(messages[0].iter_attachments())
    assert not invoices


def test_concurrent_approvals_cannot_exceed_combined_limit(requests_system):
    from concurrent.futures import ThreadPoolExecutor
    app, admin, employee, target, _, invoices, _ = requests_system
    sale(admin, max_total_quantity=1, closes_at='2026-12-16T16:00:00-05:00')
    prepared = [prepare(admin), prepare(admin)]
    def approve(item):
        client = app.test_client()
        acknowledge(client)
        with client.session_transaction() as session:
            session['user'] = dict(target)
            session['verified_email'] = target['email']
        return decide(client, item).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(approve, prepared)) == [302, 409]
    assert len(employee.get('/api/orders').json) == 1 and len(invoices) == 1


def test_approval_and_rejection_require_csrf(requests_system):
    app, admin, employee, _, _, _, _ = requests_system
    prepared = prepare(admin)
    app.config['WTF_CSRF_ENABLED'] = True
    path = '/employee-order-requests/' + prepared['id']
    page = employee.get(path)
    assert employee.post(path, data={'decision': 'reject'}).status_code == 400
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    assert employee.post(path, data={'decision': 'reject', 'csrf_token': token}).status_code == 302


@pytest.mark.parametrize('changes', [dict(enabled=False), dict(opens_at='2026-12-19T00:00:00-05:00'), dict(pickup_date='',closes_at='2026-12-16T16:00:00-05:00')])
def test_admin_extension_does_not_bypass_other_sale_windows(requests_system, changes):
    app, admin, _, _, _, _, _ = requests_system
    sale(admin, **changes)
    assert admin.get('/admin/order-requests/catalog?sale_id=test-sale').status_code == 400


def test_sales_team_email_batches_only_unsent_order_items(requests_system, monkeypatch):
    import app.sales_order_email as module
    from app.sale_notifications import process_next, public_job
    app, admin, employee, _, _, _, _ = requests_system
    sale(admin, closes_at='2026-12-18T16:00:00-05:00')
    assert admin.post('/admin/settings/sales-team-email', json={'email': 'not-an-email'}).status_code == 400
    saved_email = admin.post('/admin/settings/sales-team-email', json={'email': 'sales@example.test'})
    assert saved_email.status_code == 200 and saved_email.json['email'] == 'sales@example.test'
    assert b'value="sales@example.test"' in admin.get('/admin').data
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped' WHERE status='queued'")

    prepared = prepare(admin)
    assert decide(employee, prepared).status_code == 302
    shop_order = submit_shop_order(employee, str(uuid.uuid4()))
    assert {order['sales_team_email_job_status'] for order in module.queued_orders(app)} == {'not_sent'}
    report = admin.get('/admin/reports').data
    assert b'id="late-orders-count">2<' in report and prepared['id'].encode() in report
    assert b'<option value="test-sale" data-job-status="">Test sale</option>' in report

    messages = []
    monkeypatch.setattr(module, 'send_message', messages.append)
    queued = admin.post('/admin/reports/late-orders/test-sale/send', json={})
    assert queued.status_code == 202 and queued.json['order_count'] == 2
    assert {order['sales_team_email_job_status'] for order in module.queued_orders(app)} == {'queued'}
    assert b'<option value="test-sale" data-job-status="queued">Test sale \xc2\xb7 Email queued</option>' in admin.get('/admin/reports').data
    assert admin.post('/admin/reports/late-orders/test-sale/send', json={}).status_code == 409
    while public_job(app, queued.json['job_id'])['status'] == 'queued':
        assert process_next(app)
    assert public_job(app, queued.json['job_id'])['status'] == 'completed'
    assert len(module.queued_orders(app)) == 0
    assert len(messages) == 1 and messages[0]['To'] == 'sales@example.test'
    attachments = list(messages[0].iter_attachments())
    assert len(attachments) == 1
    workbook = load_workbook(BytesIO(attachments[0].get_payload(decode=True)))
    assert workbook.sheetnames == ['Order Items']
    rows = list(workbook['Order Items'].values)
    assert {row[0] for row in rows[1:]} == {prepared['id'], shop_order['id']}

    late_order = submit_shop_order(employee, str(uuid.uuid4()))
    assert [order['id'] for order in module.queued_orders(app)] == [late_order['id']]
    queued = admin.post('/admin/reports/late-orders/test-sale/send', json={})
    assert queued.status_code == 202 and queued.json['order_count'] == 1
    while public_job(app, queued.json['job_id'])['status'] == 'queued':
        assert process_next(app)
    assert public_job(app, queued.json['job_id'])['status'] == 'completed'
    second_workbook = load_workbook(BytesIO(list(messages[-1].iter_attachments())[0].get_payload(decode=True)))
    assert {row[0] for row in list(second_workbook['Order Items'].values)[1:]} == {late_order['id']}
    assert not module.queued_orders(app)


def test_failed_sales_team_email_keeps_orders_queued_and_can_retry(requests_system):
    import app.sales_order_email as module
    from app.sale_notifications import process_next, public_job
    app, admin, employee, _, _, _, _ = requests_system
    sale(admin, closes_at='2026-12-18T16:00:00-05:00')
    admin.post('/admin/settings/sales-team-email', json={'email': 'sales@example.test'})
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped' WHERE status='queued'")
    order = submit_shop_order(employee, str(uuid.uuid4()))

    def fail(*args):
        raise TimeoutError

    app.config['SALES_TEAM_EMAIL_SENDER'] = fail
    queued = admin.post('/admin/reports/late-orders/test-sale/send', json={})
    assert queued.status_code == 202
    while public_job(app, queued.json['job_id'])['status'] == 'queued':
        assert process_next(app)
    assert public_job(app, queued.json['job_id'])['status'] == 'failed'
    assert [item['id'] for item in module.queued_orders(app)] == [order['id']]
    assert module.queued_orders(app)[0]['sales_team_email_job_status'] == 'failed'
    assert b'<option value="test-sale" data-job-status="">Test sale</option>' in admin.get('/admin/reports').data

    sent = []
    app.config['SALES_TEAM_EMAIL_SENDER'] = lambda recipient, sale, orders: sent.append((recipient, sale, orders))
    retry = admin.post('/admin/reports/late-orders/test-sale/send', json={})
    assert retry.status_code == 202
    while public_job(app, retry.json['job_id'])['status'] == 'queued':
        assert process_next(app)
    assert public_job(app, retry.json['job_id'])['status'] == 'completed'
    assert len(sent) == 1 and sent[0][0] == 'sales@example.test'
    assert not module.queued_orders(app)
