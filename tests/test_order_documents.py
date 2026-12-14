from copy import deepcopy
import gc
import json
from pathlib import Path
import shutil
import uuid

from flask import Flask, render_template
import fitz
import pytest

from app.database import connect
from app.invoice_email import deliver_invoice, send_invoice
from app.invoice_pdf import invoice_pdf
from app.order_documents import (cancel_pending_document_deliveries, document_order,
                                 enqueue_document, issue_document, process_document_job,
                                 review_document_delivery)


@pytest.fixture
def documents(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    workspace = root / 'tests' / ('.document-tests-' + uuid.uuid4().hex)
    workspace.mkdir()
    monkeypatch.setenv('BAMBOOHR_API_KEY', '')
    monkeypatch.setenv('SMTP_FROM', 'shop@example.test')
    app = Flask('document-tests', template_folder=str(root / 'app' / 'templates'))
    app.config.update(TESTING=True, DB=str(workspace / 'documents.db'))
    with connect(app.config['DB']) as db:
        db.execute('CREATE TABLE orders(id TEXT PRIMARY KEY,payload TEXT)')
        db.execute('CREATE TABLE notification_jobs(id TEXT PRIMARY KEY,sale_id TEXT,kind TEXT,actor TEXT,created_at TEXT,updated_at TEXT,status TEXT,payload TEXT,result TEXT)')
        db.execute('CREATE TABLE notification_deliveries(job_id TEXT,recipient_key TEXT,email TEXT,status TEXT,error_code TEXT,updated_at TEXT,PRIMARY KEY(job_id,recipient_key))')
        db.execute('CREATE TABLE audit(at TEXT,actor TEXT,action TEXT,payload TEXT)')
        order = dict(id='order-1', invoice_number='CBL-ORDER-1', workflow_version=1,
                     employee=dict(name='Employee', employee_id='E1', email='employee@example.test'),
                     sale_id='sale-1', sale_name='Staff sale', order_date='2026-12-01',
                     location='Head Office', pickup_date='2026-12-15', order_status='Pending approval',
                     payroll_status='Not submitted', payment_status='Awaiting payroll recovery',
                     payment_method='credit', payments=[dict(month='2027-01', amount_cents=10000)],
                     authorization='Original employee terms', employee_signature='Employee',
                     authorization_timestamp='2026-12-01T10:00:00-05:00',
                     lines=[dict(sku='SKU1', description='Original product', quantity=1, uom='Pack',
                                 unit_price_cents=10000, total_cents=10000)], total_cents=10000)
        db.execute('INSERT INTO orders VALUES(?,?)', (order['id'], json.dumps(order)))
    try:
        yield app, order
    finally:
        gc.collect()
        shutil.rmtree(workspace)


def load(app):
    with connect(app.config['DB']) as db:
        return json.loads(db.execute('SELECT payload FROM orders WHERE id=?', ('order-1',)).fetchone()[0])


def issue(app, order, kind='proforma', note=''):
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        return issue_document(db, order, kind, 'admin', note)


def claim(app, document_id=None):
    with connect(app.config['DB']) as db:
        rows = db.execute("SELECT id,payload FROM notification_jobs WHERE status='queued' ORDER BY rowid").fetchall()
        job_id, raw = next(row for row in rows if document_id is None or json.loads(row[1])['document_id'] == document_id)
        db.execute("UPDATE notification_jobs SET status='processing' WHERE id=?", (job_id,))
        return job_id, json.loads(raw)


def test_frozen_numbered_snapshots_and_explicit_selection(documents):
    app, order = documents
    proforma = issue(app, order)
    order['lines'][0]['description'] = 'Approved replacement'
    order['order_status'] = 'Approved'
    invoice = issue(app, order, 'invoice', 'Approved replacement')
    second_invoice = issue(app, order, 'invoice', 'Fulfilled')
    credit = deepcopy(order)
    credit.update(lines=[dict(order['lines'][0], quantity=1, total_cents=5000)],
                  total_cents=5000, payments=[], credit_for_invoice='CBL-ORDER-1-I1')
    credit_id = issue(app, credit, 'credit_note', 'Returned item')
    assert [d['number'] for d in credit['documents']] == [
        'CBL-ORDER-1-P1', 'CBL-ORDER-1-I1', 'CBL-ORDER-1-I2', 'CBL-ORDER-1-C1']
    assert document_order(order, proforma)['lines'][0]['description'] == 'Original product'
    assert document_order(order, invoice)['document_note'] == 'Approved replacement'
    assert document_order(order)['document_id'] == second_invoice
    assert document_order(credit, credit_id)['total_cents'] == 5000
    snapshot = document_order(order, invoice)
    assert not {'documents', 'current_document_id', 'document_deliveries'} & snapshot.keys()
    snapshot['lines'][0]['description'] = 'Must not leak back'
    assert document_order(order, invoice)['lines'][0]['description'] == 'Approved replacement'
    with pytest.raises(ValueError):
        document_order(order, 'not-a-document')
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT count(*) FROM notification_jobs').fetchone()[0] == 4
        assert db.execute('SELECT kind FROM notification_jobs LIMIT 1').fetchone()[0] == 'order_document'


def test_legacy_and_transaction_rollback_and_demo(documents):
    app, order = documents
    legacy = dict(order)
    legacy.pop('workflow_version')
    assert document_order(legacy) is legacy
    with pytest.raises(ValueError):
        document_order(legacy, 'invalid')
    with pytest.raises(RuntimeError):
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            issue_document(db, order, 'proforma', 'admin')
            raise RuntimeError('abort')
    assert 'documents' not in load(app)
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT count(*) FROM notification_jobs').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM audit').fetchone()[0] == 0
    order = load(app)
    order['demo'] = True
    doc_id = issue(app, order)
    assert load(app)['document_deliveries'][doc_id]['status'] == 'demo_not_sent'
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT count(*) FROM notification_jobs').fetchone()[0] == 0
        with pytest.raises(ValueError, match='Demo'):
            enqueue_document(db, order, doc_id, 'admin')


