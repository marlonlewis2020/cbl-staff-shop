"""Owner-approved project backlog, persisted independently of the shop database."""
import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import abort, jsonify, render_template, request
from .domain import now


STATUSES = ('not_started', 'in_progress', 'blocked', 'completed', 'cancelled')


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def text(body, key, maximum, required=True):
    value = body.get(key, '')
    if not isinstance(value, str):
        raise ValueError(f'{key.replace("_", " ").capitalize()} must be text.')
    value = value.strip()
    if (required and not value) or len(value) > maximum:
        raise ValueError(f'{key.replace("_", " ").capitalize()} is required and must be at most {maximum} characters.' if required else f'{key.replace("_", " ").capitalize()} must be at most {maximum} characters.')
    return value


def actor(user):
    return {key: user.get(key, '') for key in ('sub', 'name', 'email')}


class BacklogStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction():
            pass

    @contextmanager
    def transaction(self):
        # Lock a stable sidecar: replacing the JSON file must not replace its lock.
        with self.path.with_suffix(self.path.suffix + '.lock').open('a+b') as lock:
            lock.seek(0, os.SEEK_END)
            if not lock.tell():
                lock.write(b'\0')
                lock.flush()
            lock.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                exists = self.path.exists()
                data = json.loads(self.path.read_text(encoding='utf-8')) if exists else {
                    'schema_version': 1, 'requests': [], 'sprints': []
                }
                self.validate(data)
                original = json.dumps(data, sort_keys=True)
                yield data
                if not exists or json.dumps(data, sort_keys=True) != original:
                    self.validate(data)
                    self.save(data)
            finally:
                lock.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def validate(data):
        if not isinstance(data, dict) or data.get('schema_version') != 1:
            raise ValueError('Unsupported change-request JSON schema. Restore a compatible backup.')
        if not isinstance(data.get('requests'), list) or not isinstance(data.get('sprints'), list):
            raise ValueError('Invalid change-request JSON store. Restore a valid backup.')
        sprint_ids = set()
        for sprint in data['sprints']:
            if not isinstance(sprint, dict) or not all(key in sprint for key in ('id', 'name', 'start_date', 'end_date', 'created_by', 'created_at', 'version')):
                raise ValueError('Invalid sprint record in the JSON store.')
            start = date.fromisoformat(sprint['start_date'])
            if sprint['id'] in sprint_ids or sprint['end_date'] != (start + timedelta(days=13)).isoformat():
                raise ValueError('Invalid sprint dates or duplicate sprint in the JSON store.')
            sprint_ids.add(sprint['id'])
        request_ids = set()
        required = ('id', 'title', 'details', 'success_criteria', 'contact', 'created_by', 'created_at',
                    'updated_at', 'approved_by', 'approved_at', 'approval_status', 'status', 'priority',
                    'sprint_id', 'assignee', 'started_at', 'completed_at', 'completion_notes', 'version', 'history')
        for item in data['requests']:
            if not isinstance(item, dict) or not all(key in item for key in required):
                raise ValueError('Invalid change-request record in the JSON store.')
            if (item['id'] in request_ids or item['approval_status'] not in ('pending', 'accepted', 'rejected')
                    or item['status'] not in STATUSES or type(item['version']) is not int
                    or item['sprint_id'] is not None and item['sprint_id'] not in sprint_ids
                    or not isinstance(item['history'], list)):
                raise ValueError('Invalid change-request state in the JSON store.')
            request_ids.add(item['id'])

    def save(self, data):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             prefix=self.path.name + '.', suffix='.tmp', delete=False) as output:
                temporary = Path(output.name)
                json.dump(data, output, indent=2, ensure_ascii=True)
                output.write('\n')
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()


def planning(body, data):
    priority = body.get('priority')
    if type(priority) is not int or not 1 <= priority <= 5:
        raise ValueError('Priority must be an integer from 1 (highest) to 5 (lowest).')
    sprint_id = body.get('sprint_id')
    if sprint_id is not None and not any(s['id'] == sprint_id for s in data['sprints']):
        raise ValueError('Select an existing sprint or leave the request unscheduled.')
    return dict(title=text(body, 'title', 160), details=text(body, 'details', 10000),
                success_criteria=text(body, 'success_criteria', 5000), contact=text(body, 'contact', 500),
                assignee=text(body, 'assignee', 300, False), priority=priority, sprint_id=sprint_id)


