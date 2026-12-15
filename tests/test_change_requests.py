import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import pytest

from app import DECLARATION_VERSION, create_app
from app.change_requests import BacklogStore


@pytest.fixture
def backlog(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_MODE', 'demo')
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'DB': str(tmp_path / 'db.sqlite'),
                      'SESSION_CACHE_DIR': str(tmp_path / 'sessions'), 'CHANGE_REQUESTS_PATH': str(tmp_path / 'backlog.json')})
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("INSERT INTO settings VALUES('admins', ?)", (json.dumps(['ADMIN']),))
        db.execute("INSERT INTO settings VALUES('owners', ?)", (json.dumps(['OWNER']),))

    def client(subject):
        result = app.test_client()
        with result.session_transaction() as session:
            session['declaration_version'] = DECLARATION_VERSION
            session['user'] = dict(sub=subject, name=subject.title(), email=subject.lower() + '@example.com')
        return result
    return app, client('ADMIN'), client('OWNER'), client('EMPLOYEE')


BASE = '/admin/change-requests'


def submit(client, **extra):
    response = client.post(BASE, json=dict(title='Improve pickup', details='Add a clearer pickup summary.', **extra))
    assert response.status_code == 201, response.json
    return response.json


def sprint(client, start='2026-12-14'):
    response = client.post(BASE + '/sprints', json=dict(name='Sprint one', start_date=start))
    assert response.status_code == 201, response.json
    return response.json


def plan(item, sprint_id=None, **extra):
    return dict(version=item['version'], action='approve', title=item['title'], details=item['details'],
                success_criteria='Pickup summary matches the signed sheet.', contact='Warehouse · support@example.com',
                priority=1, sprint_id=sprint_id, assignee='Developer / agent', **extra)


def update(client, item, **body):
    return client.post(BASE + '/' + item['id'], json=dict(version=item['version'], **body))


def test_access_and_owner_only_decisions(backlog):
    app, admin, owner, employee = backlog
    assert employee.get(BASE).status_code == 403
    assert employee.get(BASE + '/data').status_code == 403
    assert employee.post(BASE, json={}).status_code == 403
    assert app.test_client().get(BASE + '/data', headers={'Content-Type': 'application/json'}).status_code == 401
    assert admin.get(BASE).status_code == 200
    assert b'Create a 2-week sprint' not in admin.get(BASE).data
    assert b'Create a 2-week sprint' in owner.get(BASE).data
    item = submit(admin)
    assert item['created_by']['sub'] == 'ADMIN'
    assert item['approval_status'] == 'pending' and item['approved_at'] is None and item['sprint_id'] is None
    for action in ('approve', 'reject', 'plan', 'status'):
        assert update(admin, item, action=action).status_code == 403
    assert admin.post(BASE + '/sprints', json={}).status_code == 403
    assert employee.post(BASE + '/sprints', json={}).status_code == 403
    assert submit(owner)['approval_status'] == 'pending'
    assert admin.post(BASE, json=dict(title='Bypass', details='No', approval_status='accepted')).status_code == 400
    assert owner.get(BASE + '/data').json['requests'][0]['approval_status'] == 'pending'


