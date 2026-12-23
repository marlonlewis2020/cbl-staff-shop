"""Queue and deliver order-item workbooks to the sales team."""
import json
import os
import re
import uuid
from email.message import EmailMessage

from .database import connect
from .domain import now
from .email_auth import send_message
from .invoice_email import error_code
from .reporting import export_order_items, sorted_orders


JOB_KIND = 'sales_order_items'


def is_dispatchable(order):
    status = str(order.get('order_status', '')).casefold()
    cancelled_or_rejected = order.get('approval_state') in ('cancelled', 'canceled', 'rejected')
    return bool(order.get('lines')) and not order.get('deleted_at') and not order.get('sales_team_email_sent_at') and (
        not cancelled_or_rejected and not status.startswith(('cancelled', 'canceled', 'rejected'))
    )


def queued_orders(app):
    with connect(app.config['DB']) as db:
        rows = db.execute('SELECT payload FROM orders').fetchall()
        active_jobs = db.execute(
            'SELECT id,status,payload FROM notification_jobs WHERE kind=? AND status IN (?,?)',
            (JOB_KIND, 'queued', 'processing'),
        ).fetchall()
    job_status = {}
    for job_id, status, raw in active_jobs:
        payload = json.loads(raw)
        for order_id in payload.get('order_ids', []):
            job_status[order_id] = status
    result = []
    for row in rows:
        order = json.loads(row[0])
        if not is_dispatchable(order):
            continue
        order['sales_team_email_job_status'] = job_status.get(order['id'], 'failed' if order.get('sales_team_email_error_code') else 'not_sent')
        result.append(order)
    return sorted_orders(result)


def send_sales_order_email(recipient, sale, orders):
    sender = os.getenv('SMTP_FROM', '')
    if not sender:
        raise ValueError('Set SMTP_FROM before sending sales order items.')
    message = EmailMessage()
    message['From'] = sender
    message['To'] = recipient
    message['Subject'] = 'CBL Staff Shop · Order items for ' + sale['name']
    message.set_content(
        f"Hello.\n\nAttached are {len(orders)} order(s) for {sale['name']}.\n\n"
        "The workbook contains only the Order Items sheet for sales processing.\n\nKind Regards,\n\nCBL Staff Shop")
    content = export_order_items(orders).getvalue()
    sale_name = re.sub(r'[^A-Za-z0-9_-]+', '_', sale['name']).strip('_') or sale['id']
    message.add_attachment(
        content, maintype='application',
        subtype='vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        filename=f'Order_Items_{sale_name}.xlsx',
    )
    send_message(message)


def enqueue(db, sale, actor):
    db.begin_write()
    active = db.execute(
        'SELECT id FROM notification_jobs WHERE sale_id=? AND kind=? AND status IN (?,?) LIMIT 1',
        (sale['id'], JOB_KIND, 'queued', 'processing'),
    ).fetchone()
    if active:
        raise ValueError('A sales-team email for this sale is already queued or processing.')
    recipient_row = db.execute("SELECT value FROM settings WHERE key='sales_team_email'").fetchone()
    recipient = recipient_row[0].strip() if recipient_row and recipient_row[0] else ''
    if not recipient:
        raise ValueError('Set the sales-team email on the Administration page before sending orders.')
    orders = []
    for order_id, raw in db.execute('SELECT id,payload FROM orders WHERE campaign=?', (sale['id'],)).fetchall():
        order = json.loads(raw)
        if is_dispatchable(order):
            orders.append((order_id, order))
    orders.sort(key=lambda item: (
        item[1]['location'].casefold(), item[1]['employee']['name'].casefold(),
        str(item[1]['employee']['employee_id']).casefold(), item[1]['order_date'], item[0],
    ))
    if not orders:
        raise ValueError('There are no unemailed active orders for this sale.')
    job_id = str(uuid.uuid4())
    stamp = now().isoformat()
    payload = dict(
        sale=dict(id=sale['id'], name=sale['name']),
        recipient=recipient,
        order_ids=[order_id for order_id, _ in orders],
    )
    result = dict(sent=0, failed=0, excluded=0, total=1, order_count=len(orders))
    db.execute(
        'INSERT INTO notification_jobs(id,sale_id,kind,actor,created_at,updated_at,status,payload,result) VALUES(?,?,?,?,?,?,?,?,?)',
        (job_id, sale['id'], JOB_KIND, actor, stamp, stamp, 'queued', json.dumps(payload), json.dumps(result)),
    )
    for order_id, order in orders:
        order['sales_team_email_job_id'] = job_id
        order.pop('sales_team_email_error_code', None)
        db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order_id))
    db.execute(
        'INSERT INTO audit VALUES(?,?,?,?)',
        (stamp, actor, 'queue_sales_team_order_email', json.dumps(dict(job_id=job_id, sale_id=sale['id'], order_ids=payload['order_ids']))),
    )
    return job_id, len(orders)