def test_send_is_frozen_and_merges_concurrent_changes(documents):
    app, order = documents
    proforma = issue(app, order)
    invoice = issue(app, order, 'invoice', 'Approved')
    job_id, payload = claim(app, proforma)
    sent = []

    def sender(snapshot):
        sent.append(deepcopy(snapshot))
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            latest = json.loads(db.execute('SELECT payload FROM orders WHERE id=?', (order['id'],)).fetchone()[0])
            latest.update(order_status='Fulfilled concurrently', sales_order_number='SO-123')
            db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(latest), order['id']))

    app.config['INVOICE_EMAIL_SENDER'] = sender
    result = process_document_job(app, job_id, payload)
    assert result == dict(sent=1, failed=0, excluded=0, total=1)
    assert sent[0]['document_kind'] == 'proforma'
    latest = load(app)
    assert latest['order_status'] == 'Fulfilled concurrently'
    assert latest['sales_order_number'] == 'SO-123'
    assert latest['current_document_id'] == invoice
    assert latest['document_deliveries'][proforma]['status'] == 'sent'
    assert latest['document_deliveries'][invoice]['status'] == 'queued'
    assert latest['invoice_email_status'] == 'queued'
    assert process_document_job(app, job_id, payload) == result
    assert len(sent) == 1
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT status FROM notification_deliveries WHERE job_id=?', (job_id,)).fetchone()[0] == 'sent'
        assert db.execute("SELECT count(*) FROM audit WHERE action='order_document_sent'").fetchone()[0] == 1