def register(app, admin, owners):
    store = BacklogStore(app.config['CHANGE_REQUESTS_PATH'])
    app.extensions['change_requests'] = store

    def owner(user):
        if user['sub'] not in owners():
            abort(403, description='Only an owner can approve and plan change requests.')

    def payload():
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400, description='Supply a JSON object.')
        return body

    def event(item, user, action, at, changes):
        item['history'].append(dict(at=at, actor=actor(user), action=action, changes=changes))
        item['updated_at'] = at

    @app.get('/admin/change-requests')
    def change_requests_page():
        user = admin()
        return render_template('change_requests.html', user=user, is_owner=user['sub'] in owners())

    @app.get('/admin/change-requests/data')
    def change_requests_data():
        user = admin()
        with store.transaction() as data:
            return jsonify(**data, is_owner=user['sub'] in owners(), today=now().date().isoformat())

    @app.post('/admin/change-requests')
    def submit_change_request():
        user = admin()
        body = payload()
        if set(body) - {'title', 'details', 'success_criteria', 'contact'}:
            abort(400, description='Submission cannot set approval, sprint or delivery fields.')
        try:
            item = dict(id='CR-' + uuid.uuid4().hex[:12].upper(), title=text(body, 'title', 160),
                        details=text(body, 'details', 10000), success_criteria=text(body, 'success_criteria', 5000, False),
                        contact=text(body, 'contact', 500, False), created_by=actor(user), created_at=timestamp(),
                        approved_by=None, approved_at=None, approval_status='pending', status='not_started',
                        priority=3, sprint_id=None, assignee='', started_at=None, completed_at=None,
                        completion_notes='', decision_reason='', version=1, history=[])
        except ValueError as error:
            abort(400, description=str(error))
        event(item, user, 'submitted', item['created_at'], {'title': item['title'], 'details': item['details'],
              'success_criteria': item['success_criteria'], 'contact': item['contact']})
        with store.transaction() as data:
            data['requests'].append(item)
        return jsonify(item), 201

    @app.post('/admin/change-requests/sprints')
    def create_change_sprint():
        user = admin()
        owner(user)
        body = payload()
        try:
            name = text(body, 'name', 100)
            start = date.fromisoformat(text(body, 'start_date', 10))
            end = start + timedelta(days=13)
        except ValueError as error:
            abort(400, description=str(error))
        with store.transaction() as data:
            if any(start <= date.fromisoformat(s['end_date']) and end >= date.fromisoformat(s['start_date']) for s in data['sprints']):
                abort(409, description='Sprints cannot overlap. Select a start date outside existing sprints.')
            sprint = dict(id='SP-' + uuid.uuid4().hex[:12].upper(), name=name, start_date=start.isoformat(),
                          end_date=end.isoformat(), created_by=actor(user), created_at=timestamp(), version=1)
            data['sprints'].append(sprint)
        return jsonify(sprint), 201

    @app.post('/admin/change-requests/<request_id>')
    def update_change_request(request_id):
        user = admin()
        owner(user)
        body = payload()
        with store.transaction() as data:
            item = next((r for r in data['requests'] if r['id'] == request_id), None)
            if item is None:
                abort(404, description='Change request not found.')
            if type(body.get('version')) is not int or body['version'] != item['version']:
                abort(409, description='This request changed. Refresh and review the latest version before saving.')
            action = body.get('action')
            before = {key: value for key, value in item.items() if key != 'history'}
            at = timestamp()
            try:
                if action in ('approve', 'reject'):
                    if item['approval_status'] != 'pending':
                        raise ValueError('Only pending requests can be approved or rejected.')
                    if action == 'approve':
                        item.update(planning(body, data))
                        item.update(approval_status='accepted', approved_by=actor(user), approved_at=at)
                    else:
                        item.update(approval_status='rejected', decision_reason=text(body, 'decision_reason', 2000))
                    item.update(reviewed_by=actor(user), reviewed_at=at)
                elif action in ('plan', 'status'):
                    if item['approval_status'] != 'accepted':
                        raise ValueError('The owner must approve this request before it enters the backlog.')
                    if action == 'plan':
                        if item['status'] in ('completed', 'cancelled'):
                            raise ValueError('Final requests retain their delivery plan. Submit a follow-up request for further changes.')
                        item.update(planning(body, data))
                    else:
                        status = body.get('status')
                        if status not in STATUSES:
                            raise ValueError('Select a valid delivery status.')
                        if item['status'] in ('completed', 'cancelled'):
                            raise ValueError('Completed and cancelled requests are final. Submit a follow-up request for further work.')
                        if status == item['status']:
                            raise ValueError('Select a different delivery status.')
                        notes = text(body, 'completion_notes', 5000, status in ('blocked', 'completed', 'cancelled'))
                        if status in ('in_progress', 'completed') and not item['sprint_id']:
                            raise ValueError('Assign a sprint before starting work.')
                        if status == 'completed' and not item['started_at']:
                            raise ValueError('Start the request before completing it.')
                        if status == 'not_started' and item['started_at']:
                            raise ValueError('Work has already started; use blocked instead.')
                        item.update(status=status, completion_notes=notes)
                        if status == 'in_progress' and not item['started_at']:
                            item['started_at'] = at
                        if status == 'completed':
                            item['completed_at'] = at
                        if status == 'cancelled':
                            item['cancelled_at'] = at
                else:
                    raise ValueError('Select approve, reject, plan or status.')
            except ValueError as error:
                abort(400, description=str(error))
            item['version'] += 1
            changes = {key: value for key, value in item.items() if key != 'history' and before.get(key) != value}
            event(item, user, action, at, changes)
        return jsonify(item)
