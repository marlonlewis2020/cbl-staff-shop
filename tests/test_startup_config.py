import json
import shutil
import socket
import sqlite3
import threading
import time
from urllib.request import urlopen

import pytest
from dotenv import dotenv_values

import startup_config
from app.database import database_path
from init_config import initialize_secrets


@pytest.fixture
def clean_environment(monkeypatch):
    for name in startup_config.REPORT_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_sqlite_paths_and_remote_urls():
    assert startup_config.sqlite_path('sqlite:///instance/orders.sqlite') == 'instance/orders.sqlite'
    assert startup_config.sqlite_path('sqlite:///C:/shop/orders.sqlite') == 'C:/shop/orders.sqlite'
    assert startup_config.sqlite_path('sqlite:////srv/shop/orders.sqlite') == '/srv/shop/orders.sqlite'
    for value in ('postgresql://user:password@host/db', 'mysql://host/db',
                  'mssql://host/db', 'sqlite:///:memory:', 'sqlite:///db?mode=ro'):
        with pytest.raises(ValueError):
            startup_config.sqlite_path(value)


def test_database_path_accepts_sqlite_and_postgresql(tmp_path):
    assert database_path('sqlite:///instance/shop.sqlite', tmp_path) == str(tmp_path / 'instance' / 'shop.sqlite')
    url = 'postgresql://test:secret@localhost/shop'
    assert database_path(url, tmp_path) == url
    for value in ('mysql://localhost/shop', 'postgresql://missing-database', ':memory:'):
        with pytest.raises(ValueError):
            database_path(value, tmp_path)


def test_secret_initialization_preserves_existing_and_removed_bootstrap(tmp_path):
    env = tmp_path / '.env'
    env.write_text('SECRET_KEY=existing\nTOKEN_ENCRYPTION_KEY=\n', encoding='utf-8')
    initialize_secrets(env)
    values = dotenv_values(env)
    assert values['SECRET_KEY'] == 'existing'
    assert values['TOKEN_ENCRYPTION_KEY']
    assert 'BOOTSTRAP_TOKEN' not in values


def test_configuration_preserves_database_and_creates_missing_tables(tmp_path, monkeypatch, clean_environment, capsys):
    import app
    data = tmp_path / 'data'
    data.mkdir()
    shutil.copyfile(app.ROOT / 'data' / 'catalog.json', data / 'catalog.json')
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    db_path = tmp_path / 'existing.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
        db.execute("INSERT INTO settings VALUES ('admins', 'existing')")
    (tmp_path / '.env').write_text(
        f"APP_MODE=demo\nDATABASE_PATH='{db_path.as_posix()}'\n"
        'SECRET_KEY=\nTOKEN_ENCRYPTION_KEY=\nBOOTSTRAP_TOKEN=\n', encoding='utf-8'
    )
    answers = iter(['postgresql://user:password@host/db', ''])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))

    assert startup_config.configure(tmp_path) == 5000

    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT value FROM settings WHERE key='admins'").fetchone()[0] == 'existing'
        assert db.execute("SELECT name FROM sqlite_master WHERE name='orders'").fetchone()
        assert db.execute("SELECT name FROM sqlite_master WHERE name='pickup_response_tokens'").fetchone()
    assert dotenv_values(tmp_path / '.env')['SECRET_KEY']
    assert 'password@host' not in capsys.readouterr().out


def test_missing_env_and_database_are_created(tmp_path, monkeypatch, clean_environment):
    import app
    data = tmp_path / 'data'
    data.mkdir()
    shutil.copyfile(app.ROOT / 'data' / 'catalog.json', data / 'catalog.json')
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    (tmp_path / '.env.example').write_text(
        'APP_MODE=demo\nDATABASE_PATH=instance/orders.sqlite\n'
        'SECRET_KEY=\nTOKEN_ENCRYPTION_KEY=\nBOOTSTRAP_TOKEN=\n', encoding='utf-8'
    )
    monkeypatch.setattr('builtins.input', lambda _: '')

    assert startup_config.configure(tmp_path) == 5000
    assert (tmp_path / '.env').exists()
    with sqlite3.connect(tmp_path / 'instance' / 'orders.sqlite') as db:
        assert db.execute('SELECT COUNT(*) FROM products').fetchone()[0] > 0