def test_resends_block_pending_sending_and_cooldown(documents, monkeypatch):
    app, order = documents
    doc_id = issue(app, order)
    with connect(app.config['DB']) as db:
        with pytest.raises(ValueError, match='pending'):
            enqueue_document(db, order, doc_id, 'admin')
    app.config['INVOICE_EMAIL_SENDER'] = lambda snapshot: None
    job_id, payload = claim(app)
    process_document_job(app, job_id, payload)
    order = load(app)
    assert order['invoice_email_status'] == 'sent'
    assert order['invoice_email_sent_at'] == order['document_deliveries'][doc_id]['sent_at']
    with connect(app.config['DB']) as db:
        with pytest.raises(ValueError, match='60 seconds'):
            enqueue_document(db, order, doc_id, 'admin')
    later = order['document_deliveries'][doc_id]['attempt_epoch'] + 61
    monkeypatch.setattr('app.order_documents.time.time', lambda: later)
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        new_job = enqueue_document(db, order, doc_id, 'admin')
    assert new_job != job_id
    assert load(app)['invoice_email_status'] == 'queued'
    assert 'invoice_email_sent_at' not in load(app)
    # Even corrupt/stale order-side status cannot bypass a durable pending job.
    order['document_deliveries'][doc_id] = {}
    with connect(app.config['DB']) as db:
        with pytest.raises(ValueError, match='already pending'):
            enqueue_document(db, order, doc_id, 'admin')
    order['document_deliveries'][doc_id] = dict(status='sending', attempt_epoch=0)
    with connect(app.config['DB']) as db:
        with pytest.raises(ValueError, match='uncertain'):
            enqueue_document(db, order, doc_id, 'admin')


def test_uncertain_sending_is_never_retried(documents):
    app, order = documents
    doc_id = issue(app, order)
    job_id, payload = claim(app)
    with connect(app.config['DB']) as db:
        db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,?)',
                   (job_id, doc_id, 'employee@example.test', 'sending', None, '2026-12-01'))
    app.config['INVOICE_EMAIL_SENDER'] = lambda snapshot: pytest.fail('must not resend')
    result = process_document_job(app, job_id, payload)
    assert result['sent'] == 0
    with connect(app.config['DB']) as db:
        assert db.execute('SELECT status FROM notification_deliveries').fetchone()[0] == 'sending'
        assert db.execute('SELECT status FROM notification_jobs').fetchone()[0] == 'processing'


@pytest.mark.parametrize('change', ['snapshot', 'version', 'missing'])
def test_changed_or_unavailable_snapshot_is_excluded(documents, change):
    app, order = documents
    doc_id = issue(app, order)
    job_id, payload = claim(app)
    if change == 'snapshot':
        order['documents'][0]['snapshot']['total_cents'] = 1
    elif change == 'version':
        order['documents'][0]['version'] = 99
    else:
        order['documents'] = []
    with connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    app.config['INVOICE_EMAIL_SENDER'] = lambda snapshot: pytest.fail('must not send')
    result = process_document_job(app, job_id, payload)
    assert result['excluded'] == 1 and result['error_code'] == 'DOCUMENT_SNAPSHOT_UNAVAILABLE'
    assert load(app)['document_deliveries'][doc_id]['status'] == 'skipped'


def test_safe_delivery_failure_and_manual_retry_only(documents, caplog):
    app, order = documents
    doc_id = issue(app, order)
    job_id, payload = claim(app)
    attempts = []

    def fail(snapshot):
        attempts.append(snapshot['document_number'])
        raise RuntimeError('private provider response')

    app.config['INVOICE_EMAIL_SENDER'] = fail
    result = process_document_job(app, job_id, payload)
    assert result['failed'] == 1 and result['error_code'] == 'INVOICE_EMAIL_FAILED'
    assert 'private provider response' not in caplog.text
    assert 'INVOICE_EMAIL_FAILED' in caplog.text
    assert load(app)['document_deliveries'][doc_id]['status'] == 'failed'
    assert load(app)['invoice_email_status'] == 'failed'
    assert load(app)['invoice_email_error_code'] == 'INVOICE_EMAIL_FAILED'
    process_document_job(app, job_id, payload)
    assert len(attempts) == 1


