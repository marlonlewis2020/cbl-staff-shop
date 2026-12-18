"""Connections and initialization for the shop's supported databases."""
import re
import sqlite3
import hashlib
import os
import queue
import ssl
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg
import pymysql

ROOT = Path(__file__).resolve().parent.parent
LOCK_ID = 0x43424C53484F50
MYSQL_POOL_SIZE = 8
MYSQL_POOL_WAIT_SECONDS = 30

TABLE_COLUMNS = {
    'orders': ('id', 'employee', 'campaign', 'total', 'payload', 'sync_status', 'rowid'),
    'order_requests': ('id', 'employee', 'campaign', 'payload'),
    'sales': ('id', 'payload'),
    'products': ('sku', 'payload', 'deleted'),
    'settings': ('key', 'value'),
    'audit': ('at', 'actor', 'action', 'detail'),
    'access_blocks': ('subject', 'blocked', 'version'),
    'login_codes': ('id', 'email', 'employee_id', 'digest', 'expires', 'attempts', 'consumed', 'owner'),
    'login_requests': ('email_hash', 'ip_hash', 'at'),
    'notification_jobs': ('id', 'sale_id', 'kind', 'actor', 'created_at', 'updated_at', 'status', 'payload', 'result', 'rowid'),
    'notification_deliveries': ('job_id', 'recipient_key', 'email', 'status', 'error_code', 'updated_at'),
    'pickup_response_tokens': ('id', 'order_id', 'subject', 'email', 'bamboo_id', 'expires', 'used_at', 'answer', 'revoked'),
}
PRIMARY_KEYS = {
    'access_blocks': ('subject',), 'login_codes': ('id',),
    'notification_deliveries': ('job_id', 'recipient_key'), 'notification_jobs': ('id',),
    'orders': ('id',), 'pickup_response_tokens': ('id',), 'products': ('sku',),
    'sales': ('id',), 'settings': ('key',), 'order_requests': ('id',),
}
UNIQUE_KEYS = {'orders': {('rowid',), ('employee', 'campaign', 'id')}, 'notification_jobs': {('rowid',)}}
DEFAULTS = {
    ('orders', 'sync_status'): "'pending'::text",
    ('login_codes', 'attempts'): '0', ('login_codes', 'consumed'): '0',
    ('pickup_response_tokens', 'revoked'): '0', ('products', 'deleted'): '0',
}


def postgres(value):
    return str(value).startswith(('postgresql://', 'postgres://'))


def mysql(value):
    return str(value).startswith('mysql://')


def external(value):
    return postgres(value) or mysql(value)


def database_path(value, root=ROOT):
    value = str(value).strip()
    if external(value):
        try:
            parsed = urlsplit(value)
            valid = bool(parsed.hostname and parsed.path.strip('/') and not parsed.fragment and parsed.port != 0)
            if mysql(value):
                valid = valid and bool(parsed.username) and '/' not in parsed.path.strip('/') and not parsed.query
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Enter a valid database URL.')
        return value
    if '://' in value:
        if not value.startswith('sqlite:///'):
            raise ValueError('Only SQLite paths, PostgreSQL URLs and MySQL URLs are supported.')
        value = value[len('sqlite:///'):]
        if '?' in value or '#' in value:
            raise ValueError('SQLite URLs cannot contain query parameters or fragments.')
        value = unquote(value)
    if not value or value == ':memory:' or '\x00' in value:
        raise ValueError('Enter a persistent SQLite path or database URL.')
    return str(root / value)


def mysql_connection(value):
    parsed = urlsplit(database_path(value))
    options = dict(host=parsed.hostname, port=parsed.port or 3306, user=unquote(parsed.username),
                   password=unquote(parsed.password or ''), database=unquote(parsed.path[1:]),
                   charset='utf8mb4', autocommit=False, connect_timeout=10, read_timeout=60, write_timeout=60)
    if parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        options['ssl'] = ssl.create_default_context(cafile=os.getenv('MYSQL_SSL_CA') or None)
    return pymysql.connect(**options)


class MySQLPool:
    def __init__(self, value):
        self.value = value
        self.idle = queue.LifoQueue(maxsize=MYSQL_POOL_SIZE)
        self.slots = threading.BoundedSemaphore(MYSQL_POOL_SIZE)

    def acquire(self):
        if not self.slots.acquire(timeout=MYSQL_POOL_WAIT_SECONDS):
            raise RuntimeError('MySQL/MariaDB connection pool is exhausted.')
        try:
            while True:
                try:
                    raw = self.idle.get_nowait()
                except queue.Empty:
                    return mysql_connection(self.value)
                try:
                    raw.ping(reconnect=False)
                except (pymysql.Error, OSError):
                    if raw.open:
                        raw.close()
                else:
                    return raw
        except BaseException:
            self.slots.release()
            raise

    def release(self, raw):
        try:
            self.idle.put_nowait(raw)
        except queue.Full:
            if raw.open:
                raw.close()
            raise RuntimeError('MySQL/MariaDB connection pool is full.') from None
        finally:
            self.slots.release()

    def discard(self, raw):
        try:
            if raw.open:
                raw.close()
        finally:
            self.slots.release()


