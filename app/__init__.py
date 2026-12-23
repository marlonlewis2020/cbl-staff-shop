import os, json, secrets, uuid, hashlib, re
from itsdangerous import URLSafeTimedSerializer, BadSignature
from pathlib import Path
from datetime import timedelta, date, datetime
from functools import wraps
from urllib.parse import urlsplit, urlencode
from flask import Flask, session, request, jsonify, render_template, redirect, abort, send_file, flash, url_for, has_request_context
from flask_wtf.csrf import CSRFProtect
from flask_session import Session
from cachelib import FileSystemCache
from dotenv import load_dotenv
from .domain import LOCATIONS, SALE_CATEGORIES, now, quote, schedule, check_tenure, payment_terms, product_selection, product_in_sale, product_category, pack_prices, requires_validation
from .database import connect, database_path, initialize_postgres, initialize_mysql, postgres, mysql, external
from .order_workflow import operational, counts_toward_limit, initialize_order, pickup_response, save_order, approve_saved_order, delete_saved_order, require_version, reason_from
ROOT=Path(__file__).resolve().parent.parent
DECLARATION_VERSION='2026-12-order-approval-2'
DECLARATION_POINTS=('employee','limits','payment','disclaimer')

def create_app(test_config=None):
    load_dotenv(ROOT/'.env')
    app=Flask(__name__); demo=os.getenv('APP_MODE','demo')=='demo'
    secret=os.getenv('SECRET_KEY')
    if not demo and (not secret or len(secret)<32): raise RuntimeError('Set SECRET_KEY to 32+ random characters.')
    app.config.update(SECRET_KEY=secret or secrets.token_hex(32),DEMO=demo,SESSION_TYPE='cachelib',SESSION_CACHE_DIR=str(ROOT/'instance/sessions'),SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=os.getenv('SESSION_COOKIE_SECURE')=='true',PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),DB=database_path(os.getenv('DATABASE_PATH','instance/orders.sqlite'),ROOT))
    if test_config:app.config.update(test_config)
    app.config.setdefault('CHANGE_REQUESTS_PATH',os.getenv('CHANGE_REQUESTS_PATH') or str((ROOT/'instance' if external(app.config['DB']) else Path(app.config['DB']).parent)/'change_requests.json'))
    app.config['SESSION_CACHELIB']=FileSystemCache(app.config['SESSION_CACHE_DIR'],threshold=500,mode=0o600)
    if postgres(app.config['DB']):initialize_postgres(app.config['DB'])
    elif mysql(app.config['DB']):initialize_mysql(app.config['DB'])
    else:Path(app.config['DB']).parent.mkdir(parents=True,exist_ok=True)
    from .database_backup import register as register_database_backup, session_generation
    register_database_backup(app,lambda:admin())
    @app.before_request
    def limit_product_upload():
        if request.path=='/admin/products/import':
            from .product_spreadsheet import MAX_FILE_BYTES
            request.max_content_length=MAX_FILE_BYTES+1024*1024
    @app.before_request
    def require_protected_session():
        path=request.path
        protected=(path=='/admin' or path.startswith(('/admin/','/api/','/orders/')) or path in ('/my-orders','/auth/microsoft/callback','/logout'))
        if (session.get('user') or session.get('login_challenge')) and session.get('db_generation')!=session_generation(app.config['DB']):
            session.clear()
            if not protected:
                flash('Your session has ended. Please sign in again.','warning')
                return redirect('/')
        if request.endpoint and protected and not session.get('user'):
            message='Your session has ended. Please sign in again.'
            if request.is_json or path.startswith('/api/') or request.headers.get('X-Requested-With')=='XMLHttpRequest':
                return jsonify(error=message,error_code='SESSION_EXPIRED'),401
            flash(message,'warning')
            return redirect('/')
    Session(app); CSRFProtect(app)
    if not external(app.config['DB']):
        with connect(app.config['DB']) as db:
            db.execute('CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, employee TEXT, campaign TEXT, total INTEGER, payload TEXT, sync_status TEXT DEFAULT "pending", UNIQUE(employee,campaign,id))')
            db.execute('CREATE TABLE IF NOT EXISTS sales (id TEXT PRIMARY KEY, payload TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS products (sku TEXT PRIMARY KEY, payload TEXT, deleted INTEGER DEFAULT 0)')
            db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS audit (at TEXT, actor TEXT, action TEXT, detail TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS access_blocks (subject TEXT PRIMARY KEY, blocked INTEGER NOT NULL, version INTEGER NOT NULL)')
    with connect(app.config['DB']) as db:
        db.begin_write()
        if not db.execute("SELECT 1 FROM settings WHERE key='catalog_seeded'").fetchone():
            for x in json.loads((ROOT/'data/catalog.json').read_text()):db.execute('INSERT INTO products(sku,payload) VALUES(?,?)',(x['sku'],json.dumps(x)))
            db.execute("INSERT INTO settings VALUES('catalog_seeded','true')")
    from .bamboohr import BambooHR
    bamboo=BambooHR();app.extensions['bamboohr']=bamboo
    from .email_auth import register_email_auth
    register_email_auth(app,bamboo)
    from . import sale_notifications
    sale_notifications.initialize(app)
    signer=URLSafeTimedSerializer(app.config['SECRET_KEY'],salt='purchase-review')
    def review_digest(lines,sale,terms):return hashlib.sha256(json.dumps(dict(lines=lines,sale=sale,terms=terms),sort_keys=True).encode()).hexdigest()
    def all_sales():
        with connect(app.config['DB']) as db:return [json.loads(r[0]) for r in db.execute('SELECT payload FROM sales')]
    def sale_for(sale_id):
        sale=next((x for x in all_sales() if x['id']==sale_id),None)
        if not sale:raise ValueError('Select a valid sale.')
        if not sale['enabled'] or not datetime.fromisoformat(sale['opens_at']) <= now() < datetime.fromisoformat(sale['closes_at']):raise ValueError('This sale is not currently open.')
        return sale
    def sale_catalog(sale):
        items=current_catalog()
        return {sku:item for sku,item in items.items() if product_in_sale(item,sale)}
    def validate_sale_limits(db,user,sale,lines,total):
        previous=[json.loads(r[0]) for r in db.execute('SELECT payload FROM orders WHERE employee=? AND campaign=?',(user['sub'],sale['id']))]
        previous=[o for o in previous if counts_toward_limit(o)]
        if sale.get('order_policy','multiple')=='one' and previous:raise ValueError('This sale allows one order per employee. An existing order already uses your allowance.')
        used=sum(o['total_cents'] for o in previous)
        if sale['max_spend_cents'] and total+used>sale['max_spend_cents']:raise ValueError('Your spending limit for this sale would be exceeded.')
        combined=[l for order in previous for l in order['lines']]+lines
        if sale['max_distinct_products'] and len({l['sku'] for l in combined})>sale['max_distinct_products']:raise ValueError('Distinct-product limit for this sale would be exceeded.')
        if sale['max_total_quantity'] and sum(l['quantity'] for l in combined)>sale['max_total_quantity']:raise ValueError('Total quantity limit for this sale would be exceeded.')
        for line in lines:
            if sale['allowed_skus'] and line['sku'] not in sale['allowed_skus']:raise ValueError('A selected product is not included in this sale.')
        for sku,limits in sale['product_limits'].items():
            matching=[l for l in combined if l['sku']==sku]
            if limits.get('max_quantity') and sum(l['quantity'] for l in matching)>limits['max_quantity']:raise ValueError('Product quantity limit exceeded for '+sku)
            if limits.get('max_cost_cents') and sum(l['total_cents'] for l in matching)>limits['max_cost_cents']:raise ValueError('Product spending limit exceeded for '+sku)
    def current_catalog():
        with connect(app.config['DB']) as db:
            products=[json.loads(r[0]) for r in db.execute('SELECT payload FROM products WHERE deleted=0')]
        return {p['sku']:dict(p,category=product_category(p),prices=pack_prices(p['prices'])) for p in products}
    def role_list(key):
        with connect(app.config['DB']) as db:
            r=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            return json.loads(r[0]) if r else []
    def owners():return role_list('owners')
    def admins():return list(set(role_list('admins')) | set(owners()))
    @app.context_processor
    def navigation_context():
        user=session.get('user') if has_request_context() else None
        return dict(navigation_is_admin=bool(user and user.get('sub') in admins()))
    def roster():
        if demo:return [dict(sub='DEMO',name='Alex Morgan',employee_id='DEMO-1042',email='alex@example.com',location='Head Office',active=True,permanent=True)]
        return bamboo.admin_candidates()
    def employee():
        user=session.get('user')
        if not user:abort(401)
        with connect(app.config['DB']) as db:
            access=db.execute('SELECT blocked,version FROM access_blocks WHERE subject=?',(user['sub'],)).fetchone()
        if access and (access[0] or access[1]!=session.get('access_version',0)):
            session.clear();abort(403,description='Your session is no longer authorized. Sign in again or contact an administrator.')
        if not demo:
            try:
                user=bamboo.employee(user.get('bamboo_id',''))
            except (ValueError,KeyError):abort(403)
            except Exception:abort(503,description='Employee verification is temporarily unavailable. Try again later.')
            if user['sub']!=session['user']['sub'] or user['email']!=session.get('verified_email'):abort(403)
        return user
    def admin():
        u=employee()
        if u['sub'] not in admins():abort(403)
        return u
    def build_order_payload(u,sale,lines,total,terms,location,key):
        if not demo:
            from .bamboohr import BambooHRRequestError, failure_code
            try:department=bamboo.department(u['bamboo_id'])
            except BambooHRRequestError as error:
                app.logger.warning('Order department lookup failed [%s]; department recorded as unknown.',failure_code(error))
                department=None
            if not department:app.logger.warning('Order department unavailable; department recorded as unknown.')
            u=dict(u,department=department)
        return dict(id=key,invoice_number='CBL-'+key.upper(),employee=u,department_lookup_unavailable=not demo and not bool(u.get('department')),order_date=now().isoformat(),location=location,sale_id=sale['id'],sale_name=sale['name'],pickup_date=sale['pickup_date'] or 'To be confirmed',lines=lines,subtotal_cents=total,total_cents=total,payments=terms['schedule'],payment_method=terms['method'],payment_terms=terms,payment_status='Awaiting COD payment' if terms['method']=='cod' else 'Awaiting payroll recovery',eligibility_snapshot=dict(minimum_tenure_months=sale.get('minimum_tenure_months',0),hire_date=u.get('hire_date')),authorization=terms['authorization'],authorization_timestamp=now().isoformat(),employee_signature=u['name'],signature_method='Authenticated checkbox authorization',pc_officer='',customer_service_representative='',sales_order_number='',invoice_email_status='demo_not_sent' if demo else 'pending',order_status='Submitted - awaiting approval',payroll_status='Not applicable - COD' if terms['method']=='cod' else 'Not submitted',demo=demo)
    from .change_requests import register as register_change_requests
    register_change_requests(app,admin,owners)
    from werkzeug.exceptions import HTTPException
    @app.errorhandler(HTTPException)
    def http_failure(error):
        if request.path.startswith('/.well-known/') or request.path.startswith('/static/'):return error
        if request.is_json or request.path.startswith('/api/') or request.path=='/admin/products/import':return jsonify(error=error.description),error.code
        return render_template('error.html',error=error),error.code
    @app.errorhandler(500)
    def unexpected_failure(error):
        if request.is_json or request.path.startswith('/api/') or request.path=='/admin/products/import':return jsonify(error='The server could not complete this action. Check its status before retrying.'),500
        return render_template('error.html',error=error),500
    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        # response.headers['Referrer-Policy']='no-referrer'
        return response
    def declaration_destination(value):
        if not value or not value.startswith('/') or value.startswith('//') or '\\' in value or any(ord(c)<32 for c in value):return '/'
        parsed=urlsplit(value)
        return value if not parsed.scheme and not parsed.netloc else '/'
    @app.before_request
    def require_declaration():
        if request.endpoint in ('static','declaration') or request.path.startswith('/.well-known/'):return
        if session.get('declaration_version')==DECLARATION_VERSION:return
        if request.method in ('GET','HEAD') and not request.path.startswith('/api/'):
            destination=request.full_path if request.query_string else request.path
            return redirect('/declaration?'+urlencode({'next':destination}))
        if request.is_json or request.path.startswith('/api/'):return jsonify(error='Read and acknowledge the employee declaration before accessing the shop.'),403
        abort(403,description='Read and acknowledge the employee declaration before accessing the shop.')
    @app.route('/declaration',methods=['GET','POST'])
    def declaration():
        destination=declaration_destination(request.values.get('next','/'))
        if request.method=='POST':
            if not all(request.form.get(point)=='yes' for point in DECLARATION_POINTS):
                return render_template('declaration.html',destination=destination,error='Please acknowledge each point to continue.'),400
            session['declaration_version']=DECLARATION_VERSION
            return redirect(destination)
        if session.get('declaration_version')==DECLARATION_VERSION:return redirect(destination)
        return render_template('declaration.html',destination=destination)
    @app.get('/')
    def home():
        if session.get('user'):employee()
        return render_template('shop.html',demo=demo,user=session.get('user'),locations=LOCATIONS,configured=bool(admins()),owner_setup_needed=not owners(),is_admin=session.get('user',{}).get('sub') in admins())
    @app.get('/my-orders')
    def my_orders():
        u=employee()
        from .order_requests import list_requests
        return render_template('my_orders.html',order_requests=list_requests(app,u['sub']))
    @app.post('/auth/demo')
    def demo_login():
        if not demo:abort(404)
        declaration_version=session.get('declaration_version');session.clear();session['declaration_version']=declaration_version;session['user']={'sub':'DEMO','employee_id':'DEMO-1042','name':'Alex Morgan','location':'Head Office','active':True,'permanent':True};session['db_generation']=session_generation(app.config['DB']);session.permanent=True
        flash('Demo session opened.','success')
        return redirect('/')
    @app.post('/logout')
    def logout():
        session.clear();flash('Signed out successfully.','success');return redirect('/')
    @app.get('/api/catalog')
    def get_catalog():
        u=employee();sale_id=request.args.get('sale_id','')
        if not sale_id:
            # Administrative catalogue access is independent of the employee shop.
            return jsonify(list(current_catalog().values()) if u['sub'] in admins() else [])
        try:
            sale=sale_for(sale_id);check_tenure(u,sale,now().date())
            return jsonify(list(sale_catalog(sale).values()))
        except (ValueError,TypeError,AttributeError) as e:return jsonify(error=str(e)),400
    @app.get('/api/sales')
    def sales_list():
        employee()
        return jsonify([dict(x,is_open=x['enabled'] and datetime.fromisoformat(x['opens_at'])<=now()<datetime.fromisoformat(x['closes_at'])) for x in all_sales()])
    @app.post('/api/quote')
    def get_quote():
        u=employee()
        try:
            data=request.get_json() or {}
            sale=sale_for(data.get('sale_id'))
            check_tenure(u,sale,now().date())
            lines,total=quote(data.get('items'),sale_catalog(sale))
            terms=payment_terms(sale,data.get('payment_method'),total,u['name'])
            with connect(app.config['DB']) as db:validate_sale_limits(db,u,sale,lines,total)
            return jsonify(quote_token=signer.dumps(review_digest(lines,sale,terms)),lines=lines,total_cents=total,payment_method=terms['method'],payment_label=terms['label'],authorization=terms['authorization'],schedule=terms['schedule'])
        except (ValueError,TypeError,AttributeError) as e:return jsonify(error=str(e)),400
    @app.post('/api/orders')
    def order():
        u=employee(); data=request.get_json() or {}
        if not admins():return jsonify(error='The configured master owner must sign in before ordering.'),409
        try:
            sale=sale_for(data.get('sale_id'))
            check_tenure(u,sale,now().date())
            lines,total=quote(data.get('items'),sale_catalog(sale))
            terms=payment_terms(sale,data.get('payment_method'),total,u['name'])
            try: reviewed=signer.loads(data.get('quote_token',''),max_age=1800)
            except BadSignature:raise ValueError('Review the order again before submitting.')
            if reviewed!=review_digest(lines,sale,terms):raise ValueError('Sale or prices changed. Review and authorize again.')
            if data.get('authorize') is not True:raise ValueError('Acceptance of the displayed payment terms is required.')
            if data.get('location') not in LOCATIONS:raise ValueError('Select a valid distribution centre.')
            if data['location'] in sale.get('disabled_locations',[]):raise ValueError('This collection location is unavailable for this sale. Choose another location.')
            key=data.get('request_id')
            if not isinstance(key,str) or len(key)!=36:raise ValueError('Missing submission reference.')
            uuid.UUID(key)
            if not demo:
                if os.getenv('LIVE_ORDERS_ENABLED')!='true':raise ValueError('Live ordering has not been enabled.')
            if data.get('quoted_total_cents')!=total:raise ValueError('Prices changed. Review the updated total and authorize again.')
            payload=build_order_payload(u,sale,lines,total,terms,data['location'],key)
            with connect(app.config['DB']) as db:
                db.execute('BEGIN IMMEDIATE')
                old=db.execute('SELECT employee,payload FROM orders WHERE id=?',(key,)).fetchone()
                if old:
                    if old[0]!=u['sub']:abort(403)
                    return jsonify(json.loads(old[1]))
                current=db.execute('SELECT payload FROM sales WHERE id=?',(sale['id'],)).fetchone()
                if not current or json.loads(current[0])!=sale:raise ValueError('Sale or prices changed. Review and authorize again.')
                validate_sale_limits(db,u,sale,lines,total)
                initialize_order(payload)
                from .order_documents import issue_document
                issue_document(db,payload,'proforma',u['sub'],'Awaiting warehouse review and stock confirmation.')
                db.execute('INSERT INTO orders(id,employee,campaign,total,payload,sync_status) VALUES(?,?,?,?,?,?)',(key,u['sub'],sale['id'],total,json.dumps(payload),'demo' if demo else 'pending'))
            return jsonify(payload),201
        except (ValueError,TypeError,AttributeError) as e:return jsonify(error=str(e)),400
    @app.get('/api/orders')
    def orders():
        u=employee()
        with connect(app.config['DB']) as db:items=[json.loads(r[0]) for r in db.execute('SELECT payload FROM orders WHERE employee=? ORDER BY rowid DESC',(u['sub'],))]
        return jsonify([o for o in items if request.args.get('view')=='all' or not o.get('deleted_at')])
    def accessible_order(order_id):
        u=employee()
        with connect(app.config['DB']) as db:r=db.execute('SELECT employee,payload FROM orders WHERE id=?',(order_id,)).fetchone()
        if not r or (r[0]!=u['sub'] and u['sub'] not in admins()):abort(404)
        return u,json.loads(r[1])
    @app.get('/orders/<order_id>/invoice')
    def invoice(order_id):
        u,o=accessible_order(order_id)
        from .order_documents import document_order
        try:document=document_order(o,request.args.get('document_id'))
        except ValueError:abort(404)
        return render_template('invoice.html',order=document,document_history=o.get('documents',[]))
    @app.get('/orders/<order_id>/invoice.pdf')
    def invoice_download(order_id):
        u,o=accessible_order(order_id)
        from .order_documents import document_order
        try:o=document_order(o,request.args.get('document_id'))
        except ValueError:abort(404)
        from .invoice_pdf import invoice_pdf
        return send_file(invoice_pdf(o),as_attachment=True,download_name=o.get('document_number',o.get('invoice_number','CBL-'+o['id'].upper()))+'.pdf',mimetype='application/pdf')
    @app.post('/api/orders/<order_id>/invoice-email')
    def invoice_email(order_id):
        u,o=accessible_order(order_id)
        if demo:return jsonify(error='Email delivery is disabled in demo mode.'),409
        if o.get('workflow_version'):
            from .order_documents import enqueue_document
            with connect(app.config['DB']) as db:
                db.begin_write()
                o=json.loads(db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()[0])
                data=request.get_json() or {}
                try:enqueue_document(db,o,data.get('document_id') or o['current_document_id'],u['sub'])
                except ValueError as error:return jsonify(error=str(error)),409
                db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(o),order_id))
            return jsonify(status='queued'),202
        from .invoice_email import deliver_invoice
        try:o=deliver_invoice(app,order_id)
        except ValueError as e:return jsonify(error=str(e)),429
        if o.get('invoice_email_status')!='sent':
            from .invoice_email import INVOICE_ERROR_HINTS
            code=o.get('invoice_email_error_code') or 'INVOICE_EMAIL_FAILED'
            return jsonify(error=INVOICE_ERROR_HINTS.get(code,'Invoice email could not be delivered. The order is saved.'),error_code=code,status=o.get('invoice_email_status')),502
        return jsonify(status='sent')
    @app.post('/api/orders/<order_id>/delete')
    def delete_order(order_id):
        u,existing=accessible_order(order_id);data=request.get_json() or {};reason=data.get('reason','')
        if not isinstance(reason,str) or len(reason)>500:return jsonify(error='Deletion reason must be 500 characters or fewer.'),400
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload,sync_status FROM orders WHERE id=?',(order_id,)).fetchone();o=json.loads(r[0])
            if o.get('deleted_at'):return jsonify(o)
            delete_saved_order(db,o,r[1],u['sub'],reason.strip())
        return jsonify(o)
    @app.post('/api/orders/<order_id>/pickup')
    def report_pickup(order_id):
        u=employee()
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT employee,payload FROM orders WHERE id=?',(order_id,)).fetchone()
            if not r or r[0]!=u['sub']:abort(404)
            o=json.loads(r[1])
            if o.get('deleted_at'):return jsonify(error='This order has been deleted.'),409
            if not operational(o):return jsonify(error='This order is awaiting administrator approval or validation.'),409
            if o.get('workflow_version') or (request.get_json() or {}).get('answer'):
                data=request.get_json() or {}
                if o.get('workflow_version'):require_version(o,data)
                pickup_response(o,data.get('answer'),data.get('missing',[]),u['sub'],'app')
                save_order(db,o,u['sub'],'employee_pickup_response',{'answer':data.get('answer')})
                return jsonify(o)
            if not o.get('pickup_reported_at') or o.get('pickup_response_answer')=='no':
                o['pickup_reported_at']=now().isoformat()
                if not o.get('pickup_confirmed_at'):o['order_status']='Employee reported pickup - awaiting verification'
                o['pickup_response_answer']='yes';o['pickup_response_source']='app';o['pickup_response_at']=now().isoformat()
                db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(o),order_id))
                db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'employee_reported_pickup',order_id))
        return jsonify(o)
    def filter_report_orders(orders,default_view='active',*,view=None):
        selected=request.args.get('sale_id','');location=request.args.get('location','');approval=request.args.get('approval','all')
        if approval not in ('all','approved','pending'):abort(400,description='Choose a valid approval filter.')
        if view is None:view=request.args.get('view',default_view)
        orders=[o for o in orders if view=='all' or (bool(o.get('deleted_at')) if view=='deleted' else not o.get('deleted_at'))]
        return [o for o in orders if (not selected or o['sale_id']==selected) and (not location or o['location']==location) and (approval=='all' or o.get('approval_state')==approval or (approval=='approved' and not o.get('workflow_version') and not o.get('approval_state')))]
    def report_data(default_view='active',*,view=None):
        with connect(app.config['DB']) as db:orders=[dict(json.loads(r[0]),sync_status=r[1]) for r in db.execute('SELECT payload,sync_status FROM orders ORDER BY rowid DESC')]
        return filter_report_orders(orders,default_view,view=view)
    @app.get('/admin/dashboard')
    def dashboard():
        admin()
        return redirect(url_for('reports',**{key:request.args[key] for key in ('sale_id','location','view','approval') if key in request.args}))
    @app.get('/admin/export.xlsx')
    def download_sales():
        admin()
        from .reporting import export_orders
        return send_file(export_orders(report_data()),as_attachment=True,download_name='CBL_Sales_and_Pickup_Signoff.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    @app.get('/admin/reports')
    def reports():
        admin()
        from .reporting import sorted_orders
        from .dashboard_metrics import dashboard_metrics
        from .order_requests import list_requests
        from .sales_order_email import queued_orders
        orders=sorted_orders(report_data('all'))
        with connect(app.config['DB']) as db:
            email_row=db.execute("SELECT value FROM settings WHERE key='sales_team_email'").fetchone()
            sales_team_email=email_row[0] if email_row else ''
        sales=sorted(all_sales(),key=lambda sale:(sale['opens_at'],sale['name']),reverse=True)
        selected_sale=request.args.get('sale_id','');selected_location=request.args.get('location','')
        selected_view=request.args.get('view','all');selected_approval=request.args.get('approval','all')
        order_requests=list_requests(app,sale_id=selected_sale,location=selected_location)
        table_requests=[item for item in order_requests
                        if item['status']!='accepted'
                        and ((selected_view=='deleted' and (item['status']=='cancelled' or item['expired']))
                             or (selected_view=='active' and not (item['status']=='cancelled' or item['expired']))
                             or selected_view not in ('active','deleted'))
                        and (selected_approval=='all' or
                             (selected_approval=='pending' and item['status']=='awaiting_employee' and not item['expired']))]
        late_orders=queued_orders(app)
        late_sales={}
        for order in late_orders:
            sale_entry=late_sales.setdefault(order['sale_id'],dict(id=order['sale_id'],name=order['sale_name'],job_status=''))
            if order['sales_team_email_job_status'] in ('queued','processing'):
                sale_entry['job_status']=order['sales_team_email_job_status']
        late_order_sales=list(late_sales.values())
        history_sales=[sale for sale in sales if not selected_sale or sale['id']==selected_sale]
        if selected_location or selected_view not in ('','all') or selected_approval!='all':
            matching_sales={order['sale_id'] for order in orders}
            history_sales=[sale for sale in history_sales if sale['id'] in matching_sales]
        summary=dict(count=len(orders),total_cents=sum(o['total_cents'] for o in orders),reported=sum(bool(o.get('pickup_reported_at')) and o.get('pickup_response_answer')!='no' and not bool(o.get('pickup_confirmed_at')) for o in orders),confirmed=sum(bool(o.get('pickup_confirmed_at')) and not (o.get('collection_disputed_at') and not o.get('collection_dispute_resolved_at')) for o in orders))
        return render_template('reports.html',sales=sales,history_sales=history_sales,orders=orders,summary=summary,metrics=dashboard_metrics(orders,now().date(),selected_location),today=now().date().isoformat(),locations=LOCATIONS,selected_sale=selected_sale,selected_location=selected_location,selected_view=selected_view,selected_approval=selected_approval,requests_by_id={item['id']:item for item in order_requests},table_requests=table_requests,late_orders=late_orders,late_order_sales=late_order_sales,sales_team_email=sales_team_email)
    @app.post('/admin/reports/orders/bulk')
    def bulk_report_orders():
        user=admin();data=request.get_json()
        if not isinstance(data,dict) or data.get('action') not in ('approve','delete'):
            abort(400,description='Choose bulk approval or deletion.')
        entries=data.get('orders')
        if not isinstance(entries,list) or not entries:
            abort(400,description='Select at least one active order.')
        reason=reason_from(data)
        seen=set();selected=[]
        with connect(app.config['DB']) as db:
            db.begin_write()
            for entry in entries:
                if not isinstance(entry,dict) or not isinstance(entry.get('id'),str) or not entry['id'] or entry['id'] in seen:
                    abort(400,description='Select distinct, valid orders.')
                seen.add(entry['id'])
                row=db.execute('SELECT payload,sync_status FROM orders WHERE id=?',(entry['id'],)).fetchone()
                if not row:abort(409,description='A selected order no longer exists. Refresh the reports page.')
                order=json.loads(row[0])
                if order.get('deleted_at') or not filter_report_orders([order],'all'):
                    abort(409,description='A selected order is no longer active within these filters. Refresh the reports page.')
                require_version(order,entry)
                selected.append((order,row[1]))
            for order,sync in selected:
                if data['action']=='approve':
                    if not order.get('workflow_version'):
                        abort(409,description='Legacy orders require individual review before approval.')
                    lines=[dict(line_id=line['line_id'],quantity=line['quantity']) for line in order['lines']]
                    approve_saved_order(db,order,sync,user['sub'],reason,lines)
                else:
                    delete_saved_order(db,order,sync,user['sub'],reason)
        return jsonify(count=len(selected),reconciliation_count=sum(bool(order.get('deletion_requires_reconciliation')) for order,_ in selected))
    @app.get('/admin/reports/orders.xlsx')
    def download_report_orders():
        admin()
        from .reporting import export_orders, sorted_orders
        return send_file(export_orders(sorted_orders(report_data('all')),grouped=True),as_attachment=True,download_name='CBL_All_Orders.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    @app.get('/admin/reports/payments.xlsx')
    def download_report_payments():
        admin()
        from .reporting import export_payment_terms
        return send_file(export_payment_terms(report_data('all')),as_attachment=True,download_name='CBL_Payment_Terms_and_Schedule.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    @app.get('/admin/reports/pickup')
    def pickup_report():
        admin()
        from .reporting import pickup_groups
        return render_template('pickup_report.html',groups=pickup_groups(report_data(view='active')),sales=all_sales(),locations=LOCATIONS,selected_sale=request.args.get('sale_id',''),selected_location=request.args.get('location',''),selected_view=request.args.get('view','all'),selected_approval=request.args.get('approval','all'))
    @app.get('/admin/reports/pickup.xlsx')
    def download_pickup_report():
        admin()
        from .reporting import export_pickup, pickup_groups
        return send_file(export_pickup(pickup_groups(report_data(view='active'))),as_attachment=True,download_name='CBL_Pickup_Items.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    @app.post('/admin/orders/<order_id>')
    def update_order(order_id):
        u=admin();data=request.get_json() or {}
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()
            if not r:abort(404)
            o=json.loads(r[0])
            if o.get('deleted_at'):return jsonify(error='Deleted orders cannot be updated.'),409
            if requires_validation(o):return jsonify(error='Validate this employee-approved order before recording payment or collection.'),409
            if (data.get('cod_payment_received') is True or data.get('confirm_pickup') is True) and not operational(o):
                return jsonify(error='Approve this order before recording payment or collection.'),409
            if data.get('confirm_pickup') is True and any(c['status'] in ('pending','replacement_pending','credit_reconciliation') for c in o.get('discrepancies',[])):
                return jsonify(error='Resolve outstanding pickup discrepancies before confirming collection.'),409
            for key in ['pc_officer','customer_service_representative','sales_order_number']:
                if key in data:
                    if not isinstance(data[key],str) or len(data[key])>200:abort(400)
                    o[key]=data[key]
            if data.get('cod_payment_received') is True:
                if o.get('payment_method')!='cod':return jsonify(error='This order is not a COD order.'),400
                reference=data.get('payment_reference','')
                if not isinstance(reference,str) or not reference.strip() or len(reference)>300:return jsonify(error='Enter a COD payment receipt reference.'),400
                if not o.get('payment_received_at'):
                    o['payment_received_at']=now().isoformat();o['payment_received_by']=u['sub'];o['payment_reference']=reference.strip();o['payment_status']='COD received';o['cod_received_cents']=o['total_cents']
            if data.get('confirm_pickup') is True:
                reference=data.get('collection_signature_reference','').strip()
                if not reference or len(reference)>300:return jsonify(error='Provide the signed pickup sheet reference.'),400
                if not o.get('pickup_confirmed_at'):
                    o['pickup_confirmed_at']=now().isoformat();o['pickup_confirmed_by']=u['sub'];o['collection_signature_reference']=reference;o['order_status']='Completed - collection confirmed'
                if o.get('collection_disputed_at'):
                    o['collection_dispute_resolved_at']=now().isoformat();o['collection_dispute_resolved_by']=u['sub'];o['collection_signature_reference']=reference;o['order_status']='Completed - collection reconfirmed'
            if o.get('workflow_version'):o['order_version']+=1
            db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(o),order_id))
            db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'admin_updated_order',json.dumps(dict(order_id=order_id,changes=data))))
        return jsonify(o)
    @app.post('/admin/orders/<order_id>/payroll-payments')
    def update_payroll_payment(order_id):
        u=admin();data=request.get_json()
        if not isinstance(data,dict):return jsonify(error='Enter valid payroll payment details.'),400
        action=data.get('action')
        if action not in ('record','void'):return jsonify(error='Choose a valid payroll payment action.'),400
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()
            if not row:abort(404)
            order=json.loads(row[0])
            if order.get('deleted_at'):return jsonify(error='Deleted orders cannot be updated. Reconcile them separately.'),409
            if not operational(order):return jsonify(error='Approve or validate this order before recording payroll deductions.'),409
            if order.get('payment_method','credit')!='credit':return jsonify(error='Payroll deductions apply only to salary-deduction orders.'),400
            payments=order.setdefault('payroll_payments',[])
            if action=='record':
                amount=data.get('amount_cents');reference=data.get('reference');payment_date=data.get('date')
                if type(amount) is not int or amount<=0:return jsonify(error='Enter a positive amount in cents.'),400
                if not isinstance(reference,str) or not reference.strip() or len(reference.strip())>200:return jsonify(error='Enter a reference of at most 200 characters.'),400
                try:
                    if not isinstance(payment_date,str):raise ValueError
                    paid_on=date.fromisoformat(payment_date)
                    if paid_on.isoformat()!=payment_date or not date.fromisoformat(order['order_date'][:10])<=paid_on<=now().date():raise ValueError
                except ValueError:return jsonify(error='Payment date must be from the order date through today.'),400
                reference=reference.strip()
                if any(p['reference'].casefold()==reference.casefold() for p in payments):return jsonify(error='That payment reference has already been used for this order, including voided entries.'),409
                paid=sum(p['amount_cents'] for p in payments if not p.get('voided_at'))
                if amount>order['total_cents']-paid:return jsonify(error='Payment exceeds the remaining recorded balance.'),400
                payment=dict(id=str(uuid.uuid4()),amount_cents=amount,date=payment_date,reference=reference,recorded_at=now().isoformat(),recorded_by=u['sub'])
                payments.append(payment)
            else:
                payment=next((p for p in payments if p['id']==data.get('payment_id')),None)
                reason=data.get('reason')
                if not payment or payment.get('voided_at'):return jsonify(error='Payment not found or already voided.'),409
                if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>500:return jsonify(error='Enter a correction reason of at most 500 characters.'),400
                payment.update(voided_at=now().isoformat(),voided_by=u['sub'],void_reason=reason.strip())
            if 'payment_status_before_tracking' not in order:order['payment_status_before_tracking']=order.get('payment_status','Awaiting payroll recovery')
            paid=sum(p['amount_cents'] for p in payments if not p.get('voided_at'))
            order['payment_status']=('Payroll recovery recorded in full' if paid==order['total_cents'] else 'Payroll recovery partially recorded' if paid else order['payment_status_before_tracking'])
            if order.get('workflow_version'):order['order_version']+=1
            db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(order),order_id))
            db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'payroll_payment_'+action,json.dumps(dict(order_id=order_id,payment=payment))))
        return jsonify(order)
    @app.route('/setup',methods=['GET','POST'])
    def setup():abort(410,description='Sign in as the configured master owner to initialize access.')
    @app.get('/admin/access')
    def access_page():
        u=admin()
        try:people=roster()
        except Exception:
            app.logger.warning('Access management directory lookup failed.')
            abort(503,description='Unable to load the employee directory. No access changes were made.')
        owner_set=set(owners());admin_set=set(role_list('admins'))
        with connect(app.config['DB']) as db:
            blocked={r[0] for r in db.execute('SELECT subject FROM access_blocks WHERE blocked=1')}
            master=db.execute("SELECT value FROM settings WHERE key='master_owner'").fetchone()
        candidates={p['sub']:p for p in people}
        for subject in owner_set|admin_set|blocked:
            candidates.setdefault(subject,dict(sub=subject,name='Unavailable directory entry',email=subject))
        return render_template('access.html',people=sorted(candidates.values(),key=lambda p:(p['name'].casefold(),p['sub'])),owners=owner_set,admins=admin_set,blocked=blocked,is_owner=u['sub'] in owner_set,actor=u['sub'],master=master[0] if master else '',master_email=os.getenv('MASTER_EMAIL','').strip().lower(),database_backend='PostgreSQL' if postgres(app.config['DB']) else 'MySQL/MariaDB' if mysql(app.config['DB']) else None)
    @app.post('/admin/access')
    def access_change():
        u=admin();subject=request.form.get('subject','');action=request.form.get('action','')
        if not subject or action not in ('add_admin','remove_admin','add_owner','remove_owner','block','unblock'):abort(400)
        if action in ('add_admin','add_owner','block'):
            try:
                candidate=next((p for p in roster() if p['sub']==subject),None)
                if not candidate:abort(400,description='Select an employee from the current directory.')
                target=candidate if demo else bamboo.employee(candidate['bamboo_id'])
                if target['sub']!=subject or target.get('active') is not True:raise ValueError('Inactive employee.')
            except ValueError:abort(400,description='The selected employee is not active in BambooHR.')
            except Exception as error:
                from werkzeug.exceptions import HTTPException
                if isinstance(error,HTTPException):raise
                app.logger.warning('Access target verification failed; no access changes made.')
                abort(503,description='Unable to verify the selected employee. No access changes were saved.')
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            def read_roles(key):
                row=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
                return set(json.loads(row[0])) if row else set()
            owner_set=read_roles('owners');admin_set=read_roles('admins')
            master=db.execute("SELECT value FROM settings WHERE key='master_owner'").fetchone()
            master_subject=master[0] if master else None
            actor_block=db.execute('SELECT blocked,version FROM access_blocks WHERE subject=?',(u['sub'],)).fetchone()
            if u['sub'] not in owner_set|admin_set or (actor_block and (actor_block[0] or actor_block[1]!=session.get('access_version',0))):abort(403)
            if action in ('add_admin','remove_admin','add_owner','remove_owner') and u['sub'] not in owner_set:abort(403)
            target_block=db.execute('SELECT blocked FROM access_blocks WHERE subject=?',(subject,)).fetchone()
            is_blocked=bool(target_block and target_block[0])
            if action=='add_admin':
                if is_blocked or subject in owner_set:abort(400,description='A blocked employee or owner cannot be assigned as an administrator.')
                admin_set.add(subject)
            elif action=='remove_admin':
                if subject in owner_set or subject not in admin_set:abort(400,description='Select an administrator who is not an owner.')
                admin_set.remove(subject)
            elif action=='add_owner':
                if is_blocked or subject in owner_set:abort(400,description='Select an unblocked employee who is not already an owner.')
                if not master_subject:abort(409,description='The configured master owner must sign in before adding owners.')
                if len(owner_set)>=3:abort(400,description='A maximum of three owners is allowed.')
                owner_set.add(subject);admin_set.discard(subject)
            elif action=='remove_owner':
                if subject==master_subject or subject==u['sub'] or subject not in owner_set or len(owner_set)<=1:abort(400,description='The master owner and the last owner cannot be removed.')
                owner_set.remove(subject);admin_set.discard(subject)
            elif action=='block':
                if subject==master_subject or target.get('email','').strip().lower()==os.getenv('MASTER_EMAIL','').strip().lower() or subject==u['sub'] or subject in owner_set or is_blocked:abort(400,description='Owners, yourself and already blocked users cannot be blocked.')
                db.execute('INSERT INTO access_blocks VALUES(?,1,1) ON CONFLICT(subject) DO UPDATE SET blocked=1,version=version+1',(subject,))
                if target.get('bamboo_id'):db.execute('UPDATE login_codes SET consumed=1 WHERE employee_id=?',(target['bamboo_id'],))
            else:
                if not is_blocked:abort(400,description='Select a blocked employee.')
                db.execute('UPDATE access_blocks SET blocked=0,version=version+1 WHERE subject=?',(subject,))
            if action in ('add_admin','remove_admin','add_owner','remove_owner'):
                for key,values in [('admins',admin_set),('owners',owner_set)]:
                    db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,json.dumps(sorted(values))))
            db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'access_'+action,subject))
        flash('Employee access updated.','success');return redirect('/admin/access')
    @app.get('/admin')
    def admin_page():
        admin()
        with connect(app.config['DB']) as db:
            queue=[]
            for r in db.execute('SELECT id,sync_status,payload FROM orders ORDER BY rowid DESC'):
                order=json.loads(r[2])
                queue.append(dict(id=r[0],status=r[1] if operational(order) else 'awaiting_approval_or_inactive',sale_id=order['sale_id'],sale_name=order['sale_name'],employee_name=order['employee']['name'],employee_id=order['employee']['employee_id']))
            email_row=db.execute("SELECT value FROM settings WHERE key='sales_team_email'").fetchone()
            sales_team_email=email_row[0] if email_row else ''
        products=list(current_catalog().values());sales=all_sales()
        categories=sorted(set(SALE_CATEGORIES)|{p['category'] for p in products if p['category']}|{category for sale in sales for category in sale.get('selected_categories',[])})
        return render_template('admin.html',products=products,queue=queue,demo=demo,sales=sales,categories=categories,locations=LOCATIONS,notifications=sale_notifications.jobs(app),sales_team_email=sales_team_email)
    @app.post('/admin/settings/sales-team-email')
    def save_sales_team_email():
        u=admin();data=request.get_json()
        if not isinstance(data,dict) or not isinstance(data.get('email'),str):
            return jsonify(error='Enter a sales-team email address.'),400
        address=data['email'].strip()
        if address and (len(address)>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',address)):
            return jsonify(error='Enter a valid sales-team email address.'),400
        with connect(app.config['DB']) as db:
            db.begin_write()
            db.execute("INSERT INTO settings(key,value) VALUES('sales_team_email',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(address,))
            db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'save_sales_team_email',json.dumps({'email':address})))
        return jsonify(email=address)
    @app.get('/admin/sales/<sale_id>/order-policy-impact')
    def order_policy_impact(sale_id):
        admin()
        with connect(app.config['DB']) as db:
            orders=[json.loads(r[0]) for r in db.execute('SELECT payload FROM orders WHERE campaign=?',(sale_id,))]
        return jsonify(affected_employees=len({o['employee']['sub'] for o in orders if counts_toward_limit(o)}))
    @app.post('/admin/sales')
    def save_sale():
        u=admin();data=request.get_json() or {}
        try:
            sale_id=data.get('id') or str(uuid.uuid4())
            if len(sale_id)>60 or not sale_id.replace('-','').isalnum():raise ValueError('Invalid sale ID.')
            name=data.get('name','').strip()
            if not name or len(name)>150:raise ValueError('Enter a sale name.')
            opening=datetime.fromisoformat(data['opens_at']);closing=datetime.fromisoformat(data['closes_at'])
            if opening.tzinfo is None or closing.tzinfo is None or closing<=opening:raise ValueError('Use timezone-aware opening and closing times; closing must follow opening.')
            for k in ['max_spend_cents','max_distinct_products','max_total_quantity','single_payment_threshold_cents']:
                if type(data.get(k)) is not int or data[k]<0:raise ValueError('Limits must be nonnegative whole numbers.')
            if not any(data[k] for k in ['max_spend_cents','max_total_quantity','max_distinct_products']):raise ValueError('Set a spending, quantity or distinct-product limit.')
            caps=data.get('product_limits',{});catalog=current_catalog()
            existing_categories={category for sale in all_sales() for category in sale.get('selected_categories',[])}
            product_rules=product_selection(data,catalog,existing_categories)
            allowed=product_rules['allowed_skus']
            if not isinstance(caps,dict):raise ValueError('Product limits must be a JSON object.')
            for sku,limits in caps.items():
                if sku not in catalog or not isinstance(limits,dict):raise ValueError('Unknown product or invalid product limit.')
                if any(k not in ['max_quantity','max_cost_cents'] or type(v) is not int or v<0 for k,v in limits.items()):raise ValueError('Invalid product limit values.')
            methods=data.get('payment_methods',['credit'])
            if not isinstance(methods,list) or not methods or len(methods)!=len(set(methods)) or any(m not in ['credit','cod'] for m in methods):raise ValueError('Choose credit, COD or both.')
            selection=data.get('payment_selection','enforced')
            enforced=data.get('enforced_payment_method',methods[0])
            if selection not in ['employee_choice','enforced']:raise ValueError('Invalid payment selection policy.')
            if enforced not in methods:raise ValueError('Enforced payment method must be allowed.')
            tenure=data.get('minimum_tenure_months',0)
            if type(tenure) is not int or not 0<=tenure<=1200:raise ValueError('Minimum tenure must be a whole number of months from 0 to 1200.')
            months=data.get('payroll_months',[])
            if 'credit' in methods:
                if not isinstance(months,list) or not 1<=len(months)<=6 or len(months)!=len(set(months)):raise ValueError('Salary deduction must span 1 to 6 consecutive months.')
                parsed=[datetime.strptime(m,'%Y-%m') for m in months]
                numbers=[m.year*12+m.month for m in parsed]
                if numbers!=list(range(numbers[0],numbers[0]+len(numbers))):raise ValueError('Payroll months must be consecutive and in order.')
            else:months=[]
            pickup=data.get('pickup_date','')
            if pickup:date.fromisoformat(pickup)
            disabled_locations=data.get('disabled_locations')
            if 'disabled_locations' in data:
                if not isinstance(disabled_locations,list) or any(not isinstance(location,str) or location not in LOCATIONS for location in disabled_locations) or len(disabled_locations)!=len(set(disabled_locations)):raise ValueError('Choose valid collection locations without duplicates.')
            job_id=None
            with connect(app.config['DB']) as db:
                db.execute('BEGIN IMMEDIATE')
                existing=db.execute('SELECT payload FROM sales WHERE id=?',(sale_id,)).fetchone()
                created=not bool(existing)
                previous_sale=json.loads(existing[0]) if existing else {}
                order_policy=data.get('order_policy',previous_sale.get('order_policy','multiple') if existing else 'one')
                if order_policy not in ('one','multiple'):raise ValueError('Choose One order or Multiple orders per employee.')
                if existing and previous_sale.get('order_policy','multiple')=='multiple' and order_policy=='one':
                    counted=[json.loads(r[0]) for r in db.execute('SELECT payload FROM orders WHERE campaign=?',(sale_id,))]
                    if any(counts_toward_limit(o) for o in counted) and data.get('confirm_order_policy_change') is not True:
                        return jsonify(error='Existing employees with counted orders will be blocked from further submissions. Confirm this policy change.',error_code='ORDER_POLICY_CONFIRMATION_REQUIRED'),409
                if 'disabled_locations' not in data:disabled_locations=json.loads(existing[0]).get('disabled_locations',[]) if existing else []
                sale=dict(id=sale_id,name=name,enabled=data.get('enabled') is True,opens_at=opening.isoformat(),closes_at=closing.isoformat(),pickup_date=pickup,max_spend_cents=data['max_spend_cents'],max_distinct_products=data['max_distinct_products'],max_total_quantity=data['max_total_quantity'],single_payment_threshold_cents=data['single_payment_threshold_cents'],payroll_months=months,payment_methods=methods,payment_selection=selection,enforced_payment_method=enforced,minimum_tenure_months=tenure,allowed_skus=allowed,product_limits=caps,product_selection_mode=product_rules['product_selection_mode'],selected_categories=product_rules['selected_categories'],disabled_locations=disabled_locations)
                sale['order_policy']=order_policy
                db.execute('INSERT INTO sales VALUES(?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',(sale_id,json.dumps(sale)))
                db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'save_sale',json.dumps(sale)))
                if created and not demo:job_id=sale_notifications.enqueue(db,sale,'admins',u['sub'])
            return jsonify(dict(sale,created=created,notification_job_id=job_id))
        except (ValueError,KeyError,TypeError,AttributeError) as e:return jsonify(error=str(e)),400
    @app.get('/admin/notifications/<job_id>')
    def notification_status(job_id):
        admin();job=sale_notifications.public_job(app,job_id)
        if not job:abort(404)
        return jsonify(job)
    @app.post('/admin/sales/<sale_id>/share')
    def share_sale(sale_id):
        u=admin()
        if demo:return jsonify(error='Sale emails are disabled in demo mode.'),409
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload FROM sales WHERE id=?',(sale_id,)).fetchone()
            if not r:abort(404)
            sale=json.loads(r[0])
            if not sale['enabled'] or datetime.fromisoformat(sale['closes_at'])<=now():return jsonify(error='Only enabled upcoming or active sales can be shared.'),409
            running=db.execute("SELECT id,status,created_at FROM notification_jobs WHERE sale_id=? AND kind='employees' ORDER BY rowid DESC LIMIT 1",(sale_id,)).fetchone()
            if running and (running[1] in ['queued','processing'] or (now()-datetime.fromisoformat(running[2])).total_seconds()<300):return jsonify(error='A share is already queued or was recently sent. Check notification status before sharing again.'),429
            job_id=sale_notifications.enqueue(db,sale,'employees',u['sub'])
        return jsonify(job_id=job_id,status='queued'),202
    def product_payload(data,previous):
        if not isinstance(data,dict):abort(400,description='Enter valid product details.')
        sku=data.get('sku','')
        if not isinstance(sku,str) or not sku or len(sku)>40 or not sku.replace('-','').isalnum():abort(400)
        name=data.get('name','');prices=data.get('prices',{})
        if not isinstance(name,str) or not name.strip() or len(name)>200:abort(400)
        if not isinstance(prices,dict) or not prices or any(k not in ['Case','Bottle','Pack'] or type(v) is not int or v<=0 for k,v in prices.items()):abort(400)
        prices=pack_prices(prices)
        image=data.get('image','')
        local_image=isinstance(image,str) and re.fullmatch(r'/static/products/[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp)',image) and (ROOT/'app'/image.lstrip('/')).is_file()
        if image and (not isinstance(image,str) or not (image.startswith('https://') or local_image)):abort(400)
        image_source=data.get('image_source','')
        if not isinstance(image_source,str) or (image_source and not (image_source.startswith('https://') or re.fullmatch(r'/static/catalogues/[A-Za-z0-9_-]+\.pdf(?:#page=[0-9]+)?',image_source))):abort(400)
        category=data.get('category','Other')
        if not isinstance(category,str) or not category.strip() or len(category.strip())>50:abort(400,description='Enter a category of at most 50 characters.')
        metadata={}
        for key,limit in [('family',100),('group_name',200),('flavour',100),('size_pack',100)]:
            if key in data:
                value=data[key]
                if not isinstance(value,str) or len(value.strip())>limit:abort(400,description='Enter valid product details.')
                metadata[key]=value.strip()
        if 'pack_quantity' in data:
            quantity=data['pack_quantity']
            if quantity is not None and (type(quantity) is not int or not 1<=quantity<=100000):abort(400,description='Pack quantity must be a positive whole number.')
            metadata['pack_quantity']=quantity
        if 'category_explicit' in data:
            if type(data['category_explicit']) is not bool:abort(400)
            metadata['category_explicit']=data['category_explicit']
        product=dict(previous,sku=sku,name=name.strip(),category=category.strip(),prices=prices,image=image,image_source=str(data.get('image_source',''))[:2000],image_note=str(data.get('image_note',''))[:500])
        if image!=previous.get('image','') or image_source!=previous.get('image_source',''):
            product.pop('image_origin',None);product.pop('image_source_page',None)
        product.update(metadata)
        product['category']=product_category(product)
        return product

    def write_product(db,user,product,deleted=None):
        db.execute('INSERT INTO products(sku,payload,deleted) VALUES(?,?,?) ON CONFLICT(sku) DO UPDATE SET payload=excluded.payload,deleted=excluded.deleted',(product['sku'],json.dumps(product),deleted or 0))
        detail=product if deleted is None else dict(product,inactive=bool(deleted))
        db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),user['sub'],'save_product',json.dumps(detail)))

    @app.get('/admin/products.xlsx')
    def product_export():
        admin()
        from .product_spreadsheet import export_products
        with connect(app.config['DB']) as db:
            products=[(json.loads(payload),deleted) for payload,deleted in db.execute('SELECT payload,deleted FROM products')]
        return send_file(export_products(products),as_attachment=True,download_name='CBL_Products.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @app.post('/admin/products/import')
    def product_import():
        u=admin()
        from .product_spreadsheet import MAX_FILE_BYTES, parse_products, fingerprint
        upload=request.files.get('file')
        if not upload:return jsonify(error='Choose an Excel workbook to upload.'),400
        try:
            rows=parse_products(upload.stream.read(MAX_FILE_BYTES+1))
            prepared=[]
            with connect(app.config['DB']) as db:
                db.execute('BEGIN IMMEDIATE')
                for row_number,values,baseline in rows:
                    sku=values['sku']
                    row=db.execute('SELECT payload,deleted FROM products WHERE sku=?',(sku,)).fetchone()
                    previous=json.loads(row[0]) if row else {}
                    original=baseline['values'] if baseline else None
                    if row and not original:
                        raise ValueError(f'Row {row_number}: {sku} already exists but its original row information is missing. Download a fresh workbook.')
                    if original and original['sku']!=sku:
                        if row:raise ValueError(f'Row {row_number}: Material code belongs to a different existing product. Download a fresh workbook.')
                        original=None
                    if original and original==values:
                        continue
                    if original and (not row or fingerprint(previous,row[1])!=baseline['fingerprint']):
                        raise ValueError(f'Row {row_number}: {sku} changed since download. Download a fresh workbook before editing it.')
                    prices={unit:values[key] for unit,key in [('Pack','pack_price'),('Bottle','bottle_price')] if values[key] is not None}
                    data={key:values[key] for key in ['sku','name','category','image','image_source','image_note']}
                    data['prices']=prices
                    for key in ['family','group_name','flavour','size_pack','pack_quantity']:
                        if not original or values[key]!=original[key]:data[key]=values[key]
                    if not original or values['category']!=original['category']:data['category_explicit']=True
                    try:
                        product=product_payload(data,previous)
                    except HTTPException as error:
                        description=error.description
                        if description=='The browser (or proxy) sent a request that this server could not understand.':
                            description='Check the product image and image source; use HTTPS URLs or valid local paths.'
                        raise ValueError(f'Row {row_number}: {description}') from None
                    if original:
                        if all(values[key]==original[key] for key in ['pack_price','bottle_price']):product['prices']=previous['prices']
                        if values['category']==original['category'] and 'category' in previous:product['category']=previous['category']
                    prepared.append((product,values['inactive']))
                for product,inactive in prepared:write_product(db,u,product,int(inactive))
            return jsonify(updated=len(prepared),skipped=len(rows)-len(prepared))
        except ValueError as error:
            return jsonify(error=str(error)),400

    @app.post('/admin/products')
    def product_save():
        u=admin();data=request.get_json() or {}
        if not isinstance(data,dict):abort(400,description='Enter valid product details.')
        sku=data.get('sku','')
        if not isinstance(sku,str) or not sku or len(sku)>40 or not sku.replace('-','').isalnum():abort(400)
        if data.get('delete') is True:
            with connect(app.config['DB']) as db:
                db.execute('UPDATE products SET deleted=1 WHERE sku=?',(sku,))
                db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),u['sub'],'delete_product',sku))
            return jsonify(ok=True)
        with connect(app.config['DB']) as db:
            row=db.execute('SELECT payload FROM products WHERE sku=?',(sku,)).fetchone()
            previous=json.loads(row[0]) if row else {}
            write_product(db,u,product_payload(data,previous))
        return jsonify(ok=True)

    @app.post('/admin/products/variants')
    def product_variants_save():
        u=admin();data=request.get_json()
        if not isinstance(data,dict):abort(400,description='Enter valid product variants.')
        variants=data.get('products');edit_sku=data.get('edit_sku')
        if not isinstance(variants,list) or not 1<=len(variants)<=50 or any(not isinstance(p,dict) for p in variants):abort(400,description='Enter between 1 and 50 product variants.')
        if len(variants)>1 and any(not isinstance(p.get('flavour'),str) or not p['flavour'].strip() for p in variants):abort(400,description='Enter a flavour for every variant.')
        skus=[p.get('sku') for p in variants]
        if any(not isinstance(s,str) or not s for s in skus) or len(set(skus))!=len(skus):abort(400,description='Each variant needs a different material code.')
        if edit_sku is not None and (not isinstance(edit_sku,str) or edit_sku!=skus[0]):abort(400,description='The edited product must be the first variant.')
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE')
            prepared=[]
            for entry in variants:
                row=db.execute('SELECT payload,deleted FROM products WHERE sku=?',(entry['sku'],)).fetchone()
                if entry['sku']==edit_sku:
                    if not row or row[1]:abort(409,description='The product being edited is no longer available.')
                elif row and not row[1]:abort(409,description='Material code '+entry['sku']+' already exists. Choose a different code.')
                previous=json.loads(row[0]) if entry['sku']==edit_sku else {}
                prepared.append(product_payload(entry,previous))
            for product in prepared:write_product(db,u,product)
        return jsonify(ok=True)
    from .integrations import register
    register(app,admin,ROOT)
    from .order_workflow import register as register_order_workflow
    register_order_workflow(app,admin,accessible_order)
    from .pickup_responses import register as register_pickup_responses
    register_pickup_responses(app,admin)
    from .order_requests import register as register_order_requests
    register_order_requests(app,admin,employee,all_sales,sale_catalog,validate_sale_limits,build_order_payload)
    from .sales_order_email import register as register_sales_order_email
    register_sales_order_email(app,admin)
    sale_notifications.start_worker(app)
    return app