def test_change_requests_page_contains_script_elements(backlog):
    class Ids(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = set()

        def handle_starttag(self, tag, attrs):
            self.ids.update(value for name, value in attrs if name == 'id')

    _, _, owner, _ = backlog
    page = Ids()
    page.feed(owner.get(BASE).get_data(as_text=True))
    script = (Path(__file__).resolve().parents[1] / 'app' / 'static' / 'change-requests.js').read_text(encoding='utf-8')
    expected = {'cr-' + name for name in re.findall(r"\$\('([^']+)'\)", script)}
    assert not expected - page.ids


def test_approval_planning_lifecycle_and_json_persistence(backlog):
    app, admin, owner, _ = backlog
    item = submit(admin)
    selected_sprint = sprint(owner)
    assert selected_sprint['end_date'] == '2026-12-27'
    invalid = plan(item, selected_sprint['id'])
    invalid['success_criteria'] = ''
    assert owner.post(BASE + '/' + item['id'], json=invalid).status_code == 400
    item = owner.post(BASE + '/' + item['id'], json=plan(item, selected_sprint['id'])).json
    assert item['approval_status'] == 'accepted' and item['approved_by']['sub'] == 'OWNER'
    assert item['approved_at'] and item['created_at'] and item['updated_at']
    assert update(owner, item, action='status', status='completed', completion_notes='Verified').status_code == 400
    item = update(owner, item, action='status', status='in_progress').json
    started = item['started_at']
    assert started and item['completed_at'] is None
    assert update(owner, item, action='status', status='blocked').status_code == 400
    item = update(owner, item, action='status', status='blocked', completion_notes='Awaiting warehouse review.').json
    item = update(owner, item, action='status', status='in_progress').json
    assert item['started_at'] == started
    assert update(owner, item, action='status', status='completed', completion_notes='').status_code == 400
    item = update(owner, item, action='status', status='completed', completion_notes='Compared summary to signed sheet: passed.').json
    assert item['completed_at'] >= started
    assert update(owner, item, action='status', status='in_progress').status_code == 400
    assert owner.post(BASE + '/' + item['id'], json={**plan(item), 'action': 'plan'}).status_code == 400
    stored = json.loads(Path(app.config['CHANGE_REQUESTS_PATH']).read_text())
    assert stored['requests'][0] == item
    assert [h['action'] for h in item['history']] == ['submitted', 'approve', 'status', 'status', 'status', 'status']
    assert all(h['actor']['sub'] == 'OWNER' for h in item['history'][1:])
    reopened = BacklogStore(app.config['CHANGE_REQUESTS_PATH'])
    with reopened.transaction() as persisted:
        assert persisted == stored
    assert admin.get(BASE + '/data').json['requests'][0] == item


def test_rejection_pending_gates_and_conflicts(backlog):
    app, admin, owner, _ = backlog
    item = submit(admin)
    assert update(owner, item, action='status', status='in_progress').status_code == 400
    assert owner.post(BASE + '/' + item['id'], json={**plan(item), 'action': 'plan'}).status_code == 400
    assert update(owner, item, action='reject', decision_reason='').status_code == 400
    rejected = update(owner, item, action='reject', decision_reason='Outside project scope.').json
    assert rejected['approval_status'] == 'rejected' and rejected['reviewed_by']['sub'] == 'OWNER'
    assert rejected['approved_at'] is None and rejected['decision_reason']
    assert update(owner, item, action='reject', decision_reason='Stale').status_code == 409
    assert owner.post(BASE + '/' + rejected['id'], json=plan(rejected)).status_code == 400
    assert update(owner, rejected, action='status', status='in_progress').status_code == 400
    assert owner.post(BASE + '/missing', json={'version': 1, 'action': 'reject'}).status_code == 404
    assert json.loads(Path(app.config['CHANGE_REQUESTS_PATH']).read_text())['requests'][0] == rejected


def test_two_week_sprints_and_planning_validation(backlog):
    _, admin, owner, _ = backlog
    first = sprint(owner, '2028-02-21')
    assert first['end_date'] == '2028-03-05'
    assert owner.post(BASE + '/sprints', json=dict(name='Overlap', start_date='2028-03-05')).status_code == 409
    assert sprint(owner, '2028-03-06')['end_date'] == '2028-03-19'
    assert owner.post(BASE + '/sprints', json=dict(name='Bad date', start_date='2028-02-30')).status_code == 400
    item = submit(admin)
    for bad in (True, 0, 6, '1'):
        body = plan(item)
        body['priority'] = bad
        assert owner.post(BASE + '/' + item['id'], json=body).status_code == 400
    assert owner.post(BASE + '/' + item['id'], json=plan(item, 'unknown')).status_code == 400
    item = owner.post(BASE + '/' + item['id'], json=plan(item)).json
    assert update(owner, item, action='status', status='in_progress').status_code == 400
    body = plan(item, first['id'])
    body['action'] = 'plan'
    item = owner.post(BASE + '/' + item['id'], json=body).json
    assert item['sprint_id'] == first['id'] and item['approved_at']
    assert update(owner, item, action='status', status='cancelled', completion_notes='Superseded by another project.').json['cancelled_at']


def test_csrf_and_blocked_session(backlog):
    app, admin, owner, _ = backlog
    app.config['WTF_CSRF_ENABLED'] = True
    assert admin.post(BASE, json=dict(title='test', details='test')).status_code == 400
    assert owner.post(BASE + '/sprints', json=dict(name='test', start_date='2026-12-14')).status_code == 400
    assert owner.post(BASE + '/missing', json={'version': 1}).status_code == 400
    app.config['WTF_CSRF_ENABLED'] = False
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("INSERT INTO access_blocks VALUES('ADMIN',1,1)")
    assert admin.get(BASE + '/data').status_code == 403


def test_json_store_serializes_writers_and_atomic_failure(tmp_path):
    path = tmp_path / 'backlog.json'
    store = BacklogStore(path)
    def write(index):
        other = BacklogStore(path)
        start = date(2026, 1, 1) + timedelta(days=index * 14)
        with other.transaction() as data:
            data['sprints'].append(dict(id=str(index), name='Sprint', start_date=start.isoformat(),
                end_date=(start + timedelta(days=13)).isoformat(), created_by={}, created_at='now', version=1))
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(write, range(8)))
    assert len(json.loads(path.read_text())['sprints']) == 8
    before = path.read_bytes()
    with patch('app.change_requests.os.replace', side_effect=OSError('Disk unavailable')):
        with pytest.raises(OSError, match='Disk unavailable'):
            with store.transaction() as data:
                data['sprints'][0]['name'] = 'Changed'
    assert path.read_bytes() == before and not list(tmp_path.glob('*.tmp'))
    path.write_text('{corrupt')
    with pytest.raises(json.JSONDecodeError):
        BacklogStore(path)
    assert path.read_text() == '{corrupt'
    path.write_text('{"schema_version": 2, "requests": [], "sprints": []}')
    with pytest.raises(ValueError, match='Unsupported'):
        BacklogStore(path)