_mysql_pools = {}
_mysql_pools_lock = threading.Lock()


def _reset_mysql_pools_after_fork():
    global _mysql_pools, _mysql_pools_lock
    _mysql_pools = {}
    _mysql_pools_lock = threading.Lock()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_mysql_pools_after_fork)


def mysql_pool(value):
    with _mysql_pools_lock:
        if value not in _mysql_pools:
            _mysql_pools[value] = MySQLPool(value)
        return _mysql_pools[value]


def mysql_sql(query):
    # Keep literals intact while quoting MySQL's reserved KEY identifier.
    parts = re.split(r"('(?:''|[^'])*'|\"[^\"]*\"|`[^`]*`)", query)
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(r'(?<!PRIMARY )(?<!UNIQUE )(?<!FOREIGN )\bkey\b', '`key`', parts[index], flags=re.I)
        parts[index] = parts[index].replace('?', '%s')
    for index in range(1, len(parts), 2):
        if parts[index].startswith('"'):
            parts[index] = '`' + parts[index][1:-1] + '`'
    query = ''.join(parts)
    query = re.sub(r'\bON CONFLICT\s*\([^)]+\)\s+DO UPDATE SET\b',
                   'ON DUPLICATE KEY UPDATE', query, flags=re.I)
    return re.sub(r'\bexcluded\.([a-z_]+)', r'VALUES(\1)', query, flags=re.I)


class Connection:
    def __init__(self, value):
        self.postgres = postgres(value)
        self.mysql = mysql(value)
        self.lock_name = 'cbl-shop-' + hashlib.sha256(unquote(urlsplit(value).path).casefold().encode()).hexdigest()[:32] if self.mysql else None
        self.pool = mysql_pool(value) if self.mysql else None
        self.raw = (psycopg.connect(value, prepare_threshold=None) if self.postgres
                    else self.pool.acquire() if self.mysql else sqlite3.connect(value))
        self.closed = False
        self.locked = False
        if self.postgres:
            try:
                self.raw.execute('SET LOCAL search_path TO cbl_shop')
            except psycopg.Error:
                self.raw.close()
                raise
        elif self.mysql:
            try:
                with self.raw.cursor() as cursor:
                    cursor.execute("SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION,NO_AUTO_VALUE_ON_ZERO'")
                    cursor.execute('SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED')
                    cursor.execute('SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin')
            except BaseException:
                self.closed = True
                self.pool.discard(self.raw)
                raise

    def begin_write(self):
        if self.mysql and self.closed:
            raise pymysql.InterfaceError('MySQL/MariaDB connection is closed.')
        if self.postgres:
            # Match SQLite's serialized writes, including read-before-write transactions.
            if not self.locked:
                self.raw.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_ID,))
                self.locked = True
        elif self.mysql:
            if not self.locked:
                try:
                    with self.raw.cursor() as cursor:
                        cursor.execute('SELECT GET_LOCK(%s, 30)', (self.lock_name,))
                        if cursor.fetchone()[0] != 1:
                            raise RuntimeError('Could not acquire the MySQL/MariaDB write lock.')
                    self.locked = True
                except BaseException:
                    self.closed = True
                    self.pool.discard(self.raw)
                    raise
        else:
            self.raw.execute('BEGIN IMMEDIATE')

    def execute(self, query, parameters=()):
        if self.mysql and self.closed:
            raise pymysql.InterfaceError('MySQL/MariaDB connection is closed.')
        if self.mysql:
            if query.strip().upper() == 'BEGIN IMMEDIATE':
                self.begin_write()
                return None
            if re.match(r'\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|TRUNCATE)\b', query, re.I):
                self.begin_write()
            cursor = self.raw.cursor()
            cursor.execute(mysql_sql(query), parameters or None)
            return cursor
        if self.postgres:
            if query.strip().upper() == 'BEGIN IMMEDIATE':
                self.begin_write()
                return None
            if re.match(r'\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|TRUNCATE)\b', query, re.I):
                self.begin_write()
            return self.raw.execute(query.replace('?', '%s'), parameters)
        return self.raw.execute(query, parameters)

    def executemany(self, query, parameters):
        if self.mysql and self.closed:
            raise pymysql.InterfaceError('MySQL/MariaDB connection is closed.')
        if self.mysql:
            self.begin_write()
            cursor = self.raw.cursor()
            cursor.executemany(mysql_sql(query), parameters)
            return cursor
        if self.postgres:
            self.begin_write()
            cursor = self.raw.cursor()
            for values in parameters:
                cursor.execute(query.replace('?', '%s'), values)
            return cursor
        return self.raw.executemany(query, parameters)

    def close(self):
        if self.mysql:
            self._finish_mysql(commit=False)
        else:
            self.raw.close()

    def _finish_mysql(self, commit):
        if self.closed:
            return
        self.closed = True
        try:
            if commit:
                self.raw.commit()
            else:
                self.raw.rollback()
            if self.locked:
                with self.raw.cursor() as cursor:
                    cursor.execute('SELECT RELEASE_LOCK(%s)', (self.lock_name,))
                    if cursor.fetchone()[0] != 1:
                        raise RuntimeError('Could not release the MySQL/MariaDB write lock.')
                self.raw.rollback()
        except BaseException:
            self.pool.discard(self.raw)
            raise
        self.pool.release(self.raw)

    def __enter__(self):
        if self.mysql and self.closed:
            raise pymysql.InterfaceError('MySQL/MariaDB connection is closed.')
        return self

    def __exit__(self, kind, value, traceback):
        if self.mysql:
            self._finish_mysql(commit=kind is None)
            return
        try:
            if kind is None:
                self.raw.commit()
            else:
                self.raw.rollback()
        finally:
            self.raw.close()


