"""Versioned documents stored in order JSON; callers own the write transaction.

Call issue_document/enqueue_document after BEGIN IMMEDIATE and loading the order.
They persist the supplied order and queue in that same transaction, never commit.
Document records are immutable; document_deliveries holds mutable delivery state.
invoice_email_* fields are compatibility display mirrors for the current document.
The notification worker must claim a job as processing before invoking the processor.
"""
from copy import deepcopy
import hashlib
import json
import time
import uuid

from .database import connect
from .domain import now


KINDS = {'proforma': 'P', 'invoice': 'I', 'credit_note': 'C', 'update': 'U'}
DOCUMENT_VERSION = 1


def _document(order, document_id=None):
    if document_id is not None and (not isinstance(document_id, str) or not document_id):
        raise ValueError('Document not found.')
    selected = document_id if document_id is not None else order.get('current_document_id')
    documents = order.get('documents', [])
    if selected is None and documents:
        selected = documents[-1]['id']
    for document in documents:
        if document['id'] == selected:
            return document
    raise ValueError('Document not found.')


def document_order(order, document_id=None):
    """Render a frozen version with live deletion metadata, or the unchanged legacy order."""
    if document_id is not None and (not isinstance(document_id, str) or not document_id):
        raise ValueError('Document not found.')
    if not order.get('workflow_version'):
        if document_id is not None:
            raise ValueError('Document not found.')
        return order
    if order.get('document_kind') and 'documents' not in order:
        if document_id is not None and document_id != order.get('document_id'):
            raise ValueError('Document not found.')
        return deepcopy(order)
    document = _document(order, document_id)
    if document.get('version') != DOCUMENT_VERSION:
        raise ValueError('Unsupported document version.')
    snapshot = deepcopy(document['snapshot'])
    snapshot['document_issued_at'] = document.get('issued_at')
    for key in ('deleted_at', 'deleted_by', 'deletion_reason', 'deletion_requires_reconciliation',
                'order_status_before_deletion', 'sync_status_before_deletion'):
        if key in order:
            snapshot[key] = deepcopy(order[key])
        else:
            snapshot.pop(key, None)
    return snapshot


def document_context(order):
    """Shared wording for plain-text, HTML and PDF documents."""
    kind = order.get('document_kind') or order.get('invoice_kind')
    if kind == 'proforma':
        return ('Proforma invoice', 'PROFORMA — Not a final invoice. Pending approval and stock confirmation. Not proof of payment.')
    if kind == 'invoice':
        return ('Final invoice', 'Final invoice — Not proof of payment. Original employee authorization is recorded below; revised quantities, totals or payment terms are not newly signed.')
    if kind == 'credit_note':
        return ('Credit note', 'Credit note — Records an adjustment to the order. It does not confirm that a refund has been paid or that payroll deductions have been reversed.')
    if kind == 'update':
        return ('Order update', 'Status update only — This is not a new invoice or charge, and is not proof of a refund.')
    return ('Order invoice', 'This order invoice is not proof of payment. Orders remain subject to approval and stock availability. The warehouse invoice remains the official invoice where required by the purchase process.')


def _digest(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def _save_order(db, order):
    db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order['id']))


def _mirror_delivery(order, document_id):
    if order.get('current_document_id') != document_id:
        return
    tracking = order.get('document_deliveries', {}).get(document_id)
    if not tracking:
        return
    order['invoice_email_status'] = tracking['status']
    order['invoice_email_error_code'] = tracking.get('error_code')
    for field, source in [('attempt_epoch', 'attempt_epoch'), ('attempted_at', 'attempted_at'), ('sent_at', 'sent_at')]:
        target = 'invoice_email_' + field
        if source in tracking:
            order[target] = tracking[source]
        else:
            order.pop(target, None)


def cancel_pending_document_deliveries(order, reason='DATABASE_RESTORED'):
    """Reconcile order tracking after its durable jobs have been cancelled.

    Queued deliveries are safe to retry after their cooldown. A sending delivery
    has an unknown outcome and must remain blocked pending external review.
    The caller persists the order in the same transaction that skips the jobs.
    """
    changed = False
    for document_id, tracking in order.get('document_deliveries', {}).items():
        status = tracking.get('status')
        if status in {'queued', 'pending'}:
            tracking.update(status='skipped', error_code=reason)
        elif status == 'sending':
            tracking.update(status='uncertain', error_code='DELIVERY_REVIEW_REQUIRED',
                            recovery_reason=reason)
        else:
            continue
        _mirror_delivery(order, document_id)
        changed = True
    return changed


def _audit(db, actor, action, order_id, document_id, **extra):
    db.execute('INSERT INTO audit VALUES(?,?,?,?)', (
        now().isoformat(), actor, action,
        json.dumps(dict(order_id=order_id, document_id=document_id, **extra))))


