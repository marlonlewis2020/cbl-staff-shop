import json
import os
import sqlite3
import ssl
import subprocess
import sys
import threading
import uuid
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import urlsplit

import pymysql
import pytest

from app import create_app
from app.database import connect, database_path, initialize_mysql, mysql_connection, mysql_server_kind, mysql_sql
from app.sale_notifications import enqueue, jobs, process_next
from export_sqlite_to_mysql import export
from test_app import buy, sale


@pytest.fixture
def mysql_system(tmp_path, monkeypatch):
    base = os.getenv('CBL_MYSQL_TEST_URL')
    if not base:
        pytest.skip('Set CBL_MYSQL_TEST_URL to a disposable local MySQL server.')
    parsed = urlsplit(base)
    if (parsed.scheme != 'mysql' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1')
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        pytest.fail('MySQL tests require a local server URL without a database.')
    name = 'cbl_test_' + uuid.uuid4().hex
    server = pymysql.connect(host=parsed.hostname, port=parsed.port or 3306,
                             user=parsed.username, password=parsed.password, autocommit=True)
    created = False
    try:
        with server.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin')
            created = True
        url = base.rstrip('/') + '/' + name
        monkeypatch.setenv('APP_MODE', 'demo')
        monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'unused.sqlite'))
        app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': url,
                          'SESSION_CACHE_DIR': str(tmp_path / 'sessions')})
        with connect(url) as db:
            db.execute("INSERT INTO settings VALUES('admins',?)", (json.dumps(['DEMO']),))
            db.execute("INSERT INTO settings VALUES('owners',?)", (json.dumps(['DEMO']),))
        client = app.test_client()
        client.post('/auth/demo')
        yield app, client, url
    finally:
        if created:
            with server.cursor() as cursor:
                cursor.execute(f'DROP DATABASE `{name}`')
        server.close()


def test_mysql_orders_access_backup_and_restore(mysql_system):
    app, client, url = mysql_system
    sale(client, max_total_quantity=1)
    order = buy(client)
    assert order.status_code == 201
    assert buy(client, key='22345678-1234-1234-1234-123456789012').status_code == 400
    assert client.get('/admin/reports').status_code == 200
    assert client.get('/admin/access').status_code == 200
    with connect(url) as db:
        db.execute('INSERT INTO access_blocks VALUES(?,1,1) ON CONFLICT(subject) DO UPDATE SET blocked=1,version=version+1', ('example',))
        db.execute('INSERT INTO access_blocks VALUES(?,1,1) ON CONFLICT(subject) DO UPDATE SET blocked=1,version=version+1', ('example',))
        assert db.execute('SELECT version FROM access_blocks WHERE subject=?', ('example',)).fetchone()[0] == 2
        db.execute("INSERT INTO login_codes(id,email) VALUES('code','user@example.test')")
        db.execute("INSERT INTO pickup_response_tokens(id,order_id) VALUES('token','order')")
        db.execute("INSERT INTO notification_jobs(id,status) VALUES('job','queued')")
    backup = client.get('/admin/database/backup')
    assert backup.status_code == 200 and backup.data.startswith(b'SQLite format 3\x00')
    with connect(url) as db:
        db.execute('DELETE FROM orders')
    stale = app.test_client()
    stale.post('/auth/demo')
    response = client.post('/admin/database/restore', data={
        'confirmation': 'RESTORE', 'backup': (BytesIO(backup.data), 'backup.sqlite')})
    assert response.status_code == 302
    assert stale.get('/api/orders').status_code == 401
    with connect(url) as db:
        assert db.execute('SELECT id FROM orders').fetchone()[0] == order.json['id']
        assert db.execute('SELECT COUNT(*) FROM login_codes').fetchone()[0] == 0
        assert db.execute("SELECT revoked FROM pickup_response_tokens WHERE id='token'").fetchone()[0] == 1
        assert db.execute("SELECT status FROM notification_jobs WHERE id='job'").fetchone()[0] == 'skipped'
        previous = db.execute('SELECT rowid FROM orders').fetchone()[0]
        db.execute("INSERT INTO orders(id) VALUES('new-order')")
        assert db.execute("SELECT rowid FROM orders WHERE id='new-order'").fetchone()[0] > previous


