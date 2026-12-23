"""Durable sale-email jobs with per-recipient outcomes; web requests only queue work."""
import json,os,uuid,time,threading,sqlite3,re
from datetime import datetime
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from flask import render_template
import psycopg
import pymysql
from .domain import now,check_tenure
from .email_auth import send_message
from .invoice_email import error_code
from .database import connect, external

TERMINAL={'completed','partial','failed','skipped'}

def worker_error_code(error):
    if isinstance(error,pymysql.Error):
        number=error.args[0] if error.args and isinstance(error.args[0],int) else None
        if number==2003:
            message=str(error).lower()
            if 'certificate_verify_failed' in message or 'certificate verify failed' in message:return 'DATABASE_MYSQL_2003_TLS'
            if 'getaddrinfo failed' in message or 'name or service not known' in message:return 'DATABASE_MYSQL_2003_DNS'
            if 'timed out' in message:return 'DATABASE_MYSQL_2003_TIMEOUT'
            if 'connection refused' in message:return 'DATABASE_MYSQL_2003_REFUSED'
        return 'DATABASE_MYSQL_'+str(number) if number is not None else 'DATABASE_MYSQL_ERROR'
    if isinstance(error,psycopg.Error):
        state=error.sqlstate
        return 'DATABASE_POSTGRES_'+state if state and re.fullmatch(r'[A-Z0-9]{5}',state) else 'DATABASE_POSTGRES_ERROR'
    if isinstance(error,sqlite3.Error):
        number=getattr(error,'sqlite_errorcode',None)
        return 'DATABASE_SQLITE_'+str(number) if isinstance(number,int) else 'DATABASE_SQLITE_ERROR'
    if isinstance(error,RuntimeError) and str(error)=='Could not acquire the MySQL/MariaDB write lock.':return 'DATABASE_WRITE_LOCK_UNAVAILABLE'
    if isinstance(error,RuntimeError) and str(error)=='MySQL/MariaDB connection pool is exhausted.':return 'DATABASE_POOL_EXHAUSTED'
    return 'UNEXPECTED_WORKER_ERROR'

def initialize(app):
    if not external(app.config['DB']):
        with connect(app.config['DB']) as db:
            db.execute('CREATE TABLE IF NOT EXISTS notification_jobs (id TEXT PRIMARY KEY,sale_id TEXT,kind TEXT,actor TEXT,created_at TEXT,updated_at TEXT,status TEXT,payload TEXT,result TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS notification_deliveries (job_id TEXT,recipient_key TEXT,email TEXT,status TEXT,error_code TEXT,updated_at TEXT,PRIMARY KEY(job_id,recipient_key))')

def enqueue(db,sale,kind,actor):
    job_id=str(uuid.uuid4());stamp=now().isoformat();payload={'sale':sale,'shop_url':os.getenv('SHOP_PUBLIC_URL','').strip()}
    if kind=='admins':
        rows=db.execute("SELECT value FROM settings WHERE key IN ('admins','owners')").fetchall()
        payload['admin_subjects']=sorted({subject for row in rows for subject in json.loads(row[0])})
    db.execute('INSERT INTO notification_jobs VALUES(?,?,?,?,?,?,?,?,?)',(job_id,sale['id'],kind,actor,stamp,stamp,'queued',json.dumps(payload),json.dumps({'sent':0,'failed':0,'excluded':0,'total':None})))
    db.execute('INSERT INTO audit VALUES(?,?,?,?)',(stamp,actor,'queue_sale_email',json.dumps({'job_id':job_id,'sale_id':sale['id'],'audience':kind})))
    return job_id

def queued_display(value):
    return datetime.fromisoformat(value).astimezone(ZoneInfo('America/Jamaica')).strftime('%b %d %Y %I:%M %p')

def jobs(app,limit=20):
    with connect(app.config['DB']) as db:rows=db.execute('SELECT id,sale_id,kind,created_at,status,payload,result FROM notification_jobs ORDER BY rowid DESC LIMIT ?',(limit,)).fetchall()
    return [dict(id=r[0],sale_id=r[1],kind=r[2],created_at=r[3],queued_at_display=queued_display(r[3]),status=r[4],sale_name=json.loads(r[5])['sale']['name'],**json.loads(r[6])) for r in rows]

