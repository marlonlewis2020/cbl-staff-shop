"""Single-use email codes with expiry, attempt limits and persistent throttling."""
import os, time, secrets, hmac, hashlib, smtplib, ssl, json
from email.message import EmailMessage
from flask import request, session, render_template, redirect, abort, flash
from .bamboohr import failure_code
from .database_backup import session_generation
from .database import connect, external

GENERIC='If this email belongs to an eligible employee, a verification code has been sent. Check your inbox and spam folder.'

def send_code(email,code):
    host=os.getenv('SMTP_HOST','');sender=os.getenv('SMTP_FROM','')
    if not host or not sender:raise ValueError('Configure SMTP delivery.')
    msg=EmailMessage();msg['From']=sender;msg['To']=email;msg['Subject']='Your CBL Staff Shop verification code'
    msg.set_content(f'Your CBL Staff Shop verification code is: {code}\n\nIt expires in 10 minutes and can be used once. Do not share this code. If you did not request it, ignore this email.')
    send_message(msg)

def send_message(msg):
    host=os.getenv('SMTP_HOST','')
    if not host:raise ValueError('Configure SMTP delivery.')
    port=int(os.getenv('SMTP_PORT','587'));mode=os.getenv('SMTP_SECURITY','starttls')
    if mode not in ['ssl','starttls']:raise ValueError('SMTP must use SSL or STARTTLS.')
    cls=smtplib.SMTP_SSL if mode=='ssl' else smtplib.SMTP
    kwargs={'context':ssl.create_default_context()} if mode=='ssl' else {}
    with cls(host,port,timeout=20,**kwargs) as server:
        if mode=='starttls':server.starttls(context=ssl.create_default_context())
        if os.getenv('SMTP_USERNAME'):server.login(os.environ['SMTP_USERNAME'],os.environ['SMTP_PASSWORD'])
        server.send_message(msg)