def test_mysql_restore_rolls_back_invalid_data(mysql_system, tmp_path):
    _, client, url = mysql_system
    sale(client)
    backup = client.get('/admin/database/backup')
    path = tmp_path / 'invalid.sqlite'
    path.write_bytes(backup.data)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO sales VALUES(NULL,'{}')")
    response = client.post('/admin/database/restore', data={
        'confirmation': 'RESTORE', 'backup': (BytesIO(path.read_bytes()), 'backup.sqlite')})
    assert response.status_code == 500
    with connect(url) as db:
        assert db.execute("SELECT id FROM sales WHERE id='test-sale'").fetchone()


def test_mysql_concurrent_order_limit(mysql_system):
    app, client, url = mysql_system
    sale(client, max_total_quantity=1)
    barrier = threading.Barrier(2)
    results = []
    def submit(key):
        own = app.test_client()
        own.post('/auth/demo')
        items = [dict(sku='AA583001', uom='Case', quantity=1)]
        quoted = own.post('/api/quote', json=dict(items=items, sale_id='test-sale', payment_method=None))
        barrier.wait(timeout=10)
        response = own.post('/api/orders', json=dict(
            request_id=key, sale_id='test-sale', payment_method=None, items=items,
            location='Head Office', authorize=True, quote_token=quoted.json['quote_token'],
            quoted_total_cents=quoted.json['total_cents']))
        results.append(response.status_code)
    threads = [threading.Thread(target=submit, args=(f'{i}2345678-1234-1234-1234-123456789012',)) for i in (1, 2)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads)
    assert sorted(results) == [201, 400]
    with connect(url) as db:
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1


def test_mysql_schema_validation(mysql_system):
    _, _, url = mysql_system
    with connect(url) as db:
        db.execute('ALTER TABLE orders DROP COLUMN sync_status')
    with pytest.raises(ValueError, match='incompatible schema'):
        initialize_mysql(url)


def test_mysql_rejects_wrong_column_default(mysql_system):
    _, _, url = mysql_system
    with connect(url) as db:
        db.execute("ALTER TABLE orders ALTER COLUMN sync_status SET DEFAULT 'wrong'")
    with pytest.raises(ValueError, match='incompatible schema'):
        initialize_mysql(url)


def test_mysql_index_comparisons_preserve_case_and_spaces(mysql_system):
    _, _, url = mysql_system
    with connect(url) as db:
        for value in ('case', 'Case', 'case '):
            db.execute('INSERT INTO sales VALUES(?,?)', (value, value))
        for value in ('case', 'Case', 'case '):
            assert db.execute('SELECT payload FROM sales WHERE id=?', (value,)).fetchone()[0] == value


def test_mysql_pool_reuses_connections_and_clears_transactions_and_locks(mysql_system):
    _, _, url = mysql_system
    db = connect(url)
    identity = db.execute('SELECT CONNECTION_ID()').fetchone()[0]
    lock_name = db.lock_name
    db.execute("INSERT INTO sales VALUES('rolled-back','{}')")
    db.close()
    with connect(url) as reused:
        assert reused.execute('SELECT CONNECTION_ID()').fetchone()[0] == identity
        assert reused.execute("SELECT id FROM sales WHERE id='rolled-back'").fetchone() is None
        assert reused.execute('SELECT IS_FREE_LOCK(?)', (lock_name,)).fetchone()[0] == 1
        with connect(url) as concurrent:
            assert concurrent.execute('SELECT CONNECTION_ID()').fetchone()[0] != identity
    with pytest.raises(ValueError):
        with connect(url) as db:
            db.execute("INSERT INTO sales VALUES('failed','{}')")
            raise ValueError('rollback')
    with connect(url) as db:
        assert db.execute("SELECT id FROM sales WHERE id='failed'").fetchone() is None