@pytest.mark.parametrize(('kind', 'label', 'notice'), [
    ('proforma', 'Proforma invoice', 'Not a final invoice. Pending approval'),
    ('invoice', 'Final invoice', 'not newly signed'),
    ('credit_note', 'Credit note', 'does not confirm that a refund has been paid'),
    ('update', 'Order update', 'This is not a new invoice or charge, and is not proof of a refund.'),
])
def test_text_html_pdf_labels_and_worker_app_context(documents, monkeypatch, kind, label, notice):
    app, order = documents
    if kind == 'credit_note':
        order.update(credit_for_invoice='CBL-ORDER-1-I1', payments=[], total_cents=5000)
    doc_id = issue(app, order, kind, 'Test adjustment <not markup>')
    messages = []
    monkeypatch.setattr('app.invoice_email.send_message', messages.append)
    job_id, payload = claim(app)
    assert process_document_job(app, job_id, payload)['sent'] == 1
    message = messages[0]
    assert label.lower() in message['Subject']
    assert document_order(order, doc_id)['document_number'] in message['Subject']
    plain = message.get_body(preferencelist=('plain',)).get_content()
    html = message.get_body(preferencelist=('html',)).get_content()
    assert notice in plain and notice in html
    assert 'Status and terms reflect issuance; later changes may exist.' in plain
    assert 'Status and terms reflect issuance; later changes may exist.' in html
    assert '<not markup>' not in html and '&lt;not markup&gt;' in html
    attachment = next(message.iter_attachments())
    assert attachment.get_filename() == document_order(order, doc_id)['document_number'] + '.pdf'
    with fitz.open(stream=attachment.get_payload(decode=True), filetype='pdf') as pdf:
        text = ' '.join(page.get_text() for page in pdf)
    normalized = ' '.join(text.split())
    assert label.upper() in normalized
    assert notice in normalized
    assert 'Status and terms reflect issuance; later changes may exist.' in normalized
    if kind == 'credit_note':
        assert 'CBL-ORDER-1-I1' in plain and 'CBL-ORDER-1-I1' in html and 'CBL-ORDER-1-I1' in text
        assert 'Original employee terms' not in text
    if kind == 'update':
        assert message['Subject'].endswith('CBL-ORDER-1-U1')
        assert 'Test adjustment <not markup>' in plain and 'Test adjustment' in normalized


def test_update_numbering_does_not_issue_new_invoice(documents):
    app, order = documents
    invoice = issue(app, order, 'invoice')
    update = issue(app, order, 'update', 'Claim rejected')
    second_update = issue(app, order, 'update', 'Order fulfilled')
    assert [doc['number'] for doc in order['documents']] == [
        'CBL-ORDER-1-I1', 'CBL-ORDER-1-U1', 'CBL-ORDER-1-U2']
    assert document_order(order, invoice)['document_kind'] == 'invoice'
    assert document_order(order, update)['document_note'] == 'Claim rejected'
    assert document_order(order, second_update)['document_note'] == 'Order fulfilled'


def test_legacy_send_and_deliver_preserve_number_and_tracking(documents, monkeypatch):
    app, order = documents
    order.pop('workflow_version')
    with connect(app.config['DB']) as db:
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    messages = []
    monkeypatch.setattr('app.invoice_email.send_message', messages.append)
    delivered = deliver_invoice(app, order['id'])
    assert delivered['invoice_email_status'] == 'sent'
    assert messages[0]['Subject'] == 'CBL order invoice CBL-ORDER-1'
    assert next(messages[0].iter_attachments()).get_filename() == 'CBL-ORDER-1.pdf'
    assert 'document_deliveries' not in delivered
    with app.app_context():
        assert invoice_pdf(order).getvalue().startswith(b'%PDF')
    with pytest.raises(ValueError):
        deliver_invoice(app, order['id'])


def test_historical_document_download_stays_on_selected_snapshot(documents):
    app, order = documents
    proforma = issue(app, order)
    issue(app, order, 'invoice', 'Approved')
    with app.test_request_context('/orders/order-1/invoice'):
        html = render_template('invoice.html', order=document_order(order, proforma),
                               csrf_token=lambda: 'test')
    assert '/orders/order-1/invoice.pdf?document_id=' + proforma in html
    assert 'data-document-id="' + proforma + '"' in html
    assert 'CBL-ORDER-1-P1' in html and 'CBL-ORDER-1-I1' not in html