def process_job(app, job_id, payload):
    result = dict(sent=0, failed=0, excluded=0, total=1, order_count=0)
    with connect(app.config['DB']) as db:
        db.begin_write()
        job = db.execute('SELECT kind,status,payload,actor,result FROM notification_jobs WHERE id=?', (job_id,)).fetchone()
        if not job or job[0] != JOB_KIND:
            raise ValueError('Sales order email job not found.')
        if job[1] != 'processing':
            return json.loads(job[4])
        if json.loads(job[2]) != payload:
            raise ValueError('Sales order email job payload mismatch.')
        delivery = db.execute(
            'SELECT status FROM notification_deliveries WHERE job_id=? AND recipient_key=?',
            (job_id, 'sales_team'),
        ).fetchone()
        if delivery:
            return json.loads(job[4])
        orders = []
        for order_id in payload['order_ids']:
            row = db.execute('SELECT payload FROM orders WHERE id=?', (order_id,)).fetchone()
            if not row:
                continue
            order = json.loads(row[0])
            if order.get('sales_team_email_job_id') == job_id and is_dispatchable(order):
                orders.append(order)
            elif order.get('sales_team_email_job_id') == job_id:
                order.pop('sales_team_email_job_id', None)
                db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order_id))
        if not orders:
            result['error_code'] = 'NO_ACTIVE_UNEMAILED_ORDERS'
            db.execute(
                'UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',
                ('skipped', now().isoformat(), json.dumps(result), job_id),
            )
            db.execute(
                'INSERT INTO audit VALUES(?,?,?,?)',
                (now().isoformat(), job[3], 'sales_team_order_email_skipped', json.dumps(dict(job_id=job_id))),
            )
            return result
        result['order_count'] = len(orders)
        db.execute(
            'INSERT INTO notification_deliveries(job_id,recipient_key,email,status,error_code,updated_at) VALUES(?,?,?,?,?,?)',
            (job_id, 'sales_team', payload['recipient'], 'sending', None, now().isoformat()),
        )
    failure = None
    try:
        with app.app_context():
            app.config.get('SALES_TEAM_EMAIL_SENDER', send_sales_order_email)(
                payload['recipient'], payload['sale'], orders)
        result['sent'] = 1
    except Exception as error:
        failure = error_code(error, 'smtp')
        result.update(failed=1, error_code=failure)
        app.logger.warning('Sales team order email failed [%s]; job %s.', failure, job_id)
    status = 'failed' if failure else 'completed'
    stamp = now().isoformat()
    with connect(app.config['DB']) as db:
        db.begin_write()
        db.execute(
            'UPDATE notification_deliveries SET status=?,error_code=?,updated_at=? WHERE job_id=? AND recipient_key=?',
            ('failed' if failure else 'sent', failure, stamp, job_id, 'sales_team'),
        )
        db.execute(
            'UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',
            (status, stamp, json.dumps(result), job_id),
        )
        for order_id in payload['order_ids']:
            row = db.execute('SELECT payload FROM orders WHERE id=?', (order_id,)).fetchone()
            if not row:
                continue
            order = json.loads(row[0])
            if order.get('sales_team_email_job_id') != job_id:
                continue
            order.pop('sales_team_email_job_id', None)
            if failure:
                order['sales_team_email_error_code'] = failure
            else:
                order['sales_team_email_sent_at'] = stamp
                order.pop('sales_team_email_error_code', None)
            db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order_id))
        db.execute(
            'INSERT INTO audit VALUES(?,?,?,?)',
            (stamp, job[3], 'sales_team_order_email_' + ('failed' if failure else 'sent'),
             json.dumps(dict(job_id=job_id, sale_id=payload['sale']['id'], order_ids=payload['order_ids'], error_code=failure))),
        )
    return result


def register(app, admin):
    @app.post('/admin/reports/late-orders/<sale_id>/send')
    def send_late_orders(sale_id):
        actor = admin()
        if app.config['DEMO']:
            return {'error': 'Sales-team order emails are disabled in demo mode.'}, 409
        with connect(app.config['DB']) as db:
            sale_row = db.execute('SELECT payload FROM sales WHERE id=?', (sale_id,)).fetchone()
            if not sale_row:
                return {'error': 'Sale not found.'}, 404
            sale = json.loads(sale_row[0])
            try:
                job_id, order_count = enqueue(db, sale, actor['sub'])
            except ValueError as error:
                return {'error': str(error)}, 409
        return {'job_id': job_id, 'status': 'queued', 'order_count': order_count}, 202