def test_mysql_pool_reconnects_after_server_closes_idle_connection(mysql_system):
    _, _, url = mysql_system
    db = connect(url)
    previous = db.execute('SELECT CONNECTION_ID()').fetchone()[0]
    db.close()
    parsed = urlsplit(url)
    with pymysql.connect(host=parsed.hostname, port=parsed.port, user=parsed.username,
                         password=parsed.password, autocommit=True) as server:
        with server.cursor() as cursor:
            cursor.execute('KILL CONNECTION %s', (previous,))
    with connect(url) as replacement:
        assert replacement.execute('SELECT CONNECTION_ID()').fetchone()[0] != previous


def test_mysql_closed_wrapper_cannot_use_a_released_connection(mysql_system):
    _, _, url = mysql_system
    old = connect(url)
    old.close()
    with connect(url) as current:
        with pytest.raises(pymysql.InterfaceError, match='closed'):
            old.execute("INSERT INTO sales VALUES('unexpected','{}')")
        assert current.execute("SELECT id FROM sales WHERE id='unexpected'").fetchone() is None


def test_mysql_pool_discards_connection_when_lock_release_fails(mysql_system):
    _, _, url = mysql_system
    db = connect(url)
    identity = db.execute('SELECT CONNECTION_ID()').fetchone()[0]
    db.begin_write()
    assert db.execute('SELECT RELEASE_LOCK(?)', (db.lock_name,)).fetchone()[0] == 1
    with pytest.raises(RuntimeError, match='Could not release'):
        db.close()
    assert not db.raw.open
    with connect(url) as replacement:
        assert replacement.execute('SELECT CONNECTION_ID()').fetchone()[0] != identity


def test_mysql_pool_limits_concurrent_leases(monkeypatch):
    import app.database as database
    created=[]
    class Raw:
        open=True
        def ping(self,reconnect=False):pass
        def close(self):self.open=False
    def make_raw(_):
        raw=Raw();created.append(raw);return raw
    monkeypatch.setattr(database,'mysql_connection',make_raw)
    monkeypatch.setattr(database,'MYSQL_POOL_WAIT_SECONDS',0)
    pool=database.MySQLPool('mysql://test@localhost/shop')
    leases=[pool.acquire() for _ in range(database.MYSQL_POOL_SIZE)]
    with pytest.raises(RuntimeError, match='pool is exhausted'):
        pool.acquire()
    pool.release(leases.pop())
    leases.append(pool.acquire())
    assert len(created)==database.MYSQL_POOL_SIZE
    for raw in leases:pool.release(raw)


def test_mysql_discards_connection_when_lock_acquisition_fails(monkeypatch):
    import app.database as database
    created=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*_):return None
        def execute(self,query,parameters=None):
            if 'GET_LOCK' in query:raise pymysql.OperationalError(2013,'connection lost')
    class Raw:
        open=True
        def cursor(self):return Cursor()
        def close(self):self.open=False
    def make_raw(_):
        raw=Raw();created.append(raw);return raw
    monkeypatch.setattr(database,'mysql_connection',make_raw)
    pool=database.MySQLPool('mysql://test@localhost/shop')
    monkeypatch.setattr(database,'mysql_pool',lambda _:pool)
    db=connect('mysql://test@localhost/shop')
    with pytest.raises(pymysql.OperationalError):
        db.begin_write()
    assert db.closed and not created[0].open
    replacement=pool.acquire()
    assert replacement is not created[0]
    pool.discard(replacement)