def test_deleted_order_overlays_historical_document_without_mutating_snapshot(documents):
    app, order = documents
    proforma = issue(app, order)
    original = deepcopy(order['documents'][0])
    order['lines'][0]['description'] = 'Replacement after proforma'
    order['total_cents'] = 3000
    issue(app, order, 'invoice', 'Approved')
    order.update(deleted_at='2026-12-10T12:00:00-05:00', deleted_by='admin',
                 deletion_reason='Cancelled by employee', deletion_requires_reconciliation=True,
                 order_status='Deleted')
    rendered = document_order(order, proforma)
    assert rendered['deleted_at'] == order['deleted_at']
    assert rendered['deleted_by'] == 'admin'
    assert rendered['deletion_reason'] == 'Cancelled by employee'
    assert rendered['deletion_requires_reconciliation'] is True
    assert rendered['order_status'] == 'Pending approval'
    assert rendered['total_cents'] == 10000
    assert rendered['lines'][0]['description'] == 'Original product'
    assert order['documents'][0] == original
    with fitz.open(stream=invoice_pdf(rendered).getvalue(), filetype='pdf') as pdf:
        assert 'DELETED' in ''.join(page.get_text() for page in pdf)


def test_email_resend_uses_selected_snapshot_with_current_deletion(documents, monkeypatch):
    app, order = documents
    proforma = issue(app, order)
    original = deepcopy(order['documents'][0])
    first_job, first_payload = claim(app, proforma)
    app.config['INVOICE_EMAIL_SENDER'] = lambda snapshot: None
    process_document_job(app, first_job, first_payload)
    order = load(app)
    order['lines'][0]['description'] = 'Replacement'
    order['order_status'] = 'Approved'
    invoice = issue(app, order, 'invoice')
    order.update(deleted_at='2026-12-10T12:00:00-05:00', deleted_by='admin',
                 deletion_reason='Cancelled', deletion_requires_reconciliation=True,
                 order_status='Deleted')
    later = order['document_deliveries'][proforma]['attempt_epoch'] + 61
    monkeypatch.setattr('app.order_documents.time.time', lambda: later)
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        enqueue_document(db, order, proforma, 'admin')
    sent, messages = [], []
    monkeypatch.setattr('app.invoice_email.send_message', messages.append)
    def sender(snapshot):
        sent.append(deepcopy(snapshot))
        send_invoice(snapshot)
    app.config['INVOICE_EMAIL_SENDER'] = sender
    job_id, payload = claim(app, proforma)
    assert process_document_job(app, job_id, payload)['sent'] == 1
    assert sent[0]['document_id'] == proforma != invoice
    assert sent[0]['deleted_at'] == order['deleted_at']
    assert sent[0]['order_status'] == 'Pending approval'
    assert sent[0]['lines'][0]['description'] == 'Original product'
    assert messages[0]['Subject'].startswith('DELETED')
    assert 'DELETED' in messages[0].get_body(preferencelist=('html',)).get_content()
    pdf_content = next(messages[0].iter_attachments()).get_payload(decode=True)
    with fitz.open(stream=pdf_content, filetype='pdf') as pdf:
        assert 'DELETED' in ''.join(page.get_text() for page in pdf)
    assert load(app)['documents'][0] == original


@pytest.mark.parametrize(('later_status', 'kind'), [('Approved', 'invoice'), ('Cancelled', 'proforma')])
def test_deferred_proforma_remains_issued_version(documents, monkeypatch, later_status, kind):
    app, order = documents
    proforma = issue(app, order)
    order['order_status'] = later_status
    order['lines'][0]['description'] = 'Later replacement'
    issue(app, order, kind, later_status)
    messages = []
    monkeypatch.setattr('app.invoice_email.send_message', messages.append)
    job_id, payload = claim(app, proforma)
    assert process_document_job(app, job_id, payload)['sent'] == 1
    plain = messages[0].get_body(preferencelist=('plain',)).get_content()
    html = messages[0].get_body(preferencelist=('html',)).get_content()
    assert 'Original product' in plain and 'Later replacement' not in plain
    assert 'Pending approval' in plain
    assert 'Status and terms reflect issuance; later changes may exist.' in plain
    assert 'Status and terms reflect issuance; later changes may exist.' in html