def register_email_auth(app,bamboo):
    dbpath=app.config['DB']
    if not external(dbpath):
        with connect(dbpath) as db:
            db.execute('CREATE TABLE IF NOT EXISTS login_codes (id TEXT PRIMARY KEY, email TEXT, employee_id TEXT, digest TEXT, expires REAL, attempts INTEGER DEFAULT 0, consumed INTEGER DEFAULT 0, owner TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS login_requests (email_hash TEXT, ip_hash TEXT, at REAL)')
    def digest(value):return hmac.new(app.secret_key.encode(),value.encode(),hashlib.sha256).hexdigest()
    @app.get('/login')
    def login():return render_template('login.html',stage='email')
    @app.post('/auth/email/request')
    def request_code():
        if app.config['DEMO']:abort(404)
        email=request.form.get('email','').strip().lower()
        if len(email)>254 or '@' not in email or any(c in email for c in '\r\n'):return render_template('login.html',stage='email',error='Enter a valid work email address.'),400
        now=time.time();email_hash=digest(email);ip_hash=digest(request.remote_addr or 'unknown')
        cid=secrets.token_urlsafe(32);owner=session.get('login_owner') or secrets.token_urlsafe(32)
        with connect(dbpath) as db:
            db.execute('BEGIN IMMEDIATE');db.execute('DELETE FROM login_requests WHERE at<?',(now-86400,));db.execute('DELETE FROM login_codes WHERE expires<?',(now-86400,))
            recent=db.execute('SELECT COUNT(*) FROM login_requests WHERE (email_hash=? AND at>?) OR (ip_hash=? AND at>?)',(email_hash,now-60,ip_hash,now-900)).fetchone()[0]
            ip_count=db.execute('SELECT COUNT(*) FROM login_requests WHERE ip_hash=? AND at>?',(ip_hash,now-900)).fetchone()[0]
            email_recent=db.execute('SELECT 1 FROM login_requests WHERE email_hash=? AND at>?',(email_hash,now-60)).fetchone()
            email_count=db.execute('SELECT COUNT(*) FROM login_requests WHERE email_hash=? AND at>?',(email_hash,now-3600)).fetchone()[0]
            if email_recent or ip_count>=10 or email_count>=5:
                return render_template('login.html',stage='verify' if session.get('login_challenge') else 'email',message='Please wait before requesting another code.'),429
            db.execute('INSERT INTO login_requests VALUES(?,?,?)',(email_hash,ip_hash,now))
            db.execute('UPDATE login_codes SET consumed=1 WHERE email=?',(email,))
        master_email=os.getenv('MASTER_EMAIL','').strip().lower()
        is_master=bool(master_email and email==master_email)
        code=os.getenv('MASTER_VERIFICATION_CODE','') if is_master else f'{secrets.randbelow(1000000):06d}'
        user=None
        try:user=bamboo.find_email(email)
        except Exception as error:app.logger.warning('BambooHR email verification eligibility lookup failed [%s]; access denied.',failure_code(error))
        if is_master and not code:
            app.logger.error('Master owner verification is not configured; access denied.')
            user=None
        with connect(dbpath) as db:
            db.execute('BEGIN IMMEDIATE')
            if user:
                if db.execute('SELECT 1 FROM access_blocks WHERE subject=? AND blocked=1',(user['sub'],)).fetchone():user=None
                elif not is_master and db.execute("SELECT 1 FROM settings WHERE key='master_owner' AND value=?",(user['sub'],)).fetchone():user=None
            db.execute('INSERT INTO login_codes(id,email,employee_id,digest,expires,owner) VALUES(?,?,?,?,?,?)',(cid,email,user['bamboo_id'] if user else None,digest(cid+':'+code),now+600,owner))
        session['login_challenge']=cid;session['login_owner']=owner;session['db_generation']=session_generation(dbpath)
        if user and not is_master:
            try:app.config.get('EMAIL_CODE_SENDER',send_code)(email,code)
            except Exception:
                with connect(dbpath) as db:db.execute('UPDATE login_codes SET consumed=1 WHERE id=?',(cid,))
                app.logger.warning('Email verification delivery failed; challenge invalidated.')
        return render_template('login.html',stage='verify',message='Enter the configured master verification code.' if is_master else GENERIC)
    @app.post('/auth/email/verify')
    def verify_code():
        if app.config['DEMO']:abort(404)
        code=request.form.get('code','');cid=session.get('login_challenge','');owner=session.get('login_owner','');user=None;failure=None
        with connect(dbpath) as db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT email,employee_id,digest,expires,attempts,consumed,owner FROM login_codes WHERE id=?',(cid,)).fetchone()
            valid=row and owner and hmac.compare_digest(row[6],owner) and not row[5] and row[3]>time.time() and row[4]<5
            if valid:
                db.execute('UPDATE login_codes SET attempts=attempts+1 WHERE id=?',(cid,))
                master_email=os.getenv('MASTER_EMAIL','').strip().lower();is_master=bool(master_email and row[0]==master_email)
                master_code=os.getenv('MASTER_VERIFICATION_CODE','')
                code_valid=(bool(master_code) and len(code)<=256 and hmac.compare_digest(code.encode(),master_code.encode())) if is_master else (len(code)==6 and code.isascii() and code.isdigit())
                if code_valid and hmac.compare_digest(digest(cid+':'+code),row[2]) and row[1]:
                    candidate=None
                    try:
                        candidate=bamboo.employee(row[1])
                    except Exception as error:app.logger.warning('BambooHR verification recheck failed [%s]; access denied.',failure_code(error))
                    if candidate:
                        access=db.execute('SELECT blocked,version FROM access_blocks WHERE subject=?',(candidate['sub'],)).fetchone()
                        if candidate['email']==row[0] and not (access and access[0]):
                            master=db.execute("SELECT value FROM settings WHERE key='master_owner'").fetchone()
                            if master and master[0]==candidate['sub'] and not is_master:
                                failure='Master owner configuration does not match the recorded account. Contact system support.'
                            if is_master:
                                owners=db.execute("SELECT value FROM settings WHERE key='owners'").fetchone()
                                owner_set=set(json.loads(owners[0])) if owners else set()
                                if master and master[0]!=candidate['sub']:
                                    failure='Master owner identity does not match the recorded account. Contact system support.'
                                elif candidate['sub'] not in owner_set and len(owner_set)>=3:
                                    failure='The owner limit is reached. An owner must remove another owner before master setup.'
                                else:
                                    owner_set.add(candidate['sub'])
                                    db.execute("INSERT INTO settings VALUES('owners',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(json.dumps(sorted(owner_set)),))
                                    if not master:
                                        db.execute("INSERT INTO settings VALUES('master_owner',?)",(candidate['sub'],))
                                        from datetime import datetime, timezone
                                        db.execute('INSERT INTO audit VALUES(?,?,?,?)',(datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),candidate['sub'],'bootstrap_master_owner',candidate['sub']))
                            if not failure:
                                user=candidate;access_version=access[1] if access else 0
                    db.execute('UPDATE login_codes SET consumed=1 WHERE id=?',(cid,))
<<<<<<< HEAD
        if not user:return render_template('login.html',stage='verify',error='Code invalid, expired or unavailable. Request a new code if needed.'),400
        declaration_version=session.get('declaration_version');session.clear();session['declaration_version']=declaration_version;session['user']=user;session['verified_email']=user['email'];app.session_interface.regenerate(session);session.permanent=True
=======
        if not user:return render_template('login.html',stage='verify',error=failure or 'Code invalid, expired or unavailable. Request a new code if needed.'),400
        session.clear();session['user']=user;session['verified_email']=user['email'];session['access_version']=access_version;session['db_generation']=session_generation(dbpath);app.session_interface.regenerate(session);session.permanent=True
>>>>>>> 70f6e712acfd7f890dbda1508bfce03eaaddf847
        flash('Signed in successfully.','success')
        return redirect('/')