def connect(value):
    return Connection(value)


def mysql_server_kind(version):
    if 'mariadb' in version.lower():
        match = re.search(r'(\d+)\.(\d+)\.(\d+)-MariaDB', version, re.I)
        if match and tuple(map(int, match.groups())) >= (11, 8, 0):
            return 'MariaDB'
    else:
        match = re.match(r'(\d+)\.(\d+)\.(\d+)', version)
        if match and tuple(map(int, match.groups())) >= (8, 0, 23):
            return 'MySQL'
    raise ValueError('MySQL 8.0.23 or later or MariaDB 11.8 or later is required.')


def validate_mysql_schema(db, server_kind):
    rows = db.execute(
        "SELECT table_name,column_name,data_type,is_nullable,column_default,extra,character_maximum_length,collation_name "
        "FROM information_schema.columns WHERE table_schema=DATABASE() ORDER BY table_name,ordinal_position"
    ).fetchall()
    columns = {}
    for table, column, kind, nullable, default, extra, length, collation in rows:
        columns.setdefault(table, {})[column] = (kind, nullable, default, extra, length, collation)
    rows = db.execute(
        "SELECT table_name,index_name,non_unique,column_name,seq_in_index "
        "FROM information_schema.statistics WHERE table_schema=DATABASE() ORDER BY table_name,index_name,seq_in_index"
    ).fetchall()
    indexes = {}
    for table, name, non_unique, column, _ in rows:
        if not non_unique:
            indexes.setdefault(table, {}).setdefault(name, []).append(column)
    engines = dict(db.execute(
        "SELECT table_name,engine FROM information_schema.tables WHERE table_schema=DATABASE()"
    ).fetchall())
    integers = {'blocked', 'version', 'attempts', 'consumed', 'revoked', 'deleted', 'total', 'rowid'}
    indexed = {'id', 'sku', 'key', 'subject', 'job_id', 'recipient_key', 'employee', 'campaign'}
    defaults = {('orders', 'sync_status'): 'pending', ('login_codes', 'attempts'): '0',
                ('login_codes', 'consumed'): '0', ('pickup_response_tokens', 'revoked'): '0',
                ('products', 'deleted'): '0'}
    for table, expected in TABLE_COLUMNS.items():
        if tuple(columns.get(table, {})) != expected or engines.get(table) != 'InnoDB':
            raise ValueError(f'{server_kind} table {table} has an incompatible schema.')
        expected_keys = set(UNIQUE_KEYS.get(table, set()))
        if table in PRIMARY_KEYS:
            expected_keys.add(PRIMARY_KEYS[table])
        actual_keys = {tuple(names) for names in indexes.get(table, {}).values()}
        primary = tuple(indexes.get(table, {}).get('PRIMARY', ()))
        if actual_keys != expected_keys or primary != PRIMARY_KEYS.get(table, ()):
            raise ValueError(f'{server_kind} table {table} has incompatible keys.')
        for column, (kind, nullable, default, extra, length, collation) in columns[table].items():
            if server_kind == 'MariaDB':
                if default == 'NULL':
                    default = None
                elif (table, column) == ('orders', 'sync_status') and default == "'pending'":
                    default = 'pending'
            varchar = column in indexed and (column in PRIMARY_KEYS.get(table, ()) or
                      (table, column) in {('orders', 'employee'), ('orders', 'campaign'),
                                          ('notification_deliveries', 'job_id'), ('notification_deliveries', 'recipient_key')})
            varchar = varchar or (table, column) == ('orders', 'sync_status')
            expected_kind = ('bigint' if column in integers else 'double' if column == 'expires'
                             or (table == 'login_requests' and column == 'at') else 'varchar' if varchar else 'longtext')
            required = column in PRIMARY_KEYS.get(table, ()) or column == 'rowid' or (table == 'access_blocks' and column in ('blocked', 'version'))
            if (kind != expected_kind or (nullable == 'NO') != required
                    or default != defaults.get((table, column))
                    or ('auto_increment' in extra.lower()) != (column == 'rowid')
                    or ('invisible' in extra.lower()) != (column == 'rowid')
                    or (varchar and length != 255)
                    or (collation is not None and collation != 'utf8mb4_0900_bin')):
                raise ValueError(f'{server_kind} table {table} has an incompatible schema.')