def test_deleted_order_pdf_route_keeps_historical_watermark(documents, monkeypatch):
    from app import create_app
    from test_app import acknowledge, seed, sale, buy

    fixture_app, _ = documents
    root = Path(fixture_app.config['DB']).parent
    monkeypatch.setenv('APP_MODE', 'demo')
    monkeypatch.setenv('BOOTSTRAP_TOKEN', 'test-token')
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False,
                      'DB': str(root / 'route.db'), 'SESSION_CACHE_DIR': str(root / 'sessions')})
    client = app.test_client()
    acknowledge(client)
    client.post('/auth/demo')
    seed(app)
    sale(client)
    order_id = buy(client).json['id']
    assert client.post('/api/orders/' + order_id + '/delete', json={}).status_code == 200
    response = client.get('/orders/' + order_id + '/invoice.pdf')
    assert response.status_code == 200
    with fitz.open(stream=response.data, filetype='pdf') as pdf:
        assert 'DELETED' in ''.join(page.get_text() for page in pdf)


def test_restore_cancels_queued_jobs_without_changing_snapshots(documents, monkeypatch):
    app, order = documents
    older = issue(app, order)
    current = issue(app, order, 'invoice')
    originals = deepcopy(order['documents'])
    old_attempt = order['document_deliveries'][current]['attempt_epoch']
    assert cancel_pending_document_deliveries(order)
    assert order['documents'] == originals
    for doc_id in (older, current):
        tracking = order['document_deliveries'][doc_id]
        assert tracking['status'] == 'skipped'
        assert tracking['error_code'] == 'DATABASE_RESTORED'
    assert order['invoice_email_status'] == 'skipped'
    assert order['invoice_email_error_code'] == 'DATABASE_RESTORED'
    assert not cancel_pending_document_deliveries(order)
    # Restore marks durable jobs skipped in the same transaction before requeue.
    with connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped'")
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    with connect(app.config['DB']) as db:
        with pytest.raises(ValueError, match='60 seconds'):
            enqueue_document(db, order, current, 'admin')
    monkeypatch.setattr('app.order_documents.time.time', lambda: old_attempt + 61)
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        job_id = enqueue_document(db, order, current, 'admin')
    assert job_id and load(app)['document_deliveries'][current]['status'] == 'queued'


def test_restore_sending_requires_review_and_cannot_be_resent(documents, monkeypatch):
    app, order = documents
    doc_id = issue(app, order)
    order['document_deliveries'][doc_id].update(status='sending', attempted_at='2026-12-14T14:00:00-05:00')
    original = deepcopy(order['documents'])
    assert cancel_pending_document_deliveries(order)
    delivery = order['document_deliveries'][doc_id]
    assert delivery['status'] == 'uncertain'
    assert delivery['error_code'] == 'DELIVERY_REVIEW_REQUIRED'
    assert delivery['recovery_reason'] == 'DATABASE_RESTORED'
    assert delivery['attempted_at'] == '2026-12-14T14:00:00-05:00'
    assert order['invoice_email_status'] == 'uncertain'
    assert order['invoice_email_error_code'] == 'DELIVERY_REVIEW_REQUIRED'
    assert order['documents'] == original
    assert not cancel_pending_document_deliveries(order)
    monkeypatch.setattr('app.order_documents.time.time', lambda: delivery['attempt_epoch'] + 3600)
    with connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped'")
        with pytest.raises(ValueError, match='review'):
            enqueue_document(db, order, doc_id, 'admin')


def test_restore_without_pending_delivery_and_unknown_explicit_id(documents):
    app, order = documents
    assert not cancel_pending_document_deliveries(order)
    doc_id = issue(app, order)
    for value in ('future-id', '', 0, ['invalid']):
        with pytest.raises(ValueError):
            document_order(order, value)
    assert document_order(order, doc_id)['document_id'] == doc_id


