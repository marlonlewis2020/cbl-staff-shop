import sqlite3
import pytest
from app import create_app
from test_app import acknowledge

@pytest.fixture
def login_system(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','live');monkeypatch.setenv('SECRET_KEY','c'*64)
    monkeypatch.setenv('MASTER_EMAIL','');monkeypatch.setenv('MASTER_VERIFICATION_CODE','')
    delivered=[]
    app=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'db'),'SESSION_CACHE_DIR':str(tmp_path/'sessions'),'EMAIL_CODE_SENDER':lambda email,code:delivered.append((email,code))})
    user=dict(sub='bamboo:cbl:123',bamboo_id='123',employee_id='EMP123',name='Marlon Lewis',email='marlonl@cbljm.co',location='Head Office',active=True,permanent=True,hire_date='2024-07-01')
    b=app.extensions['bamboohr']
    def find(email):
        if email!=user['email']:raise ValueError('not eligible')
        return dict(user)
    b.find_email=find;b.employee=lambda id:dict(user);b.department=lambda id:None;b.eligible_users=lambda:[dict(user)];b.admin_candidates=lambda:[dict(user)]
    client=app.test_client();acknowledge(client)
    return app,client,delivered,user

def request_code(c):return c.post('/auth/email/request',data={'email':'marlonl@cbljm.co'})

def test_code_delivery_single_use_session(login_system):
    a,c,sent,u=login_system
    assert request_code(c).status_code==200
    assert len(sent)==1 and len(sent[0][1])==6
    code=sent[0][1]
    with sqlite3.connect(a.config['DB']) as db:
        row=db.execute('SELECT digest FROM login_codes').fetchone()
        assert code not in row[0]
    assert c.post('/auth/email/verify',data={'code':code}).status_code==302
    assert c.get('/api/catalog').status_code==200
    assert c.get('/setup').status_code==410
    assert c.post('/auth/email/verify',data={'code':code}).status_code==400