def review_document_delivery(db, order, document_id, actor, reason, sent):
    """Record an externally verified uncertain outcome; never enqueue a retry.

    The caller must lock and load the order in a write transaction. Live sending
    and active jobs cannot be reviewed; persist order, job and audit atomically.
    """
    if not isinstance(document_id, str) or not document_id:
        raise ValueError('Document not found.')
    _document(order, document_id)
    if type(sent) is not bool:
        raise ValueError('Delivery outcome must be true or false.')
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ValueError('A review reason of at most 500 characters is required.')
    reason = reason.strip()
    tracking = order.get('document_deliveries', {}).get(document_id)
    if not tracking or tracking.get('status') != 'uncertain':
        raise ValueError('Only uncertain deliveries can be reviewed.')
    job_id = tracking.get('job_id')
    job = db.execute('SELECT kind,status,payload FROM notification_jobs WHERE id=?', (job_id,)).fetchone() if job_id else None
    if job:
        try:
            payload = json.loads(job[2])
            if job[0] != 'order_document' or payload.get('order_id') != order['id'] or payload.get('document_id') != document_id:
                raise ValueError('Document job mismatch.')
        except (TypeError, AttributeError, json.JSONDecodeError):
            raise ValueError('Document job mismatch.') from None
        if job[1] in {'queued', 'processing'}:
            raise ValueError('An active delivery job cannot be reviewed.')
    stamp = now().isoformat()
    status = 'sent' if sent else 'failed'
    failure = None if sent else 'DELIVERY_CONFIRMED_NOT_SENT'
    if job:
        db.execute('UPDATE notification_deliveries SET status=?,error_code=?,updated_at=? WHERE job_id=? AND recipient_key=?',
                   (status, failure, stamp, job_id, document_id))
        if job[1] == 'skipped':
            result = dict(sent=int(sent), failed=int(not sent), excluded=0, total=1, reviewed=True)
            if failure:
                result['error_code'] = failure
            db.execute('UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',
                       ('completed' if sent else 'failed', stamp, json.dumps(result), job_id))
    tracking.update(status=status, error_code=failure, reviewed_at=stamp, reviewed_by=actor, review_reason=reason)
    _mirror_delivery(order, document_id)
    _save_order(db, order)
    _audit(db, actor, 'review_order_document_delivery', order['id'], document_id,
           job_id=job_id, reason=reason, sent=sent)


def issue_document(db, order, kind, actor, note=''):
    """Issue a numbered frozen document and queue it atomically; return its ID."""
    if kind not in KINDS:
        raise ValueError('Invalid document kind.')
    if not order.get('workflow_version'):
        raise ValueError('Versioned workflow required.')
    sequence = 1 + sum(d['kind'] == kind for d in order.get('documents', []))
    document_id = str(uuid.uuid4())
    number = order.get('invoice_number') or 'CBL-' + order['id'].upper()
    number += '-' + KINDS[kind] + str(sequence)
    snapshot = deepcopy({key: value for key, value in order.items()
                         if key not in {'documents', 'current_document_id', 'document_deliveries'}
                         and not key.startswith('invoice_email_') and not key.startswith('document_')})
    snapshot.update(document_id=document_id, document_kind=kind, document_number=number,
                    document_note=note, document_version=DOCUMENT_VERSION)
    document = dict(id=document_id, kind=kind, number=number, note=note,
                    version=DOCUMENT_VERSION, issued_at=now().isoformat(),
                    issued_by=actor, snapshot=snapshot)
    order.setdefault('documents', []).append(document)
    order['current_document_id'] = document_id
    _audit(db, actor, 'issue_order_document', order['id'], document_id, kind=kind, number=number)
    if order.get('demo'):
        order.setdefault('document_deliveries', {})[document_id] = {'status': 'demo_not_sent'}
        _mirror_delivery(order, document_id)
        _save_order(db, order)
    else:
        enqueue_document(db, order, document_id, actor)
    return document_id


def enqueue_document(db, order, document_id, actor):
    """Queue an explicit resend; pending/uncertain sends block it, with a 60s cooldown."""
    if not isinstance(document_id, str) or not document_id:
        raise ValueError('Document not found.')
    document = _document(order, document_id)
    document_order(order, document_id)
    if order.get('demo'):
        raise ValueError('Demo documents cannot be emailed.')
    tracking = order.setdefault('document_deliveries', {}).get(document_id, {})
    if tracking.get('status') == 'uncertain':
        raise ValueError('This document delivery has an uncertain outcome and requires review before resend.')
    if tracking.get('status') in {'queued', 'pending', 'sending'}:
        raise ValueError('A document delivery is pending or its outcome is uncertain.')
    if time.time() - tracking.get('attempt_epoch', 0) < 60:
        raise ValueError('Please wait 60 seconds before resending this document.')
    # Also inspect durable jobs so stale order-side delivery state cannot permit duplicates.
    for row in db.execute("SELECT payload FROM notification_jobs WHERE sale_id=? AND kind='order_document' AND status IN ('queued','processing')",
                          (order['sale_id'],)).fetchall():
        payload = json.loads(row[0])
        if payload.get('order_id') == order['id'] and payload.get('document_id') == document_id:
            raise ValueError('A document delivery is already pending.')
    job_id = str(uuid.uuid4())
    stamp = now().isoformat()
    payload = dict(sale={'id': order['sale_id'], 'name': order['sale_name']},
                   order_id=order['id'], document_id=document_id,
                   document_version=DOCUMENT_VERSION, document_hash=_digest(document))
    db.execute('INSERT INTO notification_jobs(id,sale_id,kind,actor,created_at,updated_at,status,payload,result) VALUES(?,?,?,?,?,?,?,?,?)',
               (job_id, order['sale_id'], 'order_document', actor, stamp, stamp, 'queued',
                json.dumps(payload), json.dumps(dict(sent=0, failed=0, excluded=0, total=1))))
    order['document_deliveries'][document_id] = dict(
        job_id=job_id, status='queued', queued_at=stamp, attempt_epoch=time.time(), error_code=None)
    _mirror_delivery(order, document_id)
    _save_order(db, order)
    _audit(db, actor, 'queue_order_document', order['id'], document_id, job_id=job_id)
    return job_id