def test_idle_worker_polls_reuse_one_mysql_connection(monkeypatch):
    import app.database as database
    created = []
    class Cursor:
        def __init__(self):self.query=''
        def __enter__(self):return self
        def __exit__(self,*_):return None
        def execute(self,query,parameters=None):self.query=query
        def fetchone(self):
            return (1,) if 'GET_LOCK' in self.query or 'RELEASE_LOCK' in self.query else None
    class Raw:
        open=True
        def cursor(self):return Cursor()
        def ping(self,reconnect=False):pass
        def commit(self):pass
        def rollback(self):pass
        def close(self):self.open=False
    def make_raw(_):
        raw=Raw();created.append(raw);return raw
    monkeypatch.setattr(database,'mysql_connection',make_raw)
    pool=database.MySQLPool('mysql://test@localhost/shop')
    monkeypatch.setattr(database,'mysql_pool',lambda _:pool)
    app=SimpleNamespace(config={'DB':'mysql://test@localhost/shop'})
    for _ in range(1201):
        assert not process_next(app)
    assert len(created)==1


def test_mysql_authentication_notifications_and_utilities(mysql_system, tmp_path, monkeypatch):
    _, client, url = mysql_system
    sale(client)
    order = buy(client).json
    with connect(url) as db:
        data = json.loads(db.execute("SELECT payload FROM sales WHERE id='test-sale'").fetchone()[0])
        job = enqueue(db, data, 'employees', 'DEMO')
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('SECRET_KEY', 's' * 64)
    monkeypatch.setenv('MASTER_EMAIL', 'owner@example.test')
    monkeypatch.setenv('MASTER_VERIFICATION_CODE', 'test-master-code')
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': url,
                      'SESSION_CACHE_DIR': str(tmp_path / 'live-sessions')})
    user = dict(sub='bamboo:test:1', bamboo_id='1', employee_id='1', name='Test Owner',
                email='owner@example.test', location='Head Office', active=True, permanent=True,
                hire_date='2020-01-01')
    bamboo = app.extensions['bamboohr']
    bamboo.find_email = lambda email: dict(user)
    bamboo.employee = lambda employee_id: dict(user)
    bamboo.admin_candidates = lambda: [dict(user)]
    bamboo.eligible_users = lambda: [dict(user)]
    login = app.test_client()
    assert login.post('/auth/email/request', data={'email': user['email']}).status_code == 200
    assert login.post('/auth/email/verify', data={'code': 'test-master-code'}).status_code == 302
    assert login.get('/admin/access').status_code == 200
    assert login.post('/auth/email/verify', data={'code': 'test-master-code'}).status_code == 400
    sent = []
    app.config['SALE_EMAIL_SENDER'] = lambda *args: sent.append(args[1]['sub'])
    assert process_next(app) is True
    assert sent == [user['sub']]
    assert jobs(app)[0]['id'] == job
    env = dict(os.environ, DATABASE_PATH=url, APP_MODE='demo')
    diagnostic = subprocess.run([sys.executable, 'diagnose_invoice_email.py', order['id']], env=env, capture_output=True, text=True)
    assert diagnostic.returncode == 0, diagnostic.stderr
    assert 'Order found: yes' in diagnostic.stdout
    update = subprocess.run([sys.executable, 'apply_catalog_images.py'], env=env, capture_output=True, text=True)
    assert update.returncode == 0, update.stderr


