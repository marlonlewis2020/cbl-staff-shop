import json
import os
import sqlite3
import subprocess
import sys
import threading
from io import BytesIO
from urllib.parse import urlsplit

import psycopg
import pytest

from app import create_app
from app.database import connect, initialize_postgres
from app.sale_notifications import enqueue, jobs, process_next
from test_app import buy, sale


@pytest.fixture
def postgresql_system(tmp_path, monkeypatch):
    url = os.getenv('CBL_POSTGRES_TEST_URL')
    if not url:
        pytest.skip('Set CBL_POSTGRES_TEST_URL to a disposable local PostgreSQL test database.')
    parsed = urlsplit(url)
    if (parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.query or parsed.fragment
            or not parsed.path.lstrip('/').startswith('cbl_test_') or '/' in parsed.path.lstrip('/')):
        pytest.fail('PostgreSQL integration tests require a local database named cbl_test_*.')
    with psycopg.connect(url, autocommit=True) as db:
        if db.execute("SELECT 1 FROM pg_namespace WHERE nspname='cbl_shop'").fetchone():
            pytest.fail('The test database already has a cbl_shop schema; refusing to overwrite it.')
    monkeypatch.setenv('APP_MODE', 'demo')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'unused.sqlite'))
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': url, 'SESSION_CACHE_DIR': str(tmp_path / 'sessions')})
    try:
        with connect(url) as db:
            db.execute("INSERT INTO settings VALUES('admins',?)", (json.dumps(['DEMO']),))
            db.execute("INSERT INTO settings VALUES('owners',?)", (json.dumps(['DEMO']),))
        client = app.test_client()
        client.post('/auth/demo')
        yield app, client, url
    finally:
        with psycopg.connect(url, autocommit=True) as db:
            db.execute('DROP SCHEMA cbl_shop CASCADE')


def test_postgresql_orders_reports_and_access(postgresql_system):
    app, client, url = postgresql_system
    sale(client, max_total_quantity=1)
    order = buy(client)
    assert order.status_code == 201
    assert buy(client, key='22345678-1234-1234-1234-123456789012').status_code == 400
    assert client.get('/api/orders').json[0]['id'] == order.json['id']
    assert client.get('/admin/reports').status_code == 200
    assert client.get('/admin/access').status_code == 200
    order_id = order.json['id']
    assert client.post(f'/api/orders/{order_id}/pickup', json={}).status_code == 200
    assert client.post(f'/admin/orders/{order_id}', json={
        'confirm_pickup': True, 'collection_signature_reference': 'Test signature'
    }).status_code == 200
    assert client.post(f'/admin/orders/{order_id}/payroll-payments', json={
        'action': 'record', 'amount_cents': 100, 'date': order.json['order_date'][:10], 'reference': 'Test payment'
    }).status_code == 200
    assert client.get('/admin/export.xlsx?sale_id=test-sale').status_code == 200
    with connect(url) as db:
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1
        data = json.loads(db.execute("SELECT payload FROM sales WHERE id='test-sale'").fetchone()[0])
        job = enqueue(db, data, 'admins', 'DEMO')
    assert jobs(app)[0]['id'] == job


def test_postgresql_backup_restore_and_sequence(postgresql_system):
    app, client, url = postgresql_system
    sale(client)
    order = buy(client)
    assert order.status_code == 201
    with connect(url) as db:
        db.execute("INSERT INTO notification_jobs(id,sale_id,kind,actor,created_at,updated_at,status,payload,result) VALUES(?,?,?,?,?,?,?,?,?)",
                   ('job', 'test-sale', 'employees', 'DEMO', '2026', '2026', 'queued', '{}', '{}'))
        db.execute("INSERT INTO pickup_response_tokens(id,order_id) VALUES('token','order')")
        db.execute("INSERT INTO login_codes(id,email) VALUES('old-code','user@example.com')")
    backup = client.get('/admin/database/backup')
    assert backup.status_code == 200 and backup.data.startswith(b'SQLite format 3\x00')
    with connect(url) as db:
        db.execute("DELETE FROM sales WHERE id='test-sale'")
        db.execute("DELETE FROM orders WHERE id=?", (order.json['id'],))
    stale = app.test_client()
    stale.post('/auth/demo')
    response = client.post('/admin/database/restore', data={'confirmation': 'RESTORE', 'backup': (BytesIO(backup.data), 'backup.sqlite')})
    assert response.status_code == 302
    assert stale.get('/api/orders').status_code == 401
    with connect(url) as db:
        assert db.execute("SELECT id FROM sales WHERE id='test-sale'").fetchone()
        assert db.execute('SELECT id FROM orders').fetchone()[0] == order.json['id']
        assert db.execute("SELECT status FROM notification_jobs WHERE id='job'").fetchone()[0] == 'skipped'
        assert db.execute("SELECT revoked FROM pickup_response_tokens WHERE id='token'").fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM login_codes').fetchone()[0] == 0
        previous = db.execute('SELECT rowid FROM orders').fetchone()[0]
        db.execute("INSERT INTO orders(id) VALUES('next-order')")
        assert db.execute("SELECT rowid FROM orders WHERE id='next-order'").fetchone()[0] > previous