def test_wrong_expired_and_attempt_limit(login_system):
    a,c,sent,u=login_system;request_code(c)
    wrong='000000' if sent[0][1]!='000000' else '111111'
    for _ in range(5):assert c.post('/auth/email/verify',data={'code':wrong}).status_code==400
    assert c.post('/auth/email/verify',data={'code':sent[0][1]}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:db.execute('UPDATE login_codes SET attempts=0,expires=0')
    assert c.post('/auth/email/verify',data={'code':sent[0][1]}).status_code==400

def test_unknown_email_generic_and_resend_throttle(login_system):
    a,c,sent,u=login_system
    r=c.post('/auth/email/request',data={'email':'unknown@example.com'})
    assert r.status_code==200 and b'If this email belongs' in r.data and not sent
    assert c.post('/auth/email/verify',data={'code':'123456'}).status_code==400
    assert c.post('/auth/email/request',data={'email':'unknown@example.com'}).status_code==429

def test_delivery_failure_revocation_and_email_change(login_system):
    a,c,sent,u=login_system;request_code(c)
    u['email']='changed@cbljm.co'
    assert c.post('/auth/email/verify',data={'code':sent[0][1]}).status_code==400
    assert c.get('/api/catalog').status_code==401

def test_code_bound_to_browser(login_system):
    a,c,sent,u=login_system;request_code(c)
    other=a.test_client();acknowledge(other)
    assert other.post('/auth/email/verify',data={'code':sent[0][1]}).status_code==400
    assert c.post('/auth/email/verify',data={'code':sent[0][1]}).status_code==302

def test_no_fallback_when_bamboo_unavailable(login_system):
    a,c,sent,u=login_system
    def unavailable(email):raise RuntimeError('unavailable')
    a.extensions['bamboohr'].find_email=unavailable
    assert request_code(c).status_code==200 and not sent
    assert c.post('/auth/email/verify',data={'code':'123456'}).status_code==400

def test_session_eligibility_rechecked(login_system):
    a,c,sent,u=login_system;request_code(c)
    c.post('/auth/email/verify',data={'code':sent[0][1]})
    def inactive(id):raise ValueError('inactive')
    a.extensions['bamboohr'].employee=inactive
    assert c.get('/api/catalog').status_code==403

def test_mail_failure_invalidates_code(login_system):
    a,c,sent,u=login_system
    def fail(email,code):raise RuntimeError('SMTP error')
    a.config['EMAIL_CODE_SENDER']=fail
    assert request_code(c).status_code==200
    with sqlite3.connect(a.config['DB']) as db:assert db.execute('SELECT consumed FROM login_codes').fetchone()[0]==1

def test_bamboo_api_key_and_current_fields(monkeypatch):
    import app.bamboohr as module
    monkeypatch.setenv('BAMBOOHR_COMPANY_DOMAIN','example')
    monkeypatch.setenv('BAMBOOHR_API_KEY','test-key')
    calls=[]
    class Response:
        def raise_for_status(self):pass
        def json(self):return dict(id='123',employeeNumber='E123',firstName='Marlon',lastName='Lewis',workEmail='marlonl@cbljm.co',status='Active',employmentHistoryStatus='Permanent',hireDate='2024-07-01',location='Head Office')
    def get(url,**kwargs):calls.append((url,kwargs));return Response()
    monkeypatch.setattr(module.requests,'get',get)
    result=module.BambooHR().employee('123')
    assert result['sub']=='bamboo:example:123' and result['hire_date']=='2024-07-01'
    assert calls[0][1]['auth']==('test-key','x')
    assert calls[0][1]['params']['onlyCurrent']=='true'
    assert 'hireDate' in calls[0][1]['params']['fields']

def test_bamboo_department_current_field(monkeypatch):
    from app.bamboohr import BambooHR, BambooHRRequestError
    b=BambooHR();calls=[]
    def get(path,**params):
        calls.append((path,params))
        return {'department':' Finance '}
    monkeypatch.setattr(b,'get',get)
    assert b.department('123')=='Finance'
    assert calls==[('/employees/123',{'fields':'department','onlyCurrent':'true'})]
    monkeypatch.setattr(b,'get',lambda *args,**kwargs:[])
    with pytest.raises(BambooHRRequestError):b.department('123')

def test_missing_eligibility_fields_fail_closed(monkeypatch):
    from app.bamboohr import BambooHR
    b=BambooHR();monkeypatch.setattr(b,'get',lambda *args,**kwargs:dict(id='123',status='Active',workEmail='x@example.com'))
    with pytest.raises(ValueError):b.employee('123')

def test_eligibility_diagnostics_are_specific_and_safe(monkeypatch):
    from app.bamboohr import BambooHR, EligibilityError, failure_code
    b=BambooHR()
    record=dict(id='1',firstName='Marlon',lastName='Lewis',status='Inactive',workEmail='marlonl@cbljm.co',employmentHistoryStatus='Contract')
    monkeypatch.setattr(b,'get',lambda *a,**kw:record)
    with pytest.raises(EligibilityError) as e:b.employee('1')
    assert failure_code(e.value)=='EMPLOYEE_NOT_ACTIVE'
    record.pop('status')
    with pytest.raises(EligibilityError) as e:b.employee('1')
    assert failure_code(e.value)=='ACTIVE_STATUS_UNAVAILABLE'
    assert failure_code(RuntimeError('password=secret'))=='UNEXPECTED_LOOKUP_ERROR'
    monkeypatch.setattr(b,'directory',lambda:[{'id':'1','displayName':'Marlon Lewis'}])
    with pytest.raises(EligibilityError) as e:b.find_email('marlonl@cbljm.co')
    assert failure_code(e.value)=='DIRECTORY_EMAIL_UNAVAILABLE'

def test_active_nonpermanent_employee_is_eligible(monkeypatch):
    from app.bamboohr import BambooHR
    monkeypatch.setenv('BAMBOOHR_COMPANY_DOMAIN','cbl')
    record=dict(id='1',firstName='Test',lastName='Employee',status='Active',workEmail='test@example.com',employmentHistoryStatus='Contract')
    b=BambooHR();monkeypatch.setattr(b,'get',lambda *a,**kw:record)
    assert b.employee('1')['active'] is True
    record.pop('employmentHistoryStatus')
    assert b.employee('1')['sub']=='bamboo:cbl:1'

def access_system(login_system,monkeypatch):
    import json
    a,c,sent,owner=login_system
    users={str(i):dict(owner,sub='bamboo:cbl:'+str(i),bamboo_id=str(i),name='Employee '+str(i),email=str(i)+'@example.com') for i in range(1,6)}
    users['123']=owner
    b=a.extensions['bamboohr']
    b.admin_candidates=lambda:list(users.values())
    def employee(id):
        user=users[id]
        if not user['active']:raise ValueError('inactive')
        return dict(user)
    b.employee=employee
    with sqlite3.connect(a.config['DB']) as db:
        db.execute("INSERT INTO settings VALUES('admins',?)",(json.dumps([]),))
        db.execute("INSERT INTO settings VALUES('owners',?)",(json.dumps([owner['sub']]),))
        db.execute("INSERT INTO settings VALUES('master_owner',?)",(owner['sub'],))
    with c.session_transaction() as sess:sess['user']=owner;sess['verified_email']=owner['email']
    return a,c,users

def access_post(c,action,user):return c.post('/admin/access',data={'action':action,'subject':user['sub']})

def test_employee_access_list_is_sorted_and_has_filter_data(login_system,monkeypatch):
    from html.parser import HTMLParser
    app,c,users=access_system(login_system,monkeypatch)
    users['1'].update(name='zoe',email='zoe@example.test')
    users['2'].update(name='Anna',email='anna@example.test')
    assert access_post(c,'add_admin',users['1']).status_code==302
    assert access_post(c,'block',users['2']).status_code==302
    page=c.get('/admin/access')
    class Rows(HTMLParser):
        def __init__(self):super().__init__();self.rows=[];self.list_region=None
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if tag=='tr' and 'data-subject' in attrs:self.rows.append(attrs)
            if tag=='div' and attrs.get('id')=='accesslist':self.list_region=attrs
    parser=Rows();parser.feed(page.get_data(as_text=True))
    assert parser.list_region is not None
    assert parser.list_region['role']=='region' and parser.list_region['aria-label']=='Employees' and parser.list_region['tabindex']=='0'
    assert [r['data-name'] for r in parser.rows]==sorted((r['data-name'] for r in parser.rows),key=str.casefold)
    by_subject={r['data-subject']:r for r in parser.rows}
    assert by_subject[users['1']['sub']]['data-role']=='administrator'
    assert by_subject[users['2']['sub']]['data-status']=='blocked'
    assert by_subject[users['2']['sub']]['data-email']=='anna@example.test'
    assert b'id="accesssearch"' in page.data and b'id="accessemployee"' in page.data

def test_owner_manages_admins_and_owners(login_system,monkeypatch):
    a,c,users=access_system(login_system,monkeypatch)
    page=c.get('/admin/access')
    assert page.status_code==200 and b'name="action" value="add_admin"' in page.data
    assert access_post(c,'add_admin',users['1']).status_code==302
    other=a.test_client();acknowledge(other)
    with other.session_transaction() as sess:sess['user']=users['1'];sess['verified_email']=users['1']['email']
    assert other.get('/admin').status_code==200
    assert access_post(other,'add_admin',users['2']).status_code==403
    assert access_post(c,'remove_admin',users['1']).status_code==302
    assert other.get('/admin').status_code==403
    users['2']['active']=False
    assert access_post(c,'add_owner',users['2']).status_code==400
    users['2']['active']=True
    assert access_post(c,'add_owner',users['1']).status_code==302
    assert access_post(c,'add_owner',users['2']).status_code==302
    assert access_post(c,'add_owner',users['3']).status_code==400
    assert access_post(c,'block',users['1']).status_code==400
    assert access_post(c,'remove_owner',users['123']).status_code==400
    assert access_post(c,'remove_owner',users['1']).status_code==302
    assert other.get('/admin').status_code==403
    assert access_post(c,'add_owner',users['3']).status_code==302

def test_block_revokes_login_and_existing_sessions(login_system,monkeypatch):
    a,c,users=access_system(login_system,monkeypatch)
    user=users['1'];b=a.extensions['bamboohr'];b.find_email=lambda email:dict(user)
    other=a.test_client();acknowledge(other)
    with other.session_transaction() as sess:sess['user']=user;sess['verified_email']=user['email']
    assert other.get('/api/catalog').status_code==200
    assert other.post('/auth/email/request',data={'email':user['email']}).status_code==200
    code=login_system[2][-1][1]
    assert access_post(c,'block',user).status_code==302
    assert other.post('/auth/email/verify',data={'code':code}).status_code==400
    assert other.get('/api/catalog').status_code==403
    with sqlite3.connect(a.config['DB']) as db:db.execute('DELETE FROM login_requests')
    fresh=a.test_client();acknowledge(fresh);before=len(login_system[2])
    assert fresh.post('/auth/email/request',data={'email':user['email']}).status_code==200
    assert len(login_system[2])==before
    assert access_post(c,'unblock',user).status_code==302
    stale=a.test_client();acknowledge(stale)
    with stale.session_transaction() as sess:sess['user']=user;sess['verified_email']=user['email']
    assert stale.get('/api/catalog').status_code==403
    with sqlite3.connect(a.config['DB']) as db:db.execute('DELETE FROM login_requests')
    assert fresh.post('/auth/email/request',data={'email':user['email']}).status_code==200
    assert fresh.post('/auth/email/verify',data={'code':login_system[2][-1][1]}).status_code==302
    assert fresh.get('/api/catalog').status_code==200
    assert c.get('/admin/access').status_code==200

def test_block_invalidates_outstanding_code_even_after_unblock(login_system,monkeypatch):
    a,c,users=access_system(login_system,monkeypatch)
    user=users['1'];a.extensions['bamboohr'].find_email=lambda email:dict(user)
    client=a.test_client();acknowledge(client)
    assert client.post('/auth/email/request',data={'email':user['email']}).status_code==200
    code=login_system[2][-1][1]
    assert access_post(c,'block',user).status_code==302
    assert access_post(c,'unblock',user).status_code==302
    assert client.post('/auth/email/verify',data={'code':code}).status_code==400

def test_master_signin_preserves_existing_admins_and_is_protected(login_system,monkeypatch):
    import json
    a,c,sent,user=login_system
    monkeypatch.setenv('MASTER_EMAIL',user['email']);monkeypatch.setenv('MASTER_VERIFICATION_CODE','master-secret')
    with sqlite3.connect(a.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins',?)",(json.dumps(['bamboo:cbl:456']),))
    assert request_code(c).status_code==200 and not sent
    assert c.post('/auth/email/verify',data={'code':'wrong'}).status_code==400
    assert c.post('/auth/email/verify',data={'code':'master-secret'}).status_code==302
    with sqlite3.connect(a.config['DB']) as db:
        values=dict(db.execute("SELECT key,value FROM settings WHERE key IN ('admins','owners','master_owner')"))
    assert json.loads(values['admins'])==['bamboo:cbl:456']
    assert json.loads(values['owners'])==[user['sub']]
    assert values['master_owner']==user['sub']
    assert c.get('/admin').status_code==200
    other=dict(user,sub='bamboo:cbl:456',bamboo_id='456',name='Other',email='other@example.com')
    b=a.extensions['bamboohr'];b.admin_candidates=lambda:[user,other];b.employee=lambda id:dict(user if id=='123' else other)
    assert access_post(c,'add_owner',other).status_code==302
    other_client=a.test_client();acknowledge(other_client)
    with other_client.session_transaction() as sess:sess['user']=other;sess['verified_email']=other['email']
    assert access_post(other_client,'remove_owner',user).status_code==400
    assert access_post(other_client,'block',user).status_code==400
    user['active']=False
    def inactive(id):raise ValueError('inactive')
    b.employee=inactive
    assert c.get('/admin').status_code==403

def test_master_code_attempt_limit_and_bamboo_recheck(login_system,monkeypatch):
    a,c,sent,user=login_system
    monkeypatch.setenv('MASTER_EMAIL',user['email']);monkeypatch.setenv('MASTER_VERIFICATION_CODE','master-secret')
    assert request_code(c).status_code==200 and not sent
    for _ in range(5):assert c.post('/auth/email/verify',data={'code':'wrong'}).status_code==400
    assert c.post('/auth/email/verify',data={'code':'master-secret'}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:db.execute('UPDATE login_codes SET attempts=0')
    a.extensions['bamboohr'].employee=lambda id: (_ for _ in ()).throw(ValueError('inactive'))
    assert c.post('/auth/email/verify',data={'code':'master-secret'}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:assert not db.execute("SELECT 1 FROM settings WHERE key='master_owner'").fetchone()

def test_admin_can_block_admin_but_not_manage_roles(login_system,monkeypatch):
    a,c,users=access_system(login_system,monkeypatch)
    assert access_post(c,'add_admin',users['1']).status_code==302
    assert access_post(c,'add_admin',users['2']).status_code==302
    first=a.test_client();second=a.test_client()
    for client,user in [(first,users['1']),(second,users['2'])]:
        acknowledge(client)
        with client.session_transaction() as sess:sess['user']=user;sess['verified_email']=user['email']
    assert access_post(first,'add_owner',users['3']).status_code==403
    assert access_post(first,'block',users['2']).status_code==302
    assert second.get('/admin').status_code==403
    assert access_post(first,'unblock',users['2']).status_code==302
    assert access_post(c,'remove_admin',users['2']).status_code==302

def test_master_config_missing_or_changed_cannot_claim(login_system,monkeypatch):
    a,c,sent,user=login_system
    monkeypatch.setenv('MASTER_EMAIL',user['email'])
    assert request_code(c).status_code==200 and not sent
    assert c.post('/auth/email/verify',data={'code':'anything'}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:
        db.execute('DELETE FROM login_requests')
        db.execute("INSERT INTO settings VALUES('master_owner','bamboo:cbl:different')")
    monkeypatch.setenv('MASTER_VERIFICATION_CODE','master-secret')
    assert request_code(c).status_code==200 and not sent
    assert c.post('/auth/email/verify',data={'code':'master-secret'}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:assert not db.execute("SELECT 1 FROM settings WHERE key='owners'").fetchone()

def test_admin_cannot_block_configured_master_before_first_signin(login_system,monkeypatch):
    a,c,users=access_system(login_system,monkeypatch)
    monkeypatch.setenv('MASTER_EMAIL',users['1']['email'])
    with sqlite3.connect(a.config['DB']) as db:db.execute("DELETE FROM settings WHERE key='master_owner'")
    assert access_post(c,'block',users['1']).status_code==400

def invoice_order_setup(a,c,u,monkeypatch):
    import json,sqlite3
    monkeypatch.setenv('LIVE_ORDERS_ENABLED','true')
    with sqlite3.connect(a.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins',?)",(json.dumps([u['sub']]),))
    data=dict(id='invoice-sale',name='Invoice sale',enabled=True,opens_at='2020-01-01T00:00:00-05:00',closes_at='2099-01-01T00:00:00-05:00',pickup_date='',max_spend_cents=5000000,max_distinct_products=0,max_total_quantity=0,single_payment_threshold_cents=0,payroll_months=['2027-01','2027-02'],allowed_skus=[],product_limits={},payment_methods=['credit'],payment_selection='enforced',enforced_payment_method='credit',order_policy='multiple')
    assert c.post('/admin/sales',json=data).status_code==200
    a.config['SALE_EMAIL_SENDER']=lambda *args:None
    from app.sale_notifications import process_next
    assert process_next(a)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    q=c.post('/api/quote',json={'sale_id':'invoice-sale','items':items}).json
    return dict(request_id='42345678-1234-1234-1234-123456789012',sale_id='invoice-sale',items=items,location='Head Office',authorize=True,quoted_total_cents=q['total_cents'],quote_token=q['quote_token'])

def test_auto_invoice_email_once_after_commit(login_system,monkeypatch):
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch);invoices=[]
    def deliver(order):
        with sqlite3.connect(a.config['DB']) as db:assert db.execute('SELECT 1 FROM orders WHERE id=?',(order['id'],)).fetchone()
        invoices.append(order)
    a.config['INVOICE_EMAIL_SENDER']=deliver
    r=c.post('/api/orders',json=body);assert r.status_code==201 and r.json['invoice_email_status']=='queued'
    from app.sale_notifications import process_next
    assert process_next(a)
    assert c.get('/api/orders').json[0]['invoice_email_status']=='sent'
    assert invoices[0]['document_kind']=='proforma'
    assert invoices[0]['employee']['email']=='marlonl@cbljm.co'
    assert c.post('/api/orders',json=body).status_code==200 and len(invoices)==1
    assert c.post('/api/orders/'+body['request_id']+'/invoice-email',json={}).status_code==409

def test_invoice_delivery_failure_preserves_order(login_system,monkeypatch):
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch)
    def fail(order):raise RuntimeError('SMTP refused')
    a.config['INVOICE_EMAIL_SENDER']=fail
    r=c.post('/api/orders',json=body);assert r.status_code==201 and r.json['invoice_email_status']=='queued'
    from app.sale_notifications import process_next
    assert process_next(a)
    assert c.get('/api/orders').json[0]['invoice_email_status']=='failed'
    assert len(c.get('/api/orders').json)==1

def test_order_department_snapshot_and_unavailable_lookup(login_system,monkeypatch):
    import json
    from app.bamboohr import BambooHRRequestError
    import app.invoice_email as invoice_email
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch)
    def deliver(app,order_id,automatic):
        with sqlite3.connect(app.config['DB']) as db:return json.loads(db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()[0])
    monkeypatch.setattr(invoice_email,'deliver_invoice',deliver)
    b=a.extensions['bamboohr'];b.department=lambda employee_id:'Finance'
    first=c.post('/api/orders',json=body)
    assert first.status_code==201 and first.json['employee']['department']=='Finance'
    assert not first.json['department_lookup_unavailable']
    def unavailable(employee_id):raise BambooHRRequestError('BAMBOOHR_HTTP_403')
    b.department=unavailable
    body['request_id']='52345678-1234-1234-1234-123456789012'
    second=c.post('/api/orders',json=body)
    assert second.status_code==201 and second.json['employee']['department'] is None
    assert second.json['department_lookup_unavailable']
    orders=c.get('/api/orders').json
    assert next(o for o in orders if o['id']==first.json['id'])['employee']['department']=='Finance'
    page=c.get('/admin/reports').get_data(as_text=True)
    assert 'Finance' in page and 'Unknown' in page

def test_invoice_message_contains_pdf_attachment(login_system,monkeypatch):
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch);a.config['INVOICE_EMAIL_SENDER']=lambda order:None
    order=c.post('/api/orders',json=body).json
    import app.invoice_email as module
    messages=[];monkeypatch.setenv('SMTP_FROM','support@propawfm.com');monkeypatch.setattr(module,'send_message',messages.append)
    with a.app_context():module.send_invoice(order)
    msg=messages[0];assert msg['To']=='marlonl@cbljm.co'
    attachment=list(msg.iter_attachments())[0]
    assert attachment.get_filename().endswith('.pdf')
    assert attachment.get_payload(decode=True).startswith(b'%PDF')
    html=msg.get_body(preferencelist=('html',)).get_content()
    assert '3,680.00' in html and '2027-02' in html

def test_invoice_safe_failure_codes():
    import smtplib
    from app.invoice_email import error_code,InvoiceEmailError
    assert error_code(ModuleNotFoundError(name='reportlab'),'pdf')=='REPORTLAB_MISSING'
    assert error_code(smtplib.SMTPAuthenticationError(535,b'private credential response'),'smtp')=='SMTP_AUTH_FAILED'
    assert error_code(smtplib.SMTPDataError(552,b'private provider response'),'smtp')=='SMTP_MESSAGE_REJECTED'
    assert error_code(smtplib.SMTPRecipientsRefused({'private@example.com':'refused'}),'smtp')=='SMTP_RECIPIENT_REFUSED'
    assert error_code(InvoiceEmailError('RECIPIENT_MISSING'))=='RECIPIENT_MISSING'

def test_invoice_error_reason_persisted_and_returned_safely(login_system,monkeypatch):
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch)
    from app.invoice_email import InvoiceEmailError
    def fail(order):raise InvoiceEmailError('SMTP_AUTH_FAILED')
    a.config['INVOICE_EMAIL_SENDER']=fail
    r=c.post('/api/orders',json=body);assert r.status_code==201
    from app.sale_notifications import process_next
    assert process_next(a)
    orders=c.get('/api/orders').json
    assert len(orders)==1 and orders[0]['invoice_email_error_code']=='SMTP_AUTH_FAILED'
    assert 'SMTP_AUTH_FAILED' in str(orders[0])
    assert c.post('/api/orders/'+body['request_id']+'/invoice-email',json={}).status_code==409

def test_successful_email_login_provides_redirect_toast(login_system):
    app,c,sent,user=login_system;request_code(c)
    response=c.post('/auth/email/verify',data={'code':sent[0][1]},follow_redirects=True)
    assert response.status_code==200 and b'Signed in successfully.' in response.data
    assert b'id="page-feedback"' in response.data