def test_sqlite_export_and_mysql_import(mysql_system, tmp_path):
    _, client, url = mysql_system
    path = tmp_path / 'source.sqlite'
    source_app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': str(path),
                             'SESSION_CACHE_DIR': str(tmp_path / 'sqlite-sessions')})
    source_client = source_app.test_client()
    source_client.post('/auth/demo')
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO settings VALUES('admins',?)", (json.dumps(['DEMO']),))
    sale(source_client)
    order = buy(source_client)
    assert order.status_code == 201
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO sales VALUES(?,?)", ('special', "Unicode: \u2603 ' \\ ;\n"))
        db.execute("INSERT INTO orders(rowid,id) VALUES(42,'historical')")
        db.execute("INSERT INTO orders(rowid,id) VALUES(0,'zero')")
        db.execute("INSERT INTO login_codes(id) VALUES('old-code')")
        db.execute("INSERT INTO pickup_response_tokens(id) VALUES('old-token')")
        db.execute("INSERT INTO notification_jobs(id,status) VALUES('old-job','queued')")
    output = tmp_path / 'migration.sql'
    export(path, output)
    with connect(url) as db:
        for table in ('access_blocks', 'audit', 'login_codes', 'login_requests', 'notification_deliveries',
                      'notification_jobs', 'orders', 'pickup_response_tokens', 'products', 'sales', 'settings'):
            db.execute(f'DELETE FROM `{table}`')
    script = output.read_text(encoding='utf-8')
    with pymysql.connect(host=urlsplit(url).hostname, port=urlsplit(url).port,
                         user=urlsplit(url).username, password=urlsplit(url).password,
                         database=urlsplit(url).path[1:]) as db:
        with db.cursor() as cursor:
            for statement in script.split(';'):
                if statement.strip():
                    cursor.execute(statement)
    with connect(url) as db:
        assert db.execute("SELECT payload FROM sales WHERE id='special'").fetchone()[0] == "Unicode: \u2603 ' \\ ;\n"
        assert db.execute("SELECT rowid FROM orders WHERE id='historical'").fetchone()[0] == 42
        assert db.execute("SELECT rowid FROM orders WHERE id='zero'").fetchone()[0] == 0
        assert db.execute('SELECT id FROM orders WHERE id=?', (order.json['id'],)).fetchone()
        assert db.execute('SELECT COUNT(*) FROM login_codes').fetchone()[0] == 0
        assert db.execute("SELECT revoked FROM pickup_response_tokens WHERE id='old-token'").fetchone()[0] == 1
        assert db.execute("SELECT status FROM notification_jobs WHERE id='old-job'").fetchone()[0] == 'skipped'
        db.execute("INSERT INTO orders(id) VALUES('next-order')")
        assert db.execute("SELECT rowid FROM orders WHERE id='next-order'").fetchone()[0] == 43


def test_export_rejects_bad_keys_without_leaving_partial_file(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_MODE', 'demo')
    path = tmp_path / 'source.sqlite'
    create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': str(path),
                'SESSION_CACHE_DIR': str(tmp_path / 'sessions')})
    with sqlite3.connect(path) as db:
        db.execute('INSERT INTO sales VALUES(?,?)', ('x' * 256, '{}'))
    output = tmp_path / 'migration.sql'
    with pytest.raises(ValueError, match='overlong indexed value'):
        export(path, output)
    assert not output.exists()


def test_mysql_url_and_sql_adapter():
    assert database_path('mysql://user:password@localhost/shop') == 'mysql://user:password@localhost/shop'
    with pytest.raises(ValueError):
        database_path('mysql://user@localhost/shop?unsafe=true')
    assert mysql_sql("SELECT value FROM settings WHERE key='key' AND key=?") == "SELECT value FROM settings WHERE `key`='key' AND `key`=%s"


@pytest.mark.parametrize(('version', 'kind'), [
    ('8.0.23', 'MySQL'), ('8.0.44', 'MySQL'), ('11.8.9-MariaDB-log', 'MariaDB'),
    ('5.5.5-11.8.9-MariaDB', 'MariaDB'),
])
def test_mysql_supported_versions(version, kind):
    assert mysql_server_kind(version) == kind


@pytest.mark.parametrize('version', ['8.0.22', '11.7.2-MariaDB', '5.5.5-10.11.1-MariaDB', 'unknown'])
def test_mysql_unsupported_versions(version):
    with pytest.raises(ValueError, match='required'):
        mysql_server_kind(version)


def test_mysql_remote_connection_requires_verified_tls(monkeypatch):
    seen = {}
    monkeypatch.setattr(pymysql, 'connect', lambda **kwargs: seen.update(kwargs))
    mysql_connection('mysql://test:secret@remote.example/shop')
    assert seen['ssl'].verify_mode == ssl.CERT_REQUIRED
    assert seen['ssl'].check_hostname