def public_job(app,job_id):
    with connect(app.config['DB']) as db:r=db.execute('SELECT sale_id,kind,status,result,payload,created_at FROM notification_jobs WHERE id=?',(job_id,)).fetchone()
    if not r:return None
    return dict(id=job_id,sale_id=r[0],kind=r[1],status=r[2],sale_name=json.loads(r[4])['sale']['name'],created_at=r[5],queued_at_display=queued_display(r[5]),**json.loads(r[3]))

def send_sale_email(app,user,sale,kind,shop_url):
    sender=os.getenv('SMTP_FROM','')
    if not sender:raise ValueError('SMTP sender missing.')
    # Use a link only when a public HTTPS URL has been deliberately configured.
    public_url=shop_url.rstrip('/') if shop_url.startswith('https://') else ''
    title='New sale created' if kind=='admins' else ('Upcoming staff sale' if datetime.fromisoformat(sale['opens_at'])>now() else 'Staff sale now open')
    context=dict(sale=sale,recipient=user,title=title,shop_url=public_url,admin_notice=kind=='admins')
    message=EmailMessage();message['From']=sender;message['To']=user['email'];message['Subject']='CBL Staff Shop · '+title+' · '+sale['name']
    message.set_content(render_template('sale_email.txt',**context));message.add_alternative(render_template('sale_email.html',**context),subtype='html')
    send_message(message)