def process_document_job(app, job_id, payload):
    """Send a claimed job once, merging only delivery state into the latest order.

    A durable 'sending' row is deliberately never retried: a crash after SMTP accepts
    mail cannot distinguish successful delivery from failure.
    """
    from .invoice_email import send_invoice, error_code

    result = dict(sent=0, failed=0, excluded=0, total=1)
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        job = db.execute('SELECT kind,status,payload,actor,result FROM notification_jobs WHERE id=?', (job_id,)).fetchone()
        if not job or job[0] != 'order_document':
            raise ValueError('Document job not found.')
        if job[1] != 'processing':
            return json.loads(job[4])
        saved_payload = json.loads(job[2])
        if saved_payload != payload:
            raise ValueError('Document job payload mismatch.')
        order_id, document_id = payload['order_id'], payload['document_id']
        previous = db.execute('SELECT status,error_code FROM notification_deliveries WHERE job_id=? AND recipient_key=?',
                              (job_id, document_id)).fetchone()
        # Another processor may still be sending. Do not change its result or retry.
        if previous:
            return json.loads(job[4])
        row = db.execute('SELECT payload FROM orders WHERE id=?', (order_id,)).fetchone()
        order = json.loads(row[0]) if row else None
        failure = None
        try:
            if not order:
                raise ValueError('Missing order.')
            document = _document(order, document_id)
            snapshot = document_order(order, document_id)
            if payload.get('document_version') != DOCUMENT_VERSION or _digest(document) != payload.get('document_hash'):
                raise ValueError('Changed snapshot.')
        except (ValueError, KeyError, TypeError):
            failure = 'DOCUMENT_SNAPSHOT_UNAVAILABLE'
        if not failure and order.get('demo'):
            failure = 'DEMO_DOCUMENT_EXCLUDED'
        if failure:
            result.update(excluded=1, error_code=failure)
            db.execute('UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',
                       ('skipped', now().isoformat(), json.dumps(result), job_id))
            if order:
                tracking = order.get('document_deliveries', {}).get(document_id)
                if tracking and tracking.get('job_id') == job_id:
                    tracking.update(status='skipped', error_code=failure)
                    _mirror_delivery(order, document_id)
                    _save_order(db, order)
            _audit(db, job[3], 'order_document_skipped', order_id, document_id, job_id=job_id, error_code=failure)
            return result
        recipient = snapshot.get('employee', {}).get('email', '')
        stamp = now().isoformat()
        db.execute('INSERT INTO notification_deliveries(job_id,recipient_key,email,status,error_code,updated_at) VALUES(?,?,?,?,?,?)',
                   (job_id, document_id, recipient, 'sending', None, stamp))
        tracking = order.setdefault('document_deliveries', {}).get(document_id)
        if tracking and tracking.get('job_id') == job_id:
            tracking.update(status='sending', attempted_at=stamp, attempt_epoch=time.time())
            _mirror_delivery(order, document_id)
            _save_order(db, order)
    failure = None
    try:
        with app.app_context():
            app.config.get('INVOICE_EMAIL_SENDER', send_invoice)(snapshot)
        result['sent'] = 1
    except Exception as error:
        failure = error_code(error)
        # Overrides can raise arbitrary exceptions; never log their messages.
        result.update(failed=1, error_code=failure)
        app.logger.warning('Order document delivery failed [%s]; job %s. No automatic resend.', failure, job_id)
    status = 'failed' if failure else 'sent'
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        stamp = now().isoformat()
        db.execute('UPDATE notification_deliveries SET status=?,error_code=?,updated_at=? WHERE job_id=? AND recipient_key=?',
                   (status, failure, stamp, job_id, document_id))
        db.execute('UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',
                   ('failed' if failure else 'completed', stamp, json.dumps(result), job_id))
        row = db.execute('SELECT payload FROM orders WHERE id=?', (order_id,)).fetchone()
        if row:
            latest = json.loads(row[0])
            tracking = latest.get('document_deliveries', {}).get(document_id)
            if tracking and tracking.get('job_id') == job_id:
                tracking.update(status=status, error_code=failure, completed_at=stamp)
                if not failure:
                    tracking['sent_at'] = stamp
                _mirror_delivery(latest, document_id)
                _save_order(db, latest)
        _audit(db, 'invoice_email', 'order_document_' + status, order_id, document_id,
               job_id=job_id, error_code=failure)
    return result