def initialize_mysql(value):
    with connect(value) as db:
        db.begin_write()
        server_kind = mysql_server_kind(db.execute('SELECT VERSION()').fetchone()[0])
        rows = db.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()"
        ).fetchall()
        existing = {row[0] for row in rows} & set(TABLE_COLUMNS)
        if not existing:
            script = (ROOT / 'mysql_schema.sql').read_text(encoding='utf-8')
            script = '\n'.join(line for line in script.splitlines() if not line.startswith('--'))
            for statement in script.split(';'):
                if statement.strip():
                    db.execute(statement)
        db.execute('CREATE TABLE IF NOT EXISTS order_requests (id VARCHAR(255) PRIMARY KEY, employee LONGTEXT, campaign LONGTEXT, payload LONGTEXT) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin')
        validate_mysql_schema(db, server_kind)


def initialize_postgres(value):
    with psycopg.connect(value, prepare_threshold=None) as db:
        db.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_ID,))
        exists = db.execute("SELECT 1 FROM pg_namespace WHERE nspname='cbl_shop'").fetchone()
        if not exists:
            script = (ROOT / 'postgresql_schema.sql').read_text(encoding='utf-8')
            _, start, body = script.partition('BEGIN;')
            body, end, after = body.rpartition('COMMIT;')
            if not start or not end or after.strip():
                raise ValueError('The PostgreSQL schema script is invalid.')
            db.execute(body, prepare=False)
        db.execute('CREATE TABLE IF NOT EXISTS cbl_shop.order_requests (id TEXT PRIMARY KEY, employee TEXT, campaign TEXT, payload TEXT)')
        rows = db.execute(
            "SELECT table_name,column_name,data_type,is_identity,is_nullable,column_default FROM information_schema.columns "
            "WHERE table_schema='cbl_shop' ORDER BY table_name,ordinal_position"
        ).fetchall()
        columns = {}
        for table, column, kind, identity, nullable, default in rows:
            columns.setdefault(table, {})[column] = (kind, identity, nullable, default)
        keys = db.execute(
            "SELECT t.relname, c.contype, array_agg(a.attname ORDER BY k.ordinality) "
            "FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid "
            "JOIN pg_namespace n ON n.oid=t.relnamespace "
            "JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum,ordinality) ON true "
            "JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=k.attnum "
            "WHERE n.nspname='cbl_shop' AND c.contype IN ('p','u') GROUP BY t.relname,c.oid"
        ).fetchall()
        constraints = {}
        for table, kind, names in keys:
            constraints.setdefault(table, set()).add((kind, tuple(names)))
        integers = {'blocked', 'version', 'attempts', 'consumed', 'revoked', 'deleted', 'total', 'rowid'}
        for table, expected in TABLE_COLUMNS.items():
            if tuple(columns.get(table, {})) != expected:
                raise ValueError(f'PostgreSQL table {table} has an incompatible schema.')
            expected_keys = {('u', key) for key in UNIQUE_KEYS.get(table, set())}
            if table in PRIMARY_KEYS:
                expected_keys.add(('p', PRIMARY_KEYS[table]))
            if constraints.get(table, set()) != expected_keys:
                raise ValueError(f'PostgreSQL table {table} has incompatible keys.')
            for column, (kind, identity, nullable, default) in columns[table].items():
                expected_kind = ('bigint' if column in integers else 'double precision'
                                 if column == 'expires' or (table == 'login_requests' and column == 'at') else 'text')
                required = column in PRIMARY_KEYS.get(table, ()) or column == 'rowid' or (table == 'access_blocks' and column in ('blocked', 'version'))
                if (kind != expected_kind or (identity == 'YES') != (column == 'rowid')
                        or (nullable == 'NO') != required or default != DEFAULTS.get((table, column))):
                    raise ValueError(f'PostgreSQL table {table} has an incompatible schema.')
