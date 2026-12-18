"""Email pickup confirmations: scoped, expiring, single-use and never changed by GET."""
import json,os,secrets,time
from datetime import date,datetime
from email.message import EmailMessage
from urllib.parse import urlparse
from flask import request,render_template,redirect,url_for,abort,jsonify,flash
from itsdangerous import URLSafeTimedSerializer,BadSignature
from .domain import now
from .email_auth import send_message
from .database import connect, external
from .order_workflow import operational, pickup_response as record_pickup_response

def initialize(app):
    if not external(app.config['DB']):
        with connect(app.config['DB']) as db:db.execute('CREATE TABLE IF NOT EXISTS pickup_response_tokens (id TEXT PRIMARY KEY,order_id TEXT,subject TEXT,email TEXT,bamboo_id TEXT,expires REAL,used_at TEXT,answer TEXT,revoked INTEGER DEFAULT 0)')

def public_url():
    url=os.getenv('SHOP_PUBLIC_URL','').rstrip('/');parsed=urlparse(url)
    if parsed.scheme!='https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:raise ValueError('Set SHOP_PUBLIC_URL to the public HTTPS address employees can access.')
    return url

def pickup_recipients(app,sale):
    with connect(app.config['DB']) as db:orders=[json.loads(r[0]) for r in db.execute('SELECT payload FROM orders WHERE campaign=?',(sale['id'],))]
    groups={};failed=0;recipients=[];bamboo=app.extensions['bamboohr']
    for order in orders:
        if operational(order):groups.setdefault(order['employee']['sub'],[]).append(order)
    for subject,items in groups.items():
        try:
            bid=items[0]['employee'].get('bamboo_id')
            if not bid:raise ValueError('Order lacks a BambooHR identity.')
            user=bamboo.employee(bid)
            if user['sub']!=subject:raise ValueError('Identity mismatch.')
            recipients.append(dict(user,pickup_orders=items))
        except Exception:failed+=1
    # Shared work addresses must not expose distinct employees' private orders.
    by_email={}
    for user in recipients:by_email.setdefault(user['email'].strip().lower(),[]).append(user)
    safe=[]
    for users in by_email.values():
        if len(users)>1:failed+=len(users)
        else:safe.extend(users)
    return safe,failed

def send_pickup_email(app,user,sale,kind,shop_url):
    base=public_url();signer=URLSafeTimedSerializer(app.secret_key,salt='pickup-email-response');items=[]
    hours=max(1,min(168,int(os.getenv('PICKUP_RESPONSE_TTL_HOURS','72'))))
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE')
        for original in user['pickup_orders']:
            row=db.execute('SELECT payload FROM orders WHERE id=?',(original['id'],)).fetchone()
            if not row:continue
            order=json.loads(row[0])
            if not operational(order):continue
            rid=secrets.token_urlsafe(32)
            db.execute('UPDATE pickup_response_tokens SET revoked=1 WHERE order_id=? AND used_at IS NULL',(order['id'],))
            db.execute('INSERT INTO pickup_response_tokens(id,order_id,subject,email,bamboo_id,expires) VALUES(?,?,?,?,?,?)',(rid,order['id'],user['sub'],user['email'],user['bamboo_id'],time.time()+hours*3600))
            token=signer.dumps({'rid':rid});link=base+'/pickup-response/'+token
            items.append(dict(order=order,yes_url=link+'?answer=yes',no_url=link+'?answer=no'))
    if not items:return False
    sender=os.getenv('SMTP_FROM','')
    if not sender:raise ValueError('SMTP sender missing.')
    message=EmailMessage();message['From']=sender;message['To']=user['email'];message['Subject']='CBL Staff Shop · Confirm your pickup · '+sale['name']
    message.set_content(render_template('pickup_email.txt',recipient=user,sale=sale,items=items,hours=hours));message.add_alternative(render_template('pickup_email.html',recipient=user,sale=sale,items=items,hours=hours),subtype='html');send_message(message);return True

