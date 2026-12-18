"""Owner-only SQLite snapshots and guarded full restores."""
import io
import json
import secrets
import sqlite3
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import psycopg
import pymysql
from flask import abort, flash, g, redirect, request, send_file, session

from .domain import now
from .database import connect, postgres, mysql, external

MAX_DATABASE_BYTES = 256 * 1024 * 1024

SQLITE_TABLES = {
    'access_blocks': 'CREATE TABLE access_blocks (subject TEXT PRIMARY KEY, blocked INTEGER NOT NULL, version INTEGER NOT NULL)',
    'audit': 'CREATE TABLE audit (at TEXT, actor TEXT, action TEXT, detail TEXT)',
    'login_codes': 'CREATE TABLE login_codes (id TEXT PRIMARY KEY, email TEXT, employee_id TEXT, digest TEXT, expires REAL, attempts INTEGER DEFAULT 0, consumed INTEGER DEFAULT 0, owner TEXT)',
    'login_requests': 'CREATE TABLE login_requests (email_hash TEXT, ip_hash TEXT, at REAL)',
    'notification_deliveries': 'CREATE TABLE notification_deliveries (job_id TEXT,recipient_key TEXT,email TEXT,status TEXT,error_code TEXT,updated_at TEXT,PRIMARY KEY(job_id,recipient_key))',
    'notification_jobs': 'CREATE TABLE notification_jobs (id TEXT PRIMARY KEY,sale_id TEXT,kind TEXT,actor TEXT,created_at TEXT,updated_at TEXT,status TEXT,payload TEXT,result TEXT)',
    'orders': 'CREATE TABLE orders (id TEXT PRIMARY KEY, employee TEXT, campaign TEXT, total INTEGER, payload TEXT, sync_status TEXT DEFAULT "pending", UNIQUE(employee,campaign,id))',
    'order_requests': 'CREATE TABLE order_requests (id TEXT PRIMARY KEY, employee TEXT, campaign TEXT, payload TEXT)',
    'pickup_response_tokens': 'CREATE TABLE pickup_response_tokens (id TEXT PRIMARY KEY,order_id TEXT,subject TEXT,email TEXT,bamboo_id TEXT,expires REAL,used_at TEXT,answer TEXT,revoked INTEGER DEFAULT 0)',
    'products': 'CREATE TABLE products (sku TEXT PRIMARY KEY, payload TEXT, deleted INTEGER DEFAULT 0)',
    'sales': 'CREATE TABLE sales (id TEXT PRIMARY KEY, payload TEXT)',
    'settings': 'CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)',
}
ORDERED_TABLES = {'orders', 'notification_jobs'}


def create_sqlite_schema(db):
    for sql in SQLITE_TABLES.values():
        db.execute(sql)


def table_columns(db, table):
    return [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]


def external_backup(dbpath, path):
    with connect(dbpath) as source, closing(sqlite3.connect(path)) as target, target:
        if mysql(dbpath):
            source.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            source.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
        else:
            source.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        create_sqlite_schema(target)
        for table in SQLITE_TABLES:
            columns = table_columns(target, table)
            if table in ORDERED_TABLES:
                columns.insert(0, 'rowid')
            names = ','.join(f'"{name}"' for name in columns)
            query = f'SELECT {names} FROM "{table}"'
            if table in ORDERED_TABLES:
                query += ' ORDER BY rowid'
            cursor = source.execute(query)
            placeholders = ','.join('?' for _ in columns)
            while rows := cursor.fetchmany(1000):
                target.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', rows)


def postgres_restore(dbpath, source):
    from psycopg import sql
    with connect(dbpath) as destination:
        destination.begin_write()
        names = ','.join(f'"{name}"' for name in SQLITE_TABLES)
        destination.execute(f'TRUNCATE TABLE {names} RESTART IDENTITY')
        for table in SQLITE_TABLES:
            columns = table_columns(source, table)
            if table in ORDERED_TABLES:
                columns.insert(0, 'rowid')
            names = ','.join(f'"{name}"' for name in columns)
            placeholders = ','.join('?' for _ in columns)
            cursor = source.execute(f'SELECT {names} FROM "{table}"')
            while rows := cursor.fetchmany(1000):
                destination.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', rows)
            if table in ORDERED_TABLES:
                highest = source.execute(f'SELECT MAX(rowid) FROM "{table}"').fetchone()[0]
                next_id = max(1, (highest or 0) + 1)
                sequence = destination.raw.execute(
                    "SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE c.oid=pg_get_serial_sequence(%s,'rowid')::regclass",
                    (f'cbl_shop.{table}',)
                ).fetchone()
                if not sequence:
                    raise ValueError(f'Identity sequence is missing for {table}.')
                destination.raw.execute(
                    sql.SQL('ALTER SEQUENCE {} RESTART WITH {}').format(
                        sql.Identifier(*sequence), sql.Literal(next_id)
                    )
                )


def mysql_restore(dbpath, source):
    with connect(dbpath) as destination:
        destination.begin_write()
        for table in SQLITE_TABLES:
            destination.execute(f'DELETE FROM "{table}"')
        for table in SQLITE_TABLES:
            columns = table_columns(source, table)
            if table in ORDERED_TABLES:
                columns.insert(0, 'rowid')
            names = ','.join(f'"{name}"' for name in columns)
            placeholders = ','.join('?' for _ in columns)
            cursor = source.execute(f'SELECT {names} FROM "{table}"')
            while rows := cursor.fetchmany(1000):
                destination.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', rows)