def test_postgresql_restore_rolls_back_invalid_data(postgresql_system, tmp_path):
    app, client, url = postgresql_system
    sale(client)
    backup = client.get('/admin/database/backup')
    path = tmp_path / 'invalid.sqlite'
    path.write_bytes(backup.data)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO sales VALUES(NULL,'{}')")
    response = client.post('/admin/database/restore', data={
        'confirmation': 'RESTORE', 'backup': (BytesIO(path.read_bytes()), 'backup.sqlite')
    })
    assert response.status_code == 500
    with connect(url) as db:
        assert db.execute("SELECT id FROM sales WHERE id='test-sale'").fetchone()


def test_postgresql_concurrent_order_limit(postgresql_system):
    app, client, url = postgresql_system
    sale(client, max_total_quantity=1)
    barrier = threading.Barrier(2)
    results = []
    def submit(key):
        own = app.test_client()
        own.post('/auth/demo')
        items = [dict(sku='AA583001', uom='Case', quantity=1)]
        quote = own.post('/api/quote', json=dict(items=items, sale_id='test-sale', payment_method=None))
        assert quote.status_code == 200
        barrier.wait(timeout=10)
        result = own.post('/api/orders', json=dict(
            request_id=key, sale_id='test-sale', payment_method=None, items=items,
            location='Head Office', authorize=True, quote_token=quote.json['quote_token'],
            quoted_total_cents=quote.json['total_cents']
        ))
        results.append(result.status_code)
    threads = [threading.Thread(target=submit, args=(f'{i}2345678-1234-1234-1234-123456789012',)) for i in (1, 2)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=20)
    assert all(not thread.is_alive() for thread in threads)
    assert sorted(results) == [201, 400]
    with connect(url) as db:
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1


def test_postgresql_rejects_incompatible_existing_schema(postgresql_system):
    _, _, url = postgresql_system
    with psycopg.connect(url, autocommit=True) as db:
        db.execute('ALTER TABLE cbl_shop.orders DROP COLUMN sync_status')
    with pytest.raises(ValueError, match='incompatible schema'):
        initialize_postgres(url)


def test_postgresql_rejects_reordered_columns(postgresql_system):
    _, _, url = postgresql_system
    with psycopg.connect(url, autocommit=True) as db:
        db.execute('ALTER TABLE cbl_shop.audit RENAME COLUMN at TO temporary_name')
        db.execute('ALTER TABLE cbl_shop.audit RENAME COLUMN actor TO at')
        db.execute('ALTER TABLE cbl_shop.audit RENAME COLUMN temporary_name TO actor')
    with pytest.raises(ValueError, match='incompatible schema'):
        initialize_postgres(url)


def test_postgresql_email_authentication(postgresql_system, tmp_path, monkeypatch):
    _, _, url = postgresql_system
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('SECRET_KEY', 's' * 64)
    monkeypatch.setenv('MASTER_EMAIL', 'owner@example.test')
    monkeypatch.setenv('MASTER_VERIFICATION_CODE', 'test-master-code')
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': url, 'SESSION_CACHE_DIR': str(tmp_path / 'live-sessions')})
    user = dict(sub='bamboo:test:1', bamboo_id='1', employee_id='1', name='Test Owner',
                email='owner@example.test', location='Head Office', active=True, permanent=True)
    bamboo = app.extensions['bamboohr']
    bamboo.find_email = lambda email: dict(user)
    bamboo.employee = lambda employee_id: dict(user)
    bamboo.admin_candidates = lambda: [dict(user)]
    client = app.test_client()
    assert client.post('/auth/email/request', data={'email': user['email']}).status_code == 200
    assert client.post('/auth/email/verify', data={'code': 'test-master-code'}).status_code == 302
    assert client.get('/admin/access').status_code == 200
    assert client.post('/auth/email/verify', data={'code': 'test-master-code'}).status_code == 400
    with connect(url) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='bootstrap_master_owner'").fetchone()[0] == 1


