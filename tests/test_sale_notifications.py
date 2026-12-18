import json,sqlite3,uuid,re,time
from datetime import timedelta
import pymysql
import pytest
from app import create_app
from app.domain import now
from app.sale_notifications import process_next,public_job
def acknowledged_client(app):
    client=app.test_client()
    with client.session_transaction() as session:
        from app import DECLARATION_VERSION
        session['declaration_version']=DECLARATION_VERSION
    return client

@pytest.fixture
def notices(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','live');monkeypatch.setenv('SECRET_KEY','d'*64);monkeypatch.setenv('BAMBOOHR_COMPANY_DOMAIN','cbl');monkeypatch.setenv('LIVE_ORDERS_ENABLED','true');monkeypatch.setenv('SHOP_PUBLIC_URL','https://staff.example');monkeypatch.setenv('SMTP_FROM','support@example.com')
    users={
      '123':dict(sub='bamboo:cbl:123',bamboo_id='123',employee_id='E123',name='Marlon Lewis',email='marlonl@cbljm.co',location='Head Office',active=True,permanent=True,hire_date='2024-07-01'),
      '234':dict(sub='bamboo:cbl:234',bamboo_id='234',employee_id='E234',name='Other Admin',email='admin@example.com',location='Head Office',active=True,permanent=True,hire_date='2024-01-01'),
      '345':dict(sub='bamboo:cbl:345',bamboo_id='345',employee_id='E345',name='New Employee',email='new@example.com',location='Head Office',active=True,permanent=True,hire_date=now().date().replace(day=1).isoformat())}
    sent=[];app=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'db'),'SESSION_CACHE_DIR':str(tmp_path/'sessions'),'SALE_EMAIL_SENDER':lambda a,u,s,k,l:sent.append((u['email'],s['name'],k)),'INVOICE_EMAIL_SENDER':lambda order:None})
    def employee(bid):
        if bid not in users:raise ValueError('ineligible')
        return dict(users[bid])
    b=app.extensions['bamboohr'];b.employee=employee;b.department=lambda id:None;b.eligible_users=lambda:[dict(u) for u in users.values()];b.admin_candidates=lambda:[dict(u) for u in users.values()]
    with sqlite3.connect(app.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins',?)",(json.dumps([users['123']['sub'],users['234']['sub']]),))
    c=acknowledged_client(app)
    with c.session_transaction() as session:session['user']=dict(users['123']);session['verified_email']=users['123']['email']
    return app,c,users,sent

def save_sale(c,**changes):
    data=dict(id='notification-sale',name='Staff Sale',enabled=True,opens_at='2020-01-01T00:00:00-05:00',closes_at='2099-01-01T00:00:00-05:00',pickup_date=now().date().isoformat(),max_spend_cents=5000000,max_distinct_products=0,max_total_quantity=0,single_payment_threshold_cents=500000,payroll_months=['2027-01','2027-02'],allowed_skus=[],product_limits={},payment_methods=['credit','cod'],payment_selection='employee_choice',enforced_payment_method='credit',minimum_tenure_months=0,order_policy='multiple')
    data.update(changes);r=c.post('/admin/sales',json=data);assert r.status_code==200,r.data
    return data,r.json

def make_order(c):
    items=[dict(sku='AA583001',uom='Case',quantity=1)];data=dict(items=items,sale_id='notification-sale',payment_method='credit')
    q=c.post('/api/quote',json=data).json
    r=c.post('/api/orders',json=dict(data,request_id=str(uuid.uuid4()),authorize=True,location='Head Office',quote_token=q['quote_token'],quoted_total_cents=q['total_cents']));assert r.status_code==201,r.data
    from test_app import approve_purchase
    approved=approve_purchase(c,r.json)
    while process_next(c.application):pass
    return approved

def test_new_sale_notifies_all_admins_once_but_edits_do_not(notices):
    app,c,users,sent=notices;data,result=save_sale(c)
    assert result['created'] and result['notification_job_id']
    changed=c.post('/admin/sales',json=dict(data,name='Edited sale')).json
    assert not changed['created'] and not changed['notification_job_id']
    assert process_next(app)
    assert {x[0] for x in sent}=={'marlonl@cbljm.co','admin@example.com'}
    job=public_job(app,result['notification_job_id']);assert job['status']=='completed' and job['sent']==2
    assert not process_next(app)
    with sqlite3.connect(app.config['DB']) as db:assert db.execute('SELECT COUNT(*) FROM notification_jobs').fetchone()[0]==1

def test_admin_notification_table_contains_filterable_job_data(notices):
    app,c,users,sent=notices
    _,result=save_sale(c)
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("UPDATE notification_jobs SET created_at='2026-12-15T17:05:00+00:00' WHERE id=?",(result['notification_job_id'],))
    page=c.get('/admin').get_data(as_text=True)
    assert 'id="notification-sale"' in page and 'id="notification-status"' in page and 'id="notification-kind"' in page
    assert f'data-job-id="{result["notification_job_id"]}"' in page
    assert 'data-sale-id="notification-sale"' in page and 'data-job-kind="admins"' in page and 'data-job-status="queued"' in page
    assert 'Dec 15 2026 12:05 PM' in page
    job=c.get('/admin/notifications/'+result['notification_job_id']).json
    assert job['created_at']=='2026-12-15T17:05:00+00:00' and job['queued_at_display']=='Dec 15 2026 12:05 PM'
    assert process_next(app)
    page=c.get('/admin').get_data(as_text=True)
    assert 'data-job-status="completed"' in page and '>Sent</span>' in page

def test_notification_queued_time_uses_jamaica_time_across_midnight():
    from app.sale_notifications import queued_display
    assert queued_display('2026-01-01T04:05:00+00:00')=='Dec 31 2025 11:05 PM'
    assert queued_display('2026-01-01T05:05:00+00:00')=='Jan 01 2026 12:05 AM'

def test_sale_admin_notifications_include_owners_and_exclude_blocked_admins(notices):
    app,c,users,sent=notices
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("INSERT INTO settings VALUES('owners',?)",(json.dumps([users['345']['sub']]),))
        db.execute('INSERT INTO access_blocks VALUES(?,1,1)',(users['234']['sub'],))
    _,result=save_sale(c)
    assert process_next(app)
    assert {x[0] for x in sent}=={users['123']['email'],users['345']['email']}
    assert public_job(app,result['notification_job_id'])['excluded']==1

def test_any_admin_can_share_only_with_tenure_eligible_employees(notices):
    app,c,users,sent=notices;data,created=save_sale(c,minimum_tenure_months=3);process_next(app);sent.clear()
    with c.session_transaction() as session:session['user']=dict(users['234']);session['verified_email']=users['234']['email']
    r=c.post('/admin/sales/notification-sale/share',json={});assert r.status_code==202
    assert c.post('/admin/sales/notification-sale/share',json={}).status_code==429
    process_next(app);job=public_job(app,r.json['job_id'])
    assert job['sent']==2 and job['excluded']==1
    assert {x[0] for x in sent}=={'marlonl@cbljm.co','admin@example.com'}
    with c.session_transaction() as session:session['user']=dict(users['345']);session['verified_email']=users['345']['email']
    assert c.post('/admin/sales/notification-sale/share',json={}).status_code==403
    assert c.get('/admin/notifications/'+r.json['job_id']).status_code==403

def test_disabled_sales_cannot_be_shared_and_failures_are_partial(notices):
    import smtplib
    app,c,users,sent=notices;data,result=save_sale(c,enabled=False)
    assert c.post('/admin/sales/notification-sale/share',json={}).status_code==409
    def sender(a,u,s,k,l):
        if u['bamboo_id']=='234':raise smtplib.SMTPAuthenticationError(535,b'hidden provider details')
        sent.append(u['email'])
    app.config['SALE_EMAIL_SENDER']=sender;process_next(app)
    job=public_job(app,result['notification_job_id']);assert job['status']=='partial' and job['sent']==1 and job['failed']==1
    assert not process_next(app)

@pytest.mark.parametrize(('error','code','retry_delay'),[
    (pymysql.err.OperationalError(1045,'private connection detail'),'DATABASE_MYSQL_1045',3),
    (pymysql.err.OperationalError(2003,'private connection detail: CERTIFICATE_VERIFY_FAILED'),'DATABASE_MYSQL_2003_TLS',3),
    (pymysql.err.OperationalError(1226,'private connection detail'),'DATABASE_MYSQL_1226',300),
    (RuntimeError('private connection detail'),'UNEXPECTED_WORKER_ERROR',3),
])
def test_worker_logs_safe_error_and_retries(notices,monkeypatch,caplog,error,code,retry_delay):
    import app.sale_notifications as module
    app,_,_,_=notices;app.config['TESTING']=False
    monkeypatch.setenv('NOTIFICATION_WORKER_ENABLED','true')
    def fail(_):raise error
    monkeypatch.setattr(module,'process_next',fail)
    class StopWorker(Exception):pass
    delays=[]
    def stop(delay):delays.append(delay);raise StopWorker()
    monkeypatch.setattr(module.time,'sleep',stop)
    class SynchronousThread:
        def __init__(self,target,**_):self.target=target
        def start(self):self.target()
    monkeypatch.setattr(module.threading,'Thread',SynchronousThread)
    with caplog.at_level('WARNING'),pytest.raises(StopWorker):
        module.start_worker(app)
    assert code in caplog.text
    assert 'private connection detail' not in caplog.text
    assert delays==[retry_delay]
    assert app.extensions['database_activity'].active==0

def pickup_setup(notices,monkeypatch,orders=1):
    app,c,users,sent=notices;data,result=save_sale(c);process_next(app)
    purchases=[make_order(c) for _ in range(orders)]
    import app.pickup_responses as module
    messages=[];monkeypatch.setattr(module,'send_message',messages.append)
    r=c.post('/admin/sales/notification-sale/pickup-reminder',json={});assert r.status_code==202,r.data
    process_next(app)
    assert len(messages)==1
    body=messages[0].get_body(preferencelist=('html',)).get_content()
    tokens=list(dict.fromkeys(re.findall(r'/pickup-response/([A-Za-z0-9_.-]+)',body)))
    return app,c,users,purchases,messages,tokens,r.json['job_id']

def test_pickup_email_groups_orders_and_get_links_do_not_change_state(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch,orders=2)
    assert messages[0]['To']=='marlonl@cbljm.co' and len(tokens)==2
    anonymous=acknowledged_client(app);page=anonymous.get('/pickup-response/'+tokens[0]+'?answer=yes');assert page.status_code==200
    assert all(not o.get('pickup_reported_at') for o in c.get('/api/orders').json)
    r=anonymous.post('/pickup-response/'+tokens[0],data={'answer':'yes'});assert r.status_code==302
    saved=c.get('/api/orders').json;reported=[o for o in saved if o.get('pickup_reported_at')]
    assert len(reported)==1 and not reported[0].get('pickup_confirmed_at')
    assert anonymous.post('/pickup-response/'+tokens[0],data={'answer':'no'}).status_code==302
    with sqlite3.connect(app.config['DB']) as db:assert db.execute("SELECT COUNT(*) FROM audit WHERE action='email_pickup_response'").fetchone()[0]==1
    assert public_job(app,jid)['sent']==1

def test_pickup_no_response_dispute_and_admin_reconfirmation(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch)
    oid=orders[0]['id'];c.post('/admin/orders/'+oid,json={'confirm_pickup':True,'collection_signature_reference':'Sheet 1'})
    anonymous=acknowledged_client(app);assert anonymous.post('/pickup-response/'+tokens[0],data={'answer':'no'}).status_code==302
    saved=c.get('/api/orders').json[0]
    assert saved['pickup_response_answer']=='no' and saved['collection_disputed_at']
    assert 'disputed' in saved['order_status'].lower()
    assert c.post('/admin/orders/'+oid,json={'confirm_pickup':True,'collection_signature_reference':'Reviewed sheet 1'}).status_code==200
    assert c.get('/api/orders').json[0]['collection_dispute_resolved_at']

def test_pickup_reminder_date_url_and_employee_permissions(notices,monkeypatch):
    app,c,users,sent=notices;data,result=save_sale(c,pickup_date=(now().date()+timedelta(days=1)).isoformat())
    assert c.post('/admin/sales/notification-sale/pickup-reminder',json={}).status_code==409
    data['pickup_date']=now().date().isoformat();c.post('/admin/sales',json=data)
    monkeypatch.setenv('SHOP_PUBLIC_URL','http://127.0.0.1:5000')
    assert c.post('/admin/sales/notification-sale/pickup-reminder',json={}).status_code==409
    with c.session_transaction() as session:session['user']=dict(users['345']);session['verified_email']=users['345']['email']
    assert c.post('/admin/sales/notification-sale/pickup-reminder',json={}).status_code==403

def test_pickup_tokens_expire_and_deleted_orders_cannot_respond(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch,orders=2)
    anonymous=acknowledged_client(app)
    assert anonymous.get('/pickup-response/'+tokens[0]+'tampered').status_code==410
    c.post('/api/orders/'+orders[0]['id']+'/delete',json={})
    # Locate tokens by order rather than relying on email iteration order.
    from itsdangerous import URLSafeTimedSerializer
    signer=URLSafeTimedSerializer(app.secret_key,salt='pickup-email-response')
    with sqlite3.connect(app.config['DB']) as db:
        for token in tokens:
            rid=signer.loads(token)['rid'];row=db.execute('SELECT order_id FROM pickup_response_tokens WHERE id=?',(rid,)).fetchone()
            if row[0]!=orders[0]['id']:db.execute('UPDATE pickup_response_tokens SET expires=0 WHERE id=?',(rid,))
    for token in tokens:assert anonymous.post('/pickup-response/'+token,data={'answer':'yes'}).status_code==410

def test_pickup_post_requires_csrf_and_fresh_employee_email(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch)
    app.config['WTF_CSRF_ENABLED']=True;anonymous=acknowledged_client(app);url='/pickup-response/'+tokens[0]
    page=anonymous.get(url);assert page.status_code==200
    assert anonymous.post(url,data={'answer':'yes'}).status_code==400
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    users['123']['email']='changed@example.com'
    assert anonymous.post(url,data={'answer':'yes','csrf_token':csrf}).status_code==403

def test_upcoming_sale_eligibility_is_evaluated_at_opening(notices):
    app,c,users,sent=notices
    next_month=(now().date().replace(day=1)+timedelta(days=32)).replace(day=1)
    data,created=save_sale(c,opens_at=next_month.isoformat()+'T09:00:00-05:00',minimum_tenure_months=1)
    process_next(app);sent.clear();r=c.post('/admin/sales/notification-sale/share',json={});assert r.status_code==202
    process_next(app);job=public_job(app,r.json['job_id']);assert job['sent']==3
    assert 'new@example.com' in {entry[0] for entry in sent}

def test_sale_email_details_and_individual_recipient_privacy(notices,monkeypatch):
    app,c,users,sent=notices;app.config.pop('SALE_EMAIL_SENDER')
    import app.sale_notifications as module
    messages=[];monkeypatch.setattr(module,'send_message',messages.append)
    data,created=save_sale(c,product_selection_mode='categories',selected_categories=['CSD','NCSD'])
    process_next(app);assert len(messages)==2
    for message in messages:
        assert not message.get('Cc') and not message.get('Bcc')
        assert len(message.get_all('To'))==1
        plain=message.get_body(preferencelist=('plain',)).get_content()
        assert 'Staff Sale' in plain and '50,000.00' in plain and 'CSD, NCSD' in plain and '2027-01' in plain
        assert 'https://staff.example' in plain

def test_pickup_no_can_be_followed_by_later_in_app_yes(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch)
    assert acknowledged_client(app).post('/pickup-response/'+tokens[0],data={'answer':'no'}).status_code==302
    saved=c.get('/api/orders').json[0];assert saved['pickup_response_answer']=='no'
    assert not saved.get('pickup_reported_at')
    assert c.post('/api/orders/'+orders[0]['id']+'/pickup',json={'version':saved['order_version'],'answer':'yes'}).status_code==200
    assert c.get('/api/orders').json[0]['pickup_response_answer']=='yes'

def test_pickup_email_missing_quantities_are_validated_and_single_use(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch)
    order=orders[0];line_id=order['approved_lines'][0]['line_id']
    anonymous=acknowledged_client(app)
    url='/pickup-response/'+tokens[0]
    assert b'Some items missing' in anonymous.get(url).data
    assert anonymous.post(url,data={'answer':'missing','missing_'+line_id:'2'}).status_code==400
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute('SELECT used_at FROM pickup_response_tokens WHERE order_id=?',(order['id'],)).fetchone()[0] is None
    assert anonymous.post(url,data={'answer':'missing','missing_'+line_id:'1'}).status_code==302
    saved=c.get('/api/orders').json[0]
    assert saved['discrepancies'][0]['source']=='email'
    assert saved['discrepancies'][0]['items'][0]['quantity']==1
    assert saved['total_cents']==order['total_cents']
    assert anonymous.post(url,data={'answer':'yes'}).status_code==302
    assert len(c.get('/api/orders').json[0]['discrepancies'])==1

def test_new_pickup_request_revokes_old_unused_links(notices,monkeypatch):
    app,c,users,orders,messages,tokens,jid=pickup_setup(notices,monkeypatch)
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE notification_jobs SET created_at='2000-01-01T00:00:00-05:00' WHERE id=?",(jid,))
    r=c.post('/admin/sales/notification-sale/pickup-reminder',json={});assert r.status_code==202
    process_next(app);body=messages[-1].get_body(preferencelist=('html',)).get_content();new=re.findall(r'/pickup-response/([A-Za-z0-9_.-]+)',body)[0]
    assert new!=tokens[0]
    assert acknowledged_client(app).get('/pickup-response/'+tokens[0]).status_code==410
    assert acknowledged_client(app).get('/pickup-response/'+new).status_code==200

@pytest.mark.parametrize('action',['share','pickup-reminder'])
def test_queued_messages_stop_when_saved_sale_changes(notices,action):
    app,c,users,sent=notices;data,created=save_sale(c);process_next(app);sent.clear()
    r=c.post('/admin/sales/notification-sale/'+action,json={});assert r.status_code==202
    c.post('/admin/sales',json=dict(data,name='Changed after queue'))
    process_next(app);job=public_job(app,r.json['job_id'])
    assert job['status']=='skipped' and job['error_code']=='SALE_CHANGED_AFTER_SHARE'
    assert not sent

def test_pickup_emails_do_not_mix_employee_orders(notices,monkeypatch):
    app,c,users,sent=notices;data,created=save_sale(c);process_next(app)
    first=make_order(c)
    with c.session_transaction() as session:session['user']=dict(users['234']);session['verified_email']=users['234']['email']
    second=make_order(c)
    import app.pickup_responses as module
    messages=[];monkeypatch.setattr(module,'send_message',messages.append)
    r=c.post('/admin/sales/notification-sale/pickup-reminder',json={});assert r.status_code==202
    process_next(app);assert len(messages)==2
    by_email={m['To']:m.get_body(preferencelist=('html',)).get_content() for m in messages}
    assert first['id'] in by_email['marlonl@cbljm.co'] and second['id'] not in by_email['marlonl@cbljm.co']
    assert second['id'] in by_email['admin@example.com'] and first['id'] not in by_email['admin@example.com']