@pytest.mark.parametrize('sent', [True, False])
def test_review_uncertain_delivery_records_result_without_automatic_resend(documents, monkeypatch, sent):
    app, order = documents
    doc_id = issue(app, order)
    original = deepcopy(order['documents'])
    job_id = order['document_deliveries'][doc_id]['job_id']
    order['document_deliveries'][doc_id].update(status='sending', attempted_at='2026-12-14T14:00:00-05:00')
    cancel_pending_document_deliveries(order)
    attempt = order['document_deliveries'][doc_id]['attempt_epoch']
    with connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped' WHERE id=?", (job_id,))
        db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,?)',
                   (job_id, doc_id, 'employee@example.test', 'sending', None, '2026-12-14'))
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        assert review_document_delivery(db, order, doc_id, 'reviewer', '  Checked provider log  ', sent) is None
    latest = load(app)
    status = 'sent' if sent else 'failed'
    assert latest['document_deliveries'][doc_id]['status'] == status
    assert latest['invoice_email_status'] == status
    assert latest['documents'] == original
    assert latest['document_deliveries'][doc_id]['attempt_epoch'] == attempt
    with connect(app.config['DB']) as db:
        job = db.execute('SELECT status,result FROM notification_jobs WHERE id=?', (job_id,)).fetchone()
        assert job[0] == ('completed' if sent else 'failed')
        assert json.loads(job[1])['sent' if sent else 'failed'] == 1
        assert db.execute('SELECT status FROM notification_deliveries WHERE job_id=?', (job_id,)).fetchone()[0] == status
        actor, detail = db.execute("SELECT actor,payload FROM audit WHERE action='review_order_document_delivery'").fetchone()
        assert actor == 'reviewer'
        assert json.loads(detail)['reason'] == 'Checked provider log'
        assert json.loads(detail)['sent'] is sent
        assert db.execute('SELECT count(*) FROM notification_jobs').fetchone()[0] == 1
    if not sent:
        with connect(app.config['DB']) as db:
            with pytest.raises(ValueError, match='60 seconds'):
                enqueue_document(db, latest, doc_id, 'reviewer')
        monkeypatch.setattr('app.order_documents.time.time', lambda: attempt + 61)
        with connect(app.config['DB']) as db:
            enqueue_document(db, latest, doc_id, 'reviewer')
        assert load(app)['document_deliveries'][doc_id]['status'] == 'queued'


def test_review_validation_and_historical_mirroring(documents):
    app, order = documents
    old = issue(app, order)
    new = issue(app, order, 'invoice')
    order['document_deliveries'][old]['status'] = 'uncertain'
    original = deepcopy(order)
    for reason, sent in [('', True), ('   ', False), ('x' * 501, False),
                         ('reviewed', 1), ('reviewed', 'true'), (None, True)]:
        with connect(app.config['DB']) as db, pytest.raises(ValueError):
            review_document_delivery(db, order, old, 'reviewer', reason, sent)
        assert order == original
    for doc_id in (None, [], {}, 0, '', 'not-a-document'):
        with connect(app.config['DB']) as db, pytest.raises(ValueError):
            review_document_delivery(db, order, doc_id, 'reviewer', 'checked', True)
    for status in ('queued', 'sending', 'sent', 'failed', 'skipped'):
        order['document_deliveries'][old]['status'] = status
        with connect(app.config['DB']) as db, pytest.raises(ValueError):
            review_document_delivery(db, order, old, 'reviewer', 'checked', True)
    order['document_deliveries'][old]['status'] = 'uncertain'
    # A still-active durable job must not be resolved while a worker may send it.
    with connect(app.config['DB']) as db, pytest.raises(ValueError):
        review_document_delivery(db, order, old, 'reviewer', 'checked', True)
    with connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET status='skipped' WHERE id=?",
                   (order['document_deliveries'][old]['job_id'],))
        review_document_delivery(db, order, old, 'reviewer', 'checked', True)
    assert order['document_deliveries'][old]['status'] == 'sent'
    assert order['document_deliveries'][new]['status'] == 'queued'
    assert order['invoice_email_status'] == 'queued'
