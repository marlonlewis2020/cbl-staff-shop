"""Admin-prepared purchases remain requests until the employee authorizes them."""
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, time as day_time, timedelta
from email.message import EmailMessage
from urllib.parse import urlencode

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .bamboohr import failure_code
from .database import connect, external
from .domain import LOCATIONS, check_tenure, now, payment_terms, quote
from .email_auth import send_message
from .invoice_email import deliver_invoice, error_code
from .order_workflow import reason_from
from .pickup_responses import public_url

EMAIL_LINK_MAX_AGE = 24 * 60 * 60


def deadline(sale):
    if sale.get('pickup_date'):
        pickup = datetime.fromisoformat(sale['pickup_date']).date()
        return datetime.combine(pickup + timedelta(days=1), day_time.min, tzinfo=now().tzinfo)
    return datetime.fromisoformat(sale['closes_at'])


def check_window(sale):
    if not sale['enabled'] or not datetime.fromisoformat(sale['opens_at']) <= now() < deadline(sale):
        raise ValueError('Admin order entry and employee approval are available from sale opening through the end of pickup day (Jamaica time). Without a pickup date, the normal closing time applies.')


def list_requests(app, subject=None, sale_id='', location=''):
    with connect(app.config['DB']) as db:
        rows = db.execute('SELECT payload FROM order_requests WHERE employee=?', (subject,)) if subject else db.execute('SELECT payload FROM order_requests')
        items = [json.loads(row[0]) for row in rows]
    return sorted(
        [dict(item, expired=item['status']=='awaiting_employee' and now() >= datetime.fromisoformat(item['expires_at']))
         for item in items if (not sale_id or item['sale']['id']==sale_id) and (not location or item['location']==location)],
        key=lambda item: (item['created_at'], item['id']), reverse=True)


def send_review_email(prepared, link):
    sender = os.getenv('SMTP_FROM', '')
    if not sender:
        raise ValueError('Set SMTP_FROM before sending employee review requests.')
    message = EmailMessage()
    message['From'] = sender
    message['To'] = prepared['employee']['email']
    message['Subject'] = 'CBL Staff Shop - Review your proposed purchase'
    link_expiry_message = (
        'If it expires before the pickup date, sign in and request a new verification email from the review page.\n\n'
        if prepared['sale'].get('pickup_date') else '\n\n'
    )
    message.set_content(
        f"Hello {prepared['employee']['name']},\n\n"
        f"An administrator prepared purchase request {prepared['id']} for {prepared['sale']['name']}.\n"
        f"Total: JMD {prepared['total_cents']/100:,.2f}\n"
        f"Review by: {prepared['expires_at']} (exclusive deadline).\n\n"
        f"Review link expires 24 hours after delivery. {link_expiry_message}"
        f"Sign in to review the items and all terms, approve, reject, or report a fraudulent purchase:\n{link}\n\n"
        "This is not an accepted order or an invoice. No order or payment authorization is recorded until you approve.")
    message.add_alternative(render_template('order_request_email.html', prepared=prepared, link=link), subtype='html')
    send_message(message)


