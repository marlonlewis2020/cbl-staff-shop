"""Guide local configuration, initialize SQLite, and start the development server."""
import getpass
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import psycopg
import pymysql
from dotenv import dotenv_values, load_dotenv, set_key

from app.database import database_path, postgres, mysql, external
from init_config import initialize_secrets

ROOT = Path(__file__).resolve().parent
SECRET_NAMES = {
    'SECRET_KEY', 'TOKEN_ENCRYPTION_KEY', 'BOOTSTRAP_TOKEN',
    'BAMBOOHR_API_KEY', 'SMTP_PASSWORD', 'MICROSOFT_CLIENT_SECRET', 'MASTER_VERIFICATION_CODE',
}
REPORT_NAMES = (
    'APP_MODE', 'DATABASE_PATH', 'PORT', 'SESSION_COOKIE_SECURE',
    'LIVE_ORDERS_ENABLED', 'BAMBOOHR_COMPANY_DOMAIN', 'BAMBOOHR_API_KEY', 'MASTER_EMAIL', 'MASTER_VERIFICATION_CODE',
    'SMTP_HOST', 'SMTP_PORT', 'SMTP_SECURITY', 'SMTP_USERNAME', 'SMTP_PASSWORD',
    'SMTP_FROM', 'SHOP_PUBLIC_URL', 'MICROSOFT_TENANT_ID', 'MICROSOFT_CLIENT_ID',
    'MICROSOFT_CLIENT_SECRET', 'MICROSOFT_REDIRECT_URI', 'MICROSOFT_SCOPES',
    'MICROSOFT_ALLOWED_ACCOUNT', 'SHAREPOINT_DRIVE_ID', 'EXCEL_FILE_ID',
    'EXCEL_TABLE_NAME', 'SECRET_KEY', 'TOKEN_ENCRYPTION_KEY', 'BOOTSTRAP_TOKEN',
)
TABLE_COLUMNS = {
    'orders': {'id', 'employee', 'campaign', 'total', 'payload', 'sync_status'},
    'order_requests': {'id', 'employee', 'campaign', 'payload'},
    'sales': {'id', 'payload'},
    'products': {'sku', 'payload', 'deleted'},
    'settings': {'key', 'value'},
    'audit': {'at', 'actor', 'action', 'detail'},
    'access_blocks': {'subject', 'blocked', 'version'},
    'login_codes': {'id', 'email', 'employee_id', 'digest', 'expires', 'attempts', 'consumed', 'owner'},
    'login_requests': {'email_hash', 'ip_hash', 'at'},
    'notification_jobs': {'id', 'sale_id', 'kind', 'actor', 'created_at', 'updated_at', 'status', 'payload', 'result'},
    'notification_deliveries': {'job_id', 'recipient_key', 'email', 'status', 'error_code', 'updated_at'},
    'pickup_response_tokens': {'id', 'order_id', 'subject', 'email', 'bamboo_id', 'expires', 'used_at', 'answer', 'revoked'},
}


def sqlite_path(value):
    value = value.strip()
    if '://' in value:
        if not value.startswith('sqlite:///'):
            raise ValueError('Enter a SQLite file path here; configure PostgreSQL, MySQL or MariaDB privately in DATABASE_PATH.')
        path = value[len('sqlite:///'):]
        if '?' in path or '#' in path:
            raise ValueError('SQLite URLs cannot contain query parameters or fragments.')
        value = unquote(path)
    if not value or value == ':memory:' or '\x00' in value:
        raise ValueError('Enter a persistent SQLite file path.')
    return value