def process_next(app):
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE');row=db.execute("SELECT id,kind,payload FROM notification_jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
        if not row:return False
        job_id,kind,raw=row;db.execute("UPDATE notification_jobs SET status='processing',updated_at=? WHERE id=?",(now().isoformat(),job_id))
    if kind=='order_document':
        from .order_documents import process_document_job
        process_document_job(app,job_id,json.loads(raw))
        return True
    if kind=='sales_order_items':
        from .sales_order_email import process_job
        process_job(app,job_id,json.loads(raw))
        return True
    payload=json.loads(raw);sale=payload['sale'];bamboo=app.extensions['bamboohr'];result=dict(sent=0,failed=0,excluded=0,total=None);recipients=[]
    def save(status):
        with connect(app.config['DB']) as db:db.execute('UPDATE notification_jobs SET status=?,updated_at=?,result=? WHERE id=?',(status,now().isoformat(),json.dumps(result),job_id))
    try:
        if kind=='pickup':
            with connect(app.config['DB']) as db:r=db.execute('SELECT payload FROM sales WHERE id=?',(sale['id'],)).fetchone()
            current=json.loads(r[0]) if r else None
            if not current or current!=sale:
                result['error_code']='SALE_CHANGED_AFTER_SHARE';save('skipped');return True
            from .pickup_responses import pickup_recipients
            recipients,unreachable=pickup_recipients(app,sale);result['failed']+=unreachable
        elif kind=='employees':
            with connect(app.config['DB']) as db:current=db.execute('SELECT payload FROM sales WHERE id=?',(sale['id'],)).fetchone()
            if not current:
                result['error_code']='SALE_UNAVAILABLE';save('skipped');return True
            latest=json.loads(current[0])
            if not latest['enabled'] or datetime.fromisoformat(latest['closes_at'])<=now():
                result['error_code']='SALE_NO_LONGER_SHAREABLE';save('skipped');return True
            if latest!=sale:
                result['error_code']='SALE_CHANGED_AFTER_SHARE';save('skipped');return True
            opening=datetime.fromisoformat(sale['opens_at']).astimezone(ZoneInfo('America/Jamaica')).date();eligibility_date=max(now().date(),opening)
            for user in bamboo.eligible_users():
                try:check_tenure(user,sale,eligibility_date)
                except ValueError:result['excluded']+=1;continue
                recipients.append(user)
        else:
            prefix='bamboo:'+os.getenv('BAMBOOHR_COMPANY_DOMAIN','')+':'
            with connect(app.config['DB']) as db:
                rows=db.execute("SELECT value FROM settings WHERE key IN ('admins','owners')").fetchall()
                current_admins={subject for row in rows for subject in json.loads(row[0])}
                blocked={r[0] for r in db.execute('SELECT subject FROM access_blocks WHERE blocked=1')}
            for subject in payload.get('admin_subjects',[]):
                if subject not in current_admins or subject in blocked:result['excluded']+=1;continue
                try:
                    if not subject.startswith(prefix):raise ValueError('Admin identity cannot be resolved.')
                    user=bamboo.employee(subject[len(prefix):])
                    if user['sub']!=subject:raise ValueError('Admin identity mismatch.')
                    recipients.append(user)
                except Exception:result['failed']+=1
        unique={u['email'].strip().lower():u for u in recipients if u.get('email')}
        result['total']=len(unique)+result['failed'];save('processing')
        if not unique:
            if not result['failed']:result['error_code']='NO_ELIGIBLE_RECIPIENTS'
            save('failed' if result['failed'] else 'skipped');return True
        for user in unique.values():
            # If a queued share becomes disabled/closed while sending, stop the rest.
            if kind in ['employees','pickup']:
                with connect(app.config['DB']) as db:r=db.execute('SELECT payload FROM sales WHERE id=?',(sale['id'],)).fetchone()
                current=json.loads(r[0]) if r else None
                if not current or current!=sale or (kind=='employees' and (not current['enabled'] or datetime.fromisoformat(current['closes_at'])<=now())):
                    result['error_code']='SALE_CHANGED_DURING_SEND';result['not_attempted']=max(0,(result['total'] or 0)-result['sent']-result['failed']);save('partial' if result['sent'] else 'skipped');return True
            with connect(app.config['DB']) as db:
                db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,?)',(job_id,user['sub'],user['email'],'sending',None,now().isoformat()))
            status='sent';failure=None
            try:
                with app.app_context():
                    if kind=='pickup':
                        from .pickup_responses import send_pickup_email
                        outcome=app.config.get('PICKUP_EMAIL_SENDER',send_pickup_email)(app,user,sale,kind,payload.get('shop_url',''))
                    else:outcome=app.config.get('SALE_EMAIL_SENDER',send_sale_email)(app,user,sale,kind,payload.get('shop_url',''))
                if kind=='pickup' and outcome is False:status='skipped';result['excluded']+=1
                else:result['sent']+=1
            except Exception as error:
                status='failed';failure=error_code(error,'smtp');result['failed']+=1;result['error_code']=failure
                app.logger.warning('Sale notification delivery failed [%s]; job %s.',failure,job_id)
            with connect(app.config['DB']) as db:db.execute('UPDATE notification_deliveries SET status=?,error_code=?,updated_at=? WHERE job_id=? AND recipient_key=?',(status,failure,now().isoformat(),job_id,user['sub']))
            save('processing')
            interval=0 if app.config.get('TESTING') else max(0,float(os.getenv('SALE_EMAIL_SEND_INTERVAL_SECONDS','1')))
            if interval:time.sleep(interval)
        save('partial' if result['failed'] and result['sent'] else 'failed' if result['failed'] else 'completed' if result['sent'] else 'skipped')
    except Exception:
        result['error_code']='RECIPIENT_LOOKUP_OR_WORKER_FAILED';save('partial' if result['sent'] else 'failed')
        app.logger.warning('Sale notification job failed; job %s. No automatic resend.',job_id)
    return True

def start_worker(app):
    if app.config.get('TESTING') or app.config.get('DEMO') or os.getenv('NOTIFICATION_WORKER_ENABLED','true').lower()!='true':return
    def run():
        while True:
            activity=app.extensions['database_activity']
            worked=False;delay=3
            if activity.enter():
                try:worked=process_next(app)
                except Exception as error:
                    code=worker_error_code(error);delay=300 if code=='DATABASE_MYSQL_1226' else 3
                    app.logger.warning('Notification worker unavailable [%s]; retrying in %s seconds.',code,delay)
                finally:activity.leave()
            time.sleep(.25 if worked else delay)
    threading.Thread(target=run,name='cbl-sale-email-worker',daemon=True).start()