def test_live_setup_prompts_for_missing_password_only(tmp_path, monkeypatch, clean_environment):
    import app
    data = tmp_path / 'data'
    data.mkdir()
    shutil.copyfile(app.ROOT / 'data' / 'catalog.json', data / 'catalog.json')
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    db_path = tmp_path / 'live.sqlite'
    (tmp_path / '.env').write_text(
        f"APP_MODE=live\nDATABASE_PATH='{db_path.as_posix()}'\n"
        'SECRET_KEY=\nTOKEN_ENCRYPTION_KEY=\nBOOTSTRAP_TOKEN=\n'
        'BAMBOOHR_COMPANY_DOMAIN=example\nBAMBOOHR_API_KEY=existing-key\n'
        'MASTER_EMAIL=master@example.com\nMASTER_VERIFICATION_CODE=master-test-secret\n'
        'BAMBOOHR_PERMANENT_FIELD=employmentHistoryStatus\nBAMBOOHR_PERMANENT_VALUES=Permanent\n'
        'SMTP_HOST=smtp.example.com\nSMTP_FROM=shop@example.com\n'
        'SMTP_USERNAME=shop@example.com\nSMTP_PASSWORD=\n'
        'SMTP_PORT=587\nSMTP_SECURITY=starttls\n',
        encoding='utf-8',
    )
    answers = iter(['', 'n', 'n'])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setattr(startup_config.getpass, 'getpass', lambda _: 'secret-password')
    assert startup_config.configure(tmp_path) == 5000
    values = dotenv_values(tmp_path / '.env')
    assert values['BAMBOOHR_API_KEY'] == 'existing-key'
    assert values['SMTP_PASSWORD'] == 'secret-password'


def test_incompatible_existing_schema_fails_without_modifying_table(tmp_path):
    db_path = tmp_path / 'old.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE orders (id TEXT)')
        db.execute("INSERT INTO orders VALUES ('keep')")
    with pytest.raises(ValueError, match='incompatible schema'):
        startup_config.check_schema(db_path)
    with sqlite3.connect(db_path) as db:
        assert db.execute('SELECT * FROM orders').fetchall() == [('keep',)]


def test_report_is_redacted_and_written_only_after_server_starts(tmp_path, monkeypatch, clean_environment):
    (tmp_path / '.env').write_text(
        'APP_MODE=live\nDATABASE_PATH=instance/orders.sqlite\n'
        'BAMBOOHR_API_KEY=private-key\nSMTP_PASSWORD=private-password\nMASTER_VERIFICATION_CODE=private-master-secret\n',
        encoding='utf-8',
    )

    class Process:
        stdout = iter([' * Running on http://127.0.0.1:5000\n'])

        def wait(self):
            return 0

    monkeypatch.setattr(startup_config.subprocess, 'Popen', lambda *args, **kwargs: Process())
    assert startup_config.start_server(tmp_path, 5000) == 0
    text = (tmp_path / 'logs' / 'config-report.json').read_text(encoding='utf-8')
    assert 'private-key' not in text and 'private-password' not in text and 'private-master-secret' not in text
    report = json.loads(text)
    assert report['BAMBOOHR_API_KEY'] == '[configured; hidden]'
    assert report['MASTER_VERIFICATION_CODE'] == '[configured; hidden]'
    assert report['DATABASE_PATH'] == 'instance/orders.sqlite'

    class FailedProcess:
        stdout = iter(['Address already in use\n'])

        def wait(self):
            return 1

    monkeypatch.setattr(startup_config.subprocess, 'Popen', lambda *args, **kwargs: FailedProcess())
    assert startup_config.start_server(tmp_path, 5000) == 1
    assert (tmp_path / 'logs' / 'config-report.json').read_text(encoding='utf-8') == text


@pytest.mark.parametrize('scheme', ['postgresql', 'mysql'])
def test_remote_database_path_is_redacted(tmp_path, monkeypatch, clean_environment, scheme):
    (tmp_path / '.env').write_text(f'DATABASE_PATH={scheme}://test:private-password@localhost/shop\n', encoding='utf-8')
    startup_config.write_report(tmp_path)
    text = (tmp_path / 'logs' / 'config-report.json').read_text(encoding='utf-8')
    assert 'private-password' not in text
    assert json.loads(text)['DATABASE_PATH'] == '[configured; hidden]'


def test_real_server_writes_report_when_listening(tmp_path, monkeypatch, clean_environment):
    (tmp_path / '.env').write_text('APP_MODE=demo\n', encoding='utf-8')
    (tmp_path / 'wsgi.py').write_text(
        "from flask import Flask\napp = Flask(__name__)\n"
        "@app.get('/')\ndef index(): return 'ready'\n",
        encoding='utf-8',
    )
    monkeypatch.setenv('FLASK_DEBUG', '0')
    real_popen = startup_config.subprocess.Popen
    processes = []

    def launch(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(startup_config.subprocess, 'Popen', launch)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    thread = threading.Thread(target=startup_config.start_server, args=(tmp_path, port))
    thread.start()
    try:
        deadline = time.monotonic() + 15
        report = tmp_path / 'logs' / 'config-report.json'
        while not report.exists() and time.monotonic() < deadline and thread.is_alive():
            time.sleep(0.05)
        assert report.exists()
        with urlopen(f'http://127.0.0.1:{port}/', timeout=5) as response:
            assert response.read() == b'ready'
        assert json.loads(report.read_text(encoding='utf-8'))['APP_MODE'] == 'demo'
    finally:
        if processes and processes[0].poll() is None:
            processes[0].terminate()
        thread.join(timeout=10)
    assert not thread.is_alive()