def check_schema(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        for table, expected in TABLE_COLUMNS.items():
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            if columns and not expected.issubset(columns):
                raise ValueError(f'Table {table} has an incompatible schema. Back up the database and seek migration guidance.')


def ask_missing(path, name, guidance, secret=False, required=True):
    if os.getenv(name):
        return
    print(f'\n{name}: {guidance}')
    while True:
        value = (getpass.getpass('Value: ') if secret else input('Value: ')).strip()
        if value or not required:
            break
        print('A value is required.')
    if value:
        set_key(str(path), name, value)
        os.environ[name] = value


def yes_no(question):
    while True:
        answer = input(question + ' [y/N]: ').strip().lower()
        if answer in ('', 'n', 'no'):
            return False
        if answer in ('y', 'yes'):
            return True
        print('Enter y or n.')


def configure(root):
    env_file = root / '.env'
    if not env_file.exists():
        shutil.copyfile(root / '.env.example', env_file)
        print('Created .env from .env.example.')
    load_dotenv(env_file)
    current = os.getenv('DATABASE_PATH') or 'instance/orders.sqlite'
    if external(current):
        database_path(current, root)
        selected = current
        print('\nA database URL is configured in DATABASE_PATH. Edit .env to change it.')
    else:
        print('\nPress Enter to keep the current SQLite database, or enter another SQLite file path.')
        print('For PostgreSQL, MySQL or MariaDB, set DATABASE_PATH privately in .env. No data is copied automatically.')
        display = current if '://' not in current or current.startswith('sqlite:///') else '(unsupported URL)'
        while True:
            choice = input(f'SQLite path or URL [{display}]: ').strip()
            try:
                selected = sqlite_path(choice or current)
                break
            except ValueError as error:
                print(error)
        if choice or not os.getenv('DATABASE_PATH'):
            set_key(str(env_file), 'DATABASE_PATH', selected)
    os.environ['DATABASE_PATH'] = selected

    mode = os.getenv('APP_MODE')
    if not mode:
        while True:
            mode = input('Application mode: demo (preview) or live [demo]: ').strip().lower() or 'demo'
            if mode in ('demo', 'live'):
                break
            print('Enter demo or live.')
        set_key(str(env_file), 'APP_MODE', mode)
        os.environ['APP_MODE'] = mode
    if mode not in ('demo', 'live'):
        raise ValueError('APP_MODE must be demo or live in .env.')
    print(f'Application mode: {mode}. Change APP_MODE in .env to switch modes.')
    if mode == 'live':
        for name, guidance, secret in [
            ('BAMBOOHR_COMPANY_DOMAIN', 'BambooHR company subdomain, e.g. example (not a URL).', False),
            ('BAMBOOHR_API_KEY', 'BambooHR API key for an account with employee directory access.', True),
            ('MASTER_EMAIL', 'Active BambooHR work email for the permanent master owner.', False),
            ('MASTER_VERIFICATION_CODE', 'Long, unique master owner sign-in secret.', True),
            ('SMTP_HOST', 'Outgoing mail server, e.g. smtp.example.com.', False),
            ('SMTP_FROM', 'Approved sender address, e.g. shop@example.com.', False),
        ]:
            ask_missing(env_file, name, guidance, secret)
        if not os.getenv('SMTP_USERNAME') and yes_no('Does the SMTP server require a username and password?'):
            ask_missing(env_file, 'SMTP_USERNAME', 'SMTP account username, e.g. shop@example.com.')
        if os.getenv('SMTP_USERNAME'):
            ask_missing(env_file, 'SMTP_PASSWORD', 'Password for the SMTP account.', secret=True)
        ask_missing(env_file, 'SMTP_PORT', 'SMTP port, e.g. 587 for STARTTLS or 465 for SSL.')
        ask_missing(env_file, 'SMTP_SECURITY', 'Use starttls or ssl.')
        if os.getenv('SMTP_SECURITY') not in ('starttls', 'ssl'):
            raise ValueError('SMTP_SECURITY must be starttls or ssl.')
        if not os.getenv('SHOP_PUBLIC_URL') and yes_no('Configure a public HTTPS shop URL for pickup emails?'):
            ask_missing(env_file, 'SHOP_PUBLIC_URL', 'Public HTTPS address, e.g. https://shop.example.com.')
        public_url = os.getenv('SHOP_PUBLIC_URL')
        if public_url:
            parsed = urlsplit(public_url)
            if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError('SHOP_PUBLIC_URL must be an HTTPS URL without credentials, query or fragment.')
        graph_names = (
            ('MICROSOFT_TENANT_ID', 'Microsoft Entra tenant ID.'),
            ('MICROSOFT_CLIENT_ID', 'Microsoft Entra application client ID.'),
            ('MICROSOFT_CLIENT_SECRET', 'Microsoft Entra client secret.'),
            ('MICROSOFT_REDIRECT_URI', 'Registered callback, e.g. http://localhost:5000/auth/microsoft/callback.'),
            ('MICROSOFT_SCOPES', 'Delegated scopes, e.g. Files.ReadWrite.'),
            ('MICROSOFT_ALLOWED_ACCOUNT', 'Authorized workbook account, e.g. user@example.com.'),
            ('SHAREPOINT_DRIVE_ID', 'SharePoint drive ID containing the workbook.'),
            ('EXCEL_FILE_ID', 'Workbook item ID in that drive.'),
            ('EXCEL_TABLE_NAME', 'Workbook table name, e.g. EmployeePurchases.'),
        )
        if any(not os.getenv(name) for name, _ in graph_names) and yes_no('Configure the optional Microsoft Excel integration?'):
            for name, guidance in graph_names:
                ask_missing(env_file, name, guidance, secret=name in SECRET_NAMES)

    try:
        port = int(os.getenv('PORT') or '5000')
        if not 1 <= port <= 65535:
            raise ValueError
        if mode == 'live':
            smtp_port = int(os.getenv('SMTP_PORT', '587'))
            if not 1 <= smtp_port <= 65535:
                raise ValueError
    except ValueError:
        raise ValueError('PORT and SMTP_PORT must be valid port numbers (1-65535).') from None
    initialize_secrets(env_file, skip={name for name in SECRET_NAMES if os.getenv(name)})
    values = dotenv_values(env_file)
    for name in ('SECRET_KEY', 'TOKEN_ENCRYPTION_KEY', 'BOOTSTRAP_TOKEN'):
        value = values.get(name)
        if not os.getenv(name) and value:
            os.environ[name] = value
    if mode == 'live' and len(os.getenv('SECRET_KEY', '')) < 32:
        raise ValueError('SECRET_KEY must be at least 32 characters.')
    if not external(selected):
        check_schema(root / selected)
    from app import create_app
    create_app({'TESTING': True})
    print(('PostgreSQL' if postgres(selected) else 'MySQL/MariaDB' if mysql(selected) else 'SQLite') + ' schema initialized. Other external credentials have not been verified.')
    return port


def write_report(root):
    values = dotenv_values(root / '.env')
    report = {}
    for name in REPORT_NAMES:
        value = os.environ.get(name, values.get(name))
        if value:
            report[name] = '[configured; hidden]' if name in SECRET_NAMES or (name == 'DATABASE_PATH' and '://' in value and not value.startswith('sqlite:///')) else value
    report_dir = root / 'logs'
    report_dir.mkdir(exist_ok=True)
    temporary = report_dir / 'config-report.json.tmp'
    temporary.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    temporary.replace(report_dir / 'config-report.json')


def start_server(root, port):
    command = [sys.executable, '-m', 'flask', '--app', 'wsgi', 'run', '--port', str(port)]
    print(f'Starting Flask at http://127.0.0.1:{port}. Press Ctrl+C to stop.', flush=True)
    process = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding='utf-8', errors='replace', bufsize=1)
    reported = False
    try:
        for line in process.stdout:
            print(line, end='', flush=True)
            if not reported and ('Running on http://' in line or 'Running on https://' in line):
                write_report(root)
                reported = True
                print('Saved the redacted configuration report in logs.', flush=True)
        status = process.wait()
        return status if reported or status else 1
    except KeyboardInterrupt:
        if process.poll() is None:
            process.terminate()
        process.wait()
        return 0
    except OSError:
        process.terminate()
        process.wait()
        raise


def main():
    try:
        port = configure(ROOT)
        return start_server(ROOT, port)
    except psycopg.Error:
        print('Startup configuration failed: PostgreSQL connection or schema initialization failed. Check the database configuration.', file=sys.stderr)
        return 1
    except pymysql.Error:
        print('Startup configuration failed: MySQL/MariaDB connection or schema initialization failed. Check the database configuration.', file=sys.stderr)
        return 1
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f'Startup configuration failed: {error}', file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print('\nStartup cancelled.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