class DatabaseActivity:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.restoring = False

    def enter(self, restore=False):
        with self.lock:
            if self.restoring or (restore and self.active):
                return False
            if restore:
                self.restoring = True
            else:
                self.active += 1
            return True

    def leave(self, restore=False):
        with self.lock:
            if restore:
                self.restoring = False
            else:
                self.active -= 1


def session_generation(dbpath):
    with closing(connect(dbpath)) as db:
        row = db.execute("SELECT value FROM settings WHERE key='session_generation'").fetchone()
    return row[0] if row else None


def schema(db):
    return db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
    ).fetchall()


def register(app, admin):
    activity = DatabaseActivity()
    app.extensions['database_activity'] = activity

    @app.before_request
    def guard_database_activity():
        restore = request.path == '/admin/database/restore' and request.method == 'POST'
        if restore:
            request.max_content_length = MAX_DATABASE_BYTES + 65536
        if not activity.enter(restore):
            return 'Database maintenance is in progress or other activity is running. Please try again.', 503
        g.database_activity = restore

    @app.teardown_request
    def release_database_activity(error):
        restore = g.pop('database_activity', None)
        if restore is not None:
            activity.leave(restore)

    def owner():
        user = admin()
        with closing(connect(app.config['DB'])) as db:
            row = db.execute("SELECT value FROM settings WHERE key='owners'").fetchone()
        if not row or user['sub'] not in json.loads(row[0]):
            abort(403)
        return user

    @app.get('/admin/database/backup')
    def backup_database():
        owner()
        with tempfile.TemporaryDirectory(prefix='cbl-backup-') as directory:
            path = Path(directory) / 'backup.sqlite'
            if external(app.config['DB']):
                external_backup(app.config['DB'], path)
            else:
                with closing(sqlite3.connect(app.config['DB'])) as source, closing(sqlite3.connect(path)) as backup:
                    source.backup(backup)
            if path.stat().st_size > MAX_DATABASE_BYTES:
                abort(413, description='Database exceeds the 256 MiB backup limit. Contact system support.')
            data = io.BytesIO(path.read_bytes())
        return send_file(data, as_attachment=True, download_name='CBL_Database_Backup.sqlite', mimetype='application/vnd.sqlite3')

    @app.post('/admin/database/restore')
    def restore_database():
        user = owner()
        if request.form.get('confirmation') != 'RESTORE':
            abort(400, description='Type RESTORE to confirm replacing the entire database.')
        uploaded = request.files.get('backup')
        if not uploaded or not uploaded.filename:
            abort(400, description='Select a database backup to restore.')
        with tempfile.TemporaryDirectory(prefix='cbl-restore-') as directory:
            path = Path(directory) / 'restore.sqlite'
            size = 0
            with path.open('wb') as target:
                while True:
                    chunk = uploaded.stream.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_DATABASE_BYTES:
                        abort(413, description='Database backup exceeds the 256 MiB restore limit.')
                    target.write(chunk)
            try:
                with closing(sqlite3.connect(path)) as source:
                    source.execute('PRAGMA trusted_schema=OFF')
                    if external(app.config['DB']):
                        with closing(sqlite3.connect(':memory:')) as template:
                            create_sqlite_schema(template)
                            expected_schema = schema(template)
                    else:
                        with closing(sqlite3.connect(app.config['DB'])) as destination:
                            expected_schema = schema(destination)
                    if source.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or schema(source) != expected_schema:
                        abort(400, description='The backup is damaged or incompatible with this version of the shop.')
                    with source:
                        source.execute('DELETE FROM login_codes')
                        source.execute('UPDATE pickup_response_tokens SET revoked=1')
                        source.execute(
                            "UPDATE notification_jobs SET status='skipped',updated_at=?,result=? WHERE status IN ('queued','processing')",
                            (now().isoformat(), json.dumps(dict(sent=0, failed=0, excluded=0, total=None, error_code='DATABASE_RESTORED')))
                        )
                        from .order_documents import cancel_pending_document_deliveries
                        for order_id, payload in source.execute('SELECT id,payload FROM orders WHERE payload IS NOT NULL').fetchall():
                            order = json.loads(payload)
                            if cancel_pending_document_deliveries(order):
                                source.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order_id))
                        source.execute("INSERT INTO settings VALUES('session_generation',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (secrets.token_urlsafe(32),))
                        source.execute('INSERT INTO audit VALUES(?,?,?,?)', (now().isoformat(), user['sub'], 'restore_database', 'Full database restored; sessions and pending notifications invalidated'))
            except sqlite3.DatabaseError:
                app.logger.warning('Database restore rejected: invalid or incompatible SQLite backup.')
                abort(400, description='The backup is damaged or incompatible with this version of the shop.')
            try:
                with closing(sqlite3.connect(path)) as source:
                    if postgres(app.config['DB']):
                        postgres_restore(app.config['DB'], source)
                    elif mysql(app.config['DB']):
                        mysql_restore(app.config['DB'], source)
                    else:
                        with closing(sqlite3.connect(app.config['DB'])) as destination:
                            source.backup(destination)
            except (sqlite3.DatabaseError, psycopg.Error, pymysql.Error, ValueError) as error:
                app.logger.error('Database restore could not be written [%s].', type(error).__name__)
                abort(500, description='Database restore failed. Check server logs and verify the database before retrying.')
        session.clear()
        flash('Database restored. Everyone must sign in again. Review cancelled pending notifications before sending new ones.', 'success')
        return redirect('/')