def register(app, admin, employee, all_sales, sale_catalog, validate_limits, build_order):
    if not external(app.config['DB']):
        with connect(app.config['DB']) as db:
            db.execute('CREATE TABLE IF NOT EXISTS order_requests (id TEXT PRIMARY KEY, employee TEXT, campaign TEXT, payload TEXT)')
    signer = URLSafeTimedSerializer(app.secret_key, salt='admin-order-request')

    def saved(db, request_id):
        row = db.execute('SELECT payload FROM order_requests WHERE id=?', (request_id,)).fetchone()
        if not row:
            abort(404)
        return json.loads(row[0])

    def persist(db, prepared):
        db.execute('UPDATE order_requests SET payload=? WHERE id=?', (json.dumps(prepared), prepared['id']))

    def audit(db, actor, action, detail):
        db.execute('INSERT INTO audit VALUES(?,?,?,?)', (now().isoformat(), actor, action, json.dumps(detail)))

    def verified_target(bamboo_id):
        if not isinstance(bamboo_id, str) or not bamboo_id:
            raise ValueError('Select an existing employee.')
        try:
            user = app.extensions['bamboohr'].employee(bamboo_id)
        except ValueError:
            raise ValueError('The selected employee is not currently eligible or has no valid work email.') from None
        except Exception as error:
            app.logger.warning('Admin order recipient verification failed [%s].', failure_code(error))
            abort(503, description='Employee verification is temporarily unavailable. Try again later.')
        with connect(app.config['DB']) as db:
            if db.execute('SELECT 1 FROM access_blocks WHERE subject=? AND blocked=1', (user['sub'],)).fetchone():
                raise ValueError('The selected employee is blocked from the shop.')
        return user

    def prepare(data):
        user = verified_target(data.get('bamboo_id'))
        sale = next((sale for sale in all_sales() if sale['id']==data.get('sale_id')), None)
        if not sale:
            raise ValueError('Select a valid sale.')
        check_window(sale)
        check_tenure(user, sale, now().date())
        location = data.get('location')
        if location not in LOCATIONS or location in sale.get('disabled_locations', []):
            raise ValueError('Choose an available collection location for this sale.')
        lines, total = quote(data.get('items'), sale_catalog(sale))
        terms = payment_terms(sale, data.get('payment_method'), total, user['name'])
        with connect(app.config['DB']) as db:
            validate_limits(db, user, sale, lines, total)
        return dict(employee=user, sale=sale, lines=lines, total_cents=total, terms=terms, location=location)

    def digest(prepared):
        content = {key:prepared[key] for key in ('employee','sale','lines','total_cents','terms','location')}
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    def deliver(request_id):
        base = public_url()
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            prepared = saved(db, request_id)
            if prepared['status']!='awaiting_employee' or now()>=datetime.fromisoformat(prepared['expires_at']):
                abort(409, description='This request is no longer awaiting employee approval or has expired.')
            if prepared.get('email_status')=='sending' or time.time()-prepared.get('email_attempt_epoch', 0)<60:
                abort(429, description='Please wait before resending. A review email may be in progress.')
            prepared.update(email_status='sending', email_attempt_epoch=time.time())
            persist(db, prepared)
        code = None
        try:
            token = signer.dumps(dict(id=request_id, digest=digest(prepared)))
            link = base+'/employee-order-requests/'+request_id+'?'+urlencode({'token': token})
            app.config.get('ORDER_REQUEST_EMAIL_SENDER', send_review_email)(prepared, link)
        except Exception as error:
            code = error_code(error, 'smtp')
            app.logger.warning('Employee order review email failed [%s]; request remains saved.', code)
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            prepared = saved(db, request_id)
            prepared.update(email_status='failed' if code else 'sent', email_error_code=code)
            persist(db, prepared)
            audit(db, 'order_request_email', 'order_request_email_'+prepared['email_status'], {'request_id':request_id,'error_code':code})
        return prepared

    @app.get('/admin/order-requests/new')
    def admin_order_request_form():
        admin()
        if app.config['DEMO']:
            abort(409, description='Admin-prepared employee purchases require live employee verification and email delivery.')
        try:
            people = app.extensions['bamboohr'].admin_candidates()
        except Exception as error:
            app.logger.warning('Admin order directory lookup failed [%s].', failure_code(error))
            abort(503, description='Unable to load existing employees. Please try again later.')
        return render_template('admin_order_request.html', people=sorted(people,key=lambda p:p['name'].casefold()),
                               sales=all_sales(), locations=LOCATIONS)

    @app.get('/admin/order-requests/catalog')
    def admin_order_request_catalog():
        admin()
        sale = next((sale for sale in all_sales() if sale['id']==request.args.get('sale_id')), None)
        if not sale:
            abort(400, description='Select a valid sale.')
        try:
            check_window(sale)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        return jsonify(list(sale_catalog(sale).values()))

    @app.post('/admin/order-requests/quote')
    def admin_order_request_quote():
        admin()
        if app.config['DEMO']:
            abort(409, description='Employee review requests are unavailable in demo mode.')
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid order details.')
        try:
            prepared = prepare(data)
            return jsonify(dict(prepared, quote_token=signer.dumps(digest(prepared))))
        except (ValueError, TypeError, AttributeError) as error:
            return jsonify(error=str(error)), 400

    @app.post('/admin/order-requests')
    def create_order_request():
        actor = admin()
        if app.config['DEMO'] or os.getenv('LIVE_ORDERS_ENABLED')!='true':
            abort(409, description='Live ordering must be enabled before sending employee review requests.')
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid order details.')
        try:
            public_url()
            request_id = str(uuid.UUID(data.get('request_id', '')))
            prepared = prepare(data)
            try:
                reviewed = signer.loads(data.get('quote_token',''), max_age=1800)
            except BadSignature:
                raise ValueError('Review the proposed order again before sending.') from None
            if reviewed!=digest(prepared):
                raise ValueError('Employee, sale, or prices changed. Review the proposed order again.')
            prepared.update(id=request_id, created_at=now().isoformat(), created_by=actor['sub'],
                            created_by_name=actor['name'], expires_at=deadline(prepared['sale']).isoformat(),
                            status='awaiting_employee', email_status='pending')
            with connect(app.config['DB']) as db:
                db.execute('BEGIN IMMEDIATE')
                existing = db.execute('SELECT payload FROM order_requests WHERE id=?', (request_id,)).fetchone()
                if existing:
                    old = json.loads(existing[0])
                    if digest(old)!=digest(prepared):
                        abort(409, description='Submission reference already used for a different request.')
                    return jsonify(old)
                latest = db.execute('SELECT payload FROM sales WHERE id=?',(prepared['sale']['id'],)).fetchone()
                if not latest or json.loads(latest[0])!=prepared['sale']:
                    raise ValueError('Sale changed. Review the proposed order again.')
                check_window(prepared['sale'])
                validate_limits(db, prepared['employee'], prepared['sale'], prepared['lines'], prepared['total_cents'])
                db.execute('INSERT INTO order_requests(id,employee,campaign,payload) VALUES(?,?,?,?)',
                           (request_id,prepared['employee']['sub'],prepared['sale']['id'],json.dumps(prepared)))
                audit(db, actor['sub'], 'admin_prepared_order', {'request_id':request_id,'employee':prepared['employee']['sub']})
            prepared = deliver(request_id)
            return jsonify(prepared), 201
        except (ValueError, TypeError, AttributeError) as error:
            return jsonify(error=str(error)), 400

    @app.post('/admin/order-requests/<request_id>/resend')
    def resend_order_request(request_id):
        admin()
        with connect(app.config['DB']) as db:
            prepared = saved(db, request_id)
        try:
            user = verified_target(prepared['employee']['bamboo_id'])
            if user['sub']!=prepared['employee']['sub'] or user['email']!=prepared['employee']['email']:
                abort(409, description='Employee identity or email changed. Create a new request.')
            return jsonify(deliver(request_id))
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @app.post('/employee-order-requests/<request_id>/resend')
    def employee_resend_order_request(request_id):
        user = employee()
        prepared = owned(request_id, user)
        pickup_date = prepared['sale'].get('pickup_date')
        if (prepared['status'] != 'awaiting_employee' or not pickup_date
                or datetime.fromisoformat(pickup_date).date() < now().date()
                or now() >= datetime.fromisoformat(prepared['expires_at'])):
            abort(409, description='A new review email is available only while this request is awaiting approval through its pickup date.')
        result = deliver(request_id)
        if result['email_status'] == 'sent':
            flash('A new purchase request verification email was sent.', 'success')
        else:
            flash('The verification email could not be sent. Please try again later.', 'warning')
        return redirect(url_for('employee_order_review', request_id=request_id))

    @app.post('/admin/order-requests/<request_id>/cancel')
    def cancel_order_request(request_id):
        actor = admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter a cancellation reason.')
        reason = reason_from(data)
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            prepared = saved(db, request_id)
            if prepared['status'] != 'awaiting_employee':
                abort(409, description='This request is no longer awaiting employee approval. Refresh the report.')
            prepared.update(status='cancelled', cancelled_at=now().isoformat(),
                            cancelled_by=actor['sub'], cancellation_reason=reason)
            persist(db, prepared)
            audit(db, actor['sub'], 'admin_cancelled_order_request', {'request_id':request_id,'reason':reason})
        return jsonify(prepared)

    @app.post('/admin/order-requests/<request_id>/review')
    def review_flagged_request(request_id):
        actor = admin()
        note = request.form.get('note', '').strip()
        if not note or len(note)>500:
            abort(400, description='Enter an investigation note of at most 500 characters.')
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            prepared = saved(db, request_id)
            if prepared['status']!='fraud_reported':
                abort(409, description='Only fraud reports can be marked reviewed.')
            prepared.update(fraud_reviewed_at=now().isoformat(), fraud_reviewed_by=actor['sub'], fraud_review_note=note)
            persist(db, prepared)
            audit(db, actor['sub'], 'reviewed_fraud_report', {'request_id':request_id,'note':note})
        flash('Fraud report reviewed. No purchase was authorized.', 'success')
        return redirect(url_for('reports'))

    def owned(request_id, user):
        with connect(app.config['DB']) as db:
            prepared = saved(db, request_id)
        if prepared['employee']['sub']!=user['sub']:
            abort(404)
        if prepared['employee']['email']!=user['email']:
            abort(403, description='Your work email changed. Ask an administrator to issue a new request.')
        return prepared

    @app.get('/employee-order-requests/<request_id>')
    def employee_order_review(request_id):
        if not session.get('user'):
            token = request.args.get('token')
            session['order_review_next'] = url_for('employee_order_review', request_id=request_id, **({'token': token} if token else {}))
            return redirect(url_for('login'))
        user = employee()
        prepared = owned(request_id, user)
        link_expired = False
        token = request.args.get('token')
        if token:
            try:
                signed = signer.loads(token, max_age=EMAIL_LINK_MAX_AGE)
            except SignatureExpired:
                link_expired = True
            except BadSignature:
                abort(400, description='This purchase request email link is invalid.')
            else:
                if signed != dict(id=request_id, digest=digest(prepared)):
                    abort(409, description='This purchase request has changed. Request a new email from the Orders page.')
        pickup_date = prepared['sale'].get('pickup_date')
        can_resend_email = bool(
            link_expired and prepared['status'] == 'awaiting_employee' and pickup_date
            and datetime.fromisoformat(pickup_date).date() >= now().date()
            and now() < datetime.fromisoformat(prepared['expires_at'])
        )
        return render_template('order_request_review.html', prepared=prepared,
                               expired=now()>=datetime.fromisoformat(prepared['expires_at']),
                               link_expired=link_expired, can_resend_email=can_resend_email,
                               review_token=signer.dumps(dict(id=request_id,digest=digest(prepared))))

    @app.post('/employee-order-requests/<request_id>')
    def employee_order_decision(request_id):
        user = employee()
        prepared = owned(request_id, user)
        decision = request.form.get('decision')
        note = request.form.get('note','').strip()
        if decision not in ('accept','reject','fraud') or len(note)>500:
            abort(400, description='Choose approve, reject, or report fraud; notes must be at most 500 characters.')
        if prepared['status']!='awaiting_employee':
            if prepared['status']=='accepted' and decision=='accept':
                return redirect(url_for('invoice',order_id=request_id))
            abort(409, description='A decision has already been recorded for this request.')
        if decision=='accept':
            if app.config['DEMO'] or os.getenv('LIVE_ORDERS_ENABLED')!='true':
                abort(409, description='Live ordering is not enabled.')
            if request.form.get('authorize')!='yes' or request.form.get('confirm_shop')!='yes':
                abort(400, description='Confirm all displayed shop and payment terms before approving.')
            try:
                reviewed = signer.loads(request.form.get('review_token',''),max_age=1800)
            except BadSignature:
                abort(400, description='Reopen this review page before approving.')
            if reviewed!=dict(id=request_id,digest=digest(prepared)):
                abort(409, description='The request changed. Reopen the review page.')
            # Department lookup happens outside the write transaction.
            order = build_order(user,prepared['sale'],prepared['lines'],prepared['total_cents'],
                                prepared['terms'],prepared['location'],request_id)
        try:
            with connect(app.config['DB']) as db:
                db.execute('BEGIN IMMEDIATE')
                prepared = saved(db, request_id)
                if prepared['status']!='awaiting_employee':
                    if prepared['status']=='accepted' and decision=='accept':
                        return redirect(url_for('invoice',order_id=request_id))
                    abort(409, description='A decision has already been recorded for this request.')
                stamp = now().isoformat()
                if decision=='accept':
                    latest = db.execute('SELECT payload FROM sales WHERE id=?',(prepared['sale']['id'],)).fetchone()
                    if not latest or json.loads(latest[0])!=prepared['sale']:
                        raise ValueError('Sale details changed. Ask an administrator for a new request.')
                    check_window(prepared['sale'])
                    if now()>=datetime.fromisoformat(prepared['expires_at']):
                        raise ValueError('This request has expired. It cannot be approved.')
                    if db.execute('SELECT 1 FROM access_blocks WHERE subject=? AND blocked=1',(user['sub'],)).fetchone():
                        abort(403)
                    check_tenure(user,prepared['sale'],now().date())
                    current_lines,current_total = quote(
                        [dict(sku=line['sku'],uom=line['uom'],quantity=line['quantity']) for line in prepared['lines']],
                        sale_catalog(prepared['sale']))
                    if current_lines!=prepared['lines'] or current_total!=prepared['total_cents'] or payment_terms(prepared['sale'],prepared['terms']['method'],current_total,user['name'])!=prepared['terms']:
                        raise ValueError('Products, prices, or employee details changed. Ask an administrator for a new request.')
                    validate_limits(db,user,prepared['sale'],prepared['lines'],prepared['total_cents'])
                    order.update(source='admin_request', prepared_by=prepared['created_by'],
                                 prepared_at=prepared['created_at'], employee_accepted_at=stamp,
                                 order_status='Submitted - awaiting validation', invoice_kind='proforma',
                                 shop_terms_confirmed_at=stamp, shop_declaration_version=session.get('declaration_version'))
                    db.execute('INSERT INTO orders(id,employee,campaign,total,payload,sync_status) VALUES(?,?,?,?,?,?)',
                               (request_id,user['sub'],prepared['sale']['id'],prepared['total_cents'],json.dumps(order),'awaiting_validation'))
                prepared.update(status={'accept':'accepted','reject':'rejected','fraud':'fraud_reported'}[decision],
                                decided_at=stamp, decided_by=user['sub'], employee_note=note)
                persist(db,prepared)
                audit(db,user['sub'],'employee_order_'+decision,{'request_id':request_id,'note':note})
        except (ValueError, TypeError, AttributeError) as error:
            abort(409,description=str(error))
        if decision=='accept':
            delivered = deliver_invoice(app,request_id,automatic=True)
            flash('Order accepted and awaiting admin validation. Your proforma invoice is available below.', 'success')
            if delivered.get('invoice_email_status')!='sent':
                flash('Your order is saved, but the proforma invoice email failed. Use Email invoice again to retry.', 'warning')
            return redirect(url_for('invoice',order_id=request_id))
        flash('Your fraud report has been sent to the administrators. No order was placed.' if decision=='fraud' else 'Request rejected. No order was placed.','success')
        return redirect(url_for('employee_order_review',request_id=request_id))

    @app.post('/admin/orders/<order_id>/validate')
    def validate_prepared_order(order_id):
        actor = admin()
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload,sync_status FROM orders WHERE id=?',(order_id,)).fetchone()
            if not row:
                abort(404)
            order = json.loads(row[0])
            if order.get('deleted_at') or order.get('source')!='admin_request' or not order.get('employee_accepted_at'):
                abort(409,description='Only employee-accepted admin orders can be validated.')
            if not order.get('validated_at'):
                order.update(validated_at=now().isoformat(), validated_by=actor['sub'], order_status='Validated - awaiting pickup')
                db.execute('UPDATE orders SET payload=?,sync_status=? WHERE id=?',(json.dumps(order),'pending',order_id))
                audit(db,actor['sub'],'validated_employee_order',{'order_id':order_id})
        flash('Employee-approved order validated.','success')
        return redirect(url_for('reports'))