def test_postgresql_notification_queue(postgresql_system):
    app, client, url = postgresql_system
    sale(client)
    with connect(url) as db:
        data = json.loads(db.execute("SELECT payload FROM sales WHERE id='test-sale'").fetchone()[0])
        job = enqueue(db, data, 'employees', 'DEMO')
    user = dict(sub='bamboo:test:1', name='Test Employee', email='employee@example.test',
                location='Head Office', active=True, permanent=True, hire_date='2020-01-01')
    app.extensions['bamboohr'].eligible_users = lambda: [user]
    sent = []
    app.config['SALE_EMAIL_SENDER'] = lambda *args: sent.append(args[1]['sub'])
    assert process_next(app) is True
    assert process_next(app) is False
    assert sent == [user['sub']]
    with connect(url) as db:
        assert db.execute('SELECT status FROM notification_jobs WHERE id=?', (job,)).fetchone()[0] == 'completed'
        assert db.execute('SELECT status FROM notification_deliveries WHERE job_id=?', (job,)).fetchone()[0] == 'sent'


def test_postgresql_selected_by_database_path(postgresql_system, tmp_path, monkeypatch):
    _, _, url = postgresql_system
    monkeypatch.setenv('DATABASE_PATH', url)
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'SESSION_CACHE_DIR': str(tmp_path / 'configured-sessions')})
    assert app.config['DB'] == url
    client = app.test_client()
    client.post('/auth/demo')
    assert client.get('/admin/access').status_code == 200


def test_restore_sqlite_backup_to_postgresql(postgresql_system, tmp_path, monkeypatch):
    _, client, url = postgresql_system
    sqlite_path = tmp_path / 'source.sqlite'
    sqlite_app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': str(sqlite_path), 'SESSION_CACHE_DIR': str(tmp_path / 'sqlite-sessions')})
    sqlite_client = sqlite_app.test_client()
    sqlite_client.post('/auth/demo')
    with sqlite3.connect(sqlite_path) as db:
        db.execute("INSERT INTO settings VALUES('admins',?)", (json.dumps(['DEMO']),))
        db.execute("INSERT INTO settings VALUES('owners',?)", (json.dumps(['DEMO']),))
    sale(sqlite_client)
    order = buy(sqlite_client)
    assert order.status_code == 201
    with sqlite3.connect(sqlite_path) as db:
        db.execute("INSERT INTO orders(rowid,id) VALUES(42,'historical-order')")
    backup = sqlite_client.get('/admin/database/backup')
    response = client.post('/admin/database/restore', data={
        'confirmation': 'RESTORE', 'backup': (BytesIO(backup.data), 'backup.sqlite')
    })
    assert response.status_code == 302
    with connect(url) as db:
        assert db.execute("SELECT rowid FROM orders WHERE id='historical-order'").fetchone()[0] == 42
        assert db.execute('SELECT id FROM orders WHERE id=?', (order.json['id'],)).fetchone()
        db.execute("INSERT INTO orders(id) VALUES('new-order')")
        assert db.execute("SELECT rowid FROM orders WHERE id='new-order'").fetchone()[0] == 43
    with sqlite3.connect(sqlite_path) as db:
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 2


def test_postgresql_database_utilities(postgresql_system):
    _, client, url = postgresql_system
    sale(client)
    order = buy(client).json
    env = dict(os.environ, DATABASE_PATH=url, APP_MODE='demo')
    diagnostic = subprocess.run([sys.executable, 'diagnose_invoice_email.py', order['id']], env=env, capture_output=True, text=True)
    assert diagnostic.returncode == 0, diagnostic.stderr
    assert 'Order found: yes' in diagnostic.stdout
    update = subprocess.run([sys.executable, 'apply_catalog_images.py'], env=env, capture_output=True, text=True)
    assert update.returncode == 0, update.stderr
    with connect(url) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='apply_pcj_images'").fetchone()[0] == 1