def register(app,admin):
    initialize(app);signer=URLSafeTimedSerializer(app.secret_key,salt='pickup-email-response')
    def resolve(token,db):
        try:rid=signer.loads(token,max_age=7*86400)['rid']
        except (BadSignature,KeyError,TypeError):abort(410,description='This pickup confirmation link is invalid or expired. Ask an admin for a new reminder.')
        row=db.execute('SELECT id,order_id,subject,email,bamboo_id,expires,used_at,answer,revoked FROM pickup_response_tokens WHERE id=?',(rid,)).fetchone()
        if not row or row[8] or row[5]<time.time():abort(410,description='This pickup confirmation link has expired or was replaced. Use the latest email or ask an admin for a new reminder.')
        saved=db.execute('SELECT payload FROM orders WHERE id=?',(row[1],)).fetchone()
        if not saved:abort(404)
        order=json.loads(saved[0])
        if not operational(order):abort(410,description='This order is deleted, cancelled or not yet approved. Contact the shop administrator.')
        return row,order
    @app.post('/admin/sales/<sale_id>/pickup-reminder')
    def pickup_reminder(sale_id):
        user=admin()
        if app.config['DEMO']:return jsonify(error='Pickup reminder emails are disabled in demo mode.'),409
        try:public_url()
        except ValueError as error:return jsonify(error=str(error)),409
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload FROM sales WHERE id=?',(sale_id,)).fetchone()
            if not r:abort(404)
            sale=json.loads(r[0])
            if not sale.get('pickup_date'):return jsonify(error='Set the sale pickup date before sending reminders.'),409
            if now().date()<date.fromisoformat(sale['pickup_date']):return jsonify(error='Pickup reminders can be sent on or after the pickup date.'),409
            previous=db.execute("SELECT status,created_at FROM notification_jobs WHERE sale_id=? AND kind='pickup' ORDER BY rowid DESC LIMIT 1",(sale_id,)).fetchone()
            if previous and (previous[0] in ['queued','processing'] or (now()-datetime.fromisoformat(previous[1])).total_seconds()<300):return jsonify(error='A pickup reminder is already queued or was recently sent. Check notification status first.'),429
            from .sale_notifications import enqueue
            job_id=enqueue(db,sale,'pickup',user['sub'])
        return jsonify(job_id=job_id,status='queued'),202
    @app.get('/pickup-response/<token>')
    def pickup_response(token):
        with connect(app.config['DB']) as db:row,order=resolve(token,db)
        answer=request.args.get('answer','')
        return render_template('pickup_response.html',token=token,order=order,answer=answer if answer in ['yes','no'] else '',recorded=row[6] is not None,recorded_answer=row[7])
    @app.post('/pickup-response/<token>')
    def pickup_response_submit(token):
        answer=request.form.get('answer')
        if answer not in ['yes','no','missing']:abort(400,description='Choose all received, some items missing, or not yet collected.')
        with connect(app.config['DB']) as db:row,order=resolve(token,db)
        if row[6]:flash('Your response was already recorded.','info');return redirect(url_for('pickup_response',token=token))
        try:
            user=app.extensions['bamboohr'].employee(row[4])
            if user['sub']!=row[2] or user['email'].strip().lower()!=row[3].strip().lower():abort(403)
        except ValueError:abort(403,description='Your employee record could not be verified. Contact the shop administrator.')
        except Exception as error:
            from werkzeug.exceptions import HTTPException
            if isinstance(error,HTTPException):raise
            abort(503,description='Employee verification is temporarily unavailable. Your response was not saved; try again later.')
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');row,order=resolve(token,db)
            if not row[6]:
                if order.get('workflow_version'):
                    missing=[]
                    if answer=='missing':
                        for key,value in request.form.items():
                            if key.startswith('missing_'):
                                if not value.isascii() or not value.isdecimal():abort(400,description='Missing quantities must be nonnegative whole numbers.')
                                if int(value):missing.append(dict(line_id=key[8:],quantity=int(value)))
                    record_pickup_response(order,answer,missing,row[2],'email')
                    db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(order),order['id']))
                    db.execute('UPDATE pickup_response_tokens SET used_at=?,answer=? WHERE id=?',(now().isoformat(),answer,row[0]))
                    db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),row[2],'email_pickup_response',json.dumps({'order_id':order['id'],'answer':answer})))
                    flash('Thank you. Your pickup response has been recorded.','success')
                    return redirect(url_for('pickup_response',token=token))
                stamp=now().isoformat();order.update(pickup_response_answer=answer,pickup_response_at=stamp,pickup_response_source='email')
                if answer=='yes':
                    order.setdefault('pickup_reported_at',stamp)
                    if not order.get('pickup_confirmed_at'):order['order_status']='Employee reported pickup - awaiting verification'
                    else:
                        order['order_status']='Completed - collection confirmed'
                        if order.get('collection_disputed_at'):order['collection_dispute_resolved_at']=stamp;order['collection_dispute_resolved_by']='employee_email'
                elif order.get('pickup_confirmed_at'):
                    order['collection_disputed_at']=stamp;order.pop('collection_dispute_resolved_at',None);order['order_status']='Collection disputed - employee reports not collected'
                else:order['order_status']='Awaiting pickup - employee reports not collected'
                db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(order),order['id']))
                db.execute('UPDATE pickup_response_tokens SET used_at=?,answer=? WHERE id=?',(stamp,answer,row[0]))
                db.execute('INSERT INTO audit VALUES(?,?,?,?)',(stamp,row[2],'email_pickup_response',json.dumps({'order_id':order['id'],'answer':answer})))
        flash('Thank you. Your pickup response has been recorded.','success');return redirect(url_for('pickup_response',token=token))
