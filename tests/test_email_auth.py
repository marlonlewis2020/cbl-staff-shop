import sqlite3
import pytest
from app import create_app
from test_app import acknowledge

@pytest.fixture
def login_system(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','live');monkeypatch.setenv('SECRET_KEY','c'*64)
    delivered=[]
    app=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'db'),'SESSION_FILE_DIR':str(tmp_path/'sessions'),'EMAIL_CODE_SENDER':lambda email,code:delivered.append((email,code))})
    user=dict(sub='bamboo:cbl:123',bamboo_id='123',employee_id='EMP123',name='Marlon Lewis',email='marlonl@cbljm.co',location='Head Office',active=True,permanent=True,hire_date='2024-07-01')
    b=app.extensions['bamboohr']
    def find(email):
        if email!=user['email']:raise ValueError('not eligible')
        return dict(user)
    b.find_email=find;b.employee=lambda id:dict(user);b.eligible_users=lambda:[dict(user)];b.admin_candidates=lambda:[dict(user)]
    client=app.test_client();acknowledge(client)
    return app,client,delivered,user

def request_code(c):return c.post('/auth/email/request',data={'email':'marlonl@cbljm.co'})

def test_code_delivery_single_use_session_and_bootstrap(login_system):
    a,c,sent,u=login_system
    assert request_code(c).status_code==200
    assert len(sent)==1 and len(sent[0][1])==6
    code=sent[0][1]
    with sqlite3.connect(a.config['DB']) as db:
        row=db.execute('SELECT digest FROM login_codes').fetchone()
        assert code not in row[0]
    assert c.post('/auth/email/verify',data={'code':code}).status_code==302
    assert c.get('/api/catalog').status_code==200
    assert c.get('/setup').status_code==200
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

def test_missing_eligibility_fields_fail_closed(monkeypatch):
    from app.bamboohr import BambooHR
    b=BambooHR();monkeypatch.setattr(b,'get',lambda *args,**kwargs:dict(id='123',status='Active',workEmail='x@example.com'))
    with pytest.raises(ValueError):b.employee('123')

def test_eligibility_diagnostics_are_specific_and_safe(monkeypatch):
    from app.bamboohr import BambooHR, EligibilityError, failure_code
    b=BambooHR()
    record=dict(id='1',firstName='Marlon',lastName='Lewis',status='Active',workEmail='marlonl@cbljm.co',employmentHistoryStatus='Contract')
    monkeypatch.setattr(b,'get',lambda *a,**kw:record)
    with pytest.raises(EligibilityError) as e:b.employee('1')
    assert failure_code(e.value)=='PERMANENT_VALUE_MISMATCH'
    record.pop('employmentHistoryStatus')
    with pytest.raises(EligibilityError) as e:b.employee('1')
    assert failure_code(e.value)=='PERMANENT_FIELD_UNAVAILABLE'
    assert failure_code(RuntimeError('password=secret'))=='UNEXPECTED_LOOKUP_ERROR'
    monkeypatch.setattr(b,'directory',lambda:[{'id':'1','displayName':'Marlon Lewis'}])
    with pytest.raises(EligibilityError) as e:b.find_email('marlonl@cbljm.co')
    assert failure_code(e.value)=='DIRECTORY_EMAIL_UNAVAILABLE'

def test_setup_loads_one_directory_without_checking_all_employees(login_system):
    a,c,sent,u=login_system;request_code(c)
    c.post('/auth/email/verify',data={'code':sent[0][1]})
    b=a.extensions['bamboohr'];counts={'directory':0,'employee':0}
    candidates=[dict(sub='bamboo:cbl:other'+str(i),bamboo_id='other'+str(i),name='Employee '+str(i),email='user'+str(i)+'@example.com') for i in range(500)]+[dict(u)]
    def directory():counts['directory']+=1;return candidates
    def employee(id):counts['employee']+=1;return dict(u)
    b.admin_candidates=directory;b.employee=employee
    assert c.get('/setup').status_code==200
    assert counts=={'directory':1,'employee':1}  # Only Marlon's session is reverified.

def test_setup_only_validates_selected_admin_and_rejects_ineligible(login_system,monkeypatch):
    a,c,sent,u=login_system;monkeypatch.setenv('BOOTSTRAP_TOKEN','private-setup-token');request_code(c)
    c.post('/auth/email/verify',data={'code':sent[0][1]})
    other=dict(u,sub='bamboo:cbl:456',bamboo_id='456',email='other@example.com',name='Other Employee')
    b=a.extensions['bamboohr'];b.admin_candidates=lambda:[dict(u),other]
    calls=[]
    def employee(id):
        calls.append(id)
        if id=='456':raise ValueError('not permanent')
        return dict(u)
    b.employee=employee
    assert c.post('/setup',data={'token':'private-setup-token','admins':other['sub']}).status_code==400
    with sqlite3.connect(a.config['DB']) as db:assert db.execute("SELECT value FROM settings WHERE key='admins'").fetchone() is None
    assert calls==['123','456']
    calls.clear()
    assert c.post('/setup',data={'token':'private-setup-token','admins':u['sub']}).status_code==302
    assert calls==['123']

def invoice_order_setup(a,c,u,monkeypatch):
    import json,sqlite3
    monkeypatch.setenv('LIVE_ORDERS_ENABLED','true')
    with sqlite3.connect(a.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins',?)",(json.dumps([u['sub']]),))
    data=dict(id='invoice-sale',name='Invoice sale',enabled=True,opens_at='2020-01-01T00:00:00-05:00',closes_at='2099-01-01T00:00:00-05:00',pickup_date='',max_spend_cents=5000000,max_distinct_products=0,max_total_quantity=0,single_payment_threshold_cents=0,payroll_months=['2027-01','2027-02'],allowed_skus=[],product_limits={},payment_methods=['credit'],payment_selection='enforced',enforced_payment_method='credit')
    assert c.post('/admin/sales',json=data).status_code==200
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
    r=c.post('/api/orders',json=body);assert r.status_code==201 and r.json['invoice_email_status']=='sent'
    assert invoices[0]['employee']['email']=='marlonl@cbljm.co'
    assert c.post('/api/orders',json=body).status_code==200 and len(invoices)==1
    assert c.post('/api/orders/'+body['request_id']+'/invoice-email',json={}).status_code==429

def test_invoice_delivery_failure_preserves_order(login_system,monkeypatch):
    a,c,sent,u=login_system;request_code(c);c.post('/auth/email/verify',data={'code':sent[0][1]})
    body=invoice_order_setup(a,c,u,monkeypatch)
    def fail(order):raise RuntimeError('SMTP refused')
    a.config['INVOICE_EMAIL_SENDER']=fail
    r=c.post('/api/orders',json=body);assert r.status_code==201 and r.json['invoice_email_status']=='failed'
    assert len(c.get('/api/orders').json)==1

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
    assert r.json['invoice_email_error_code']=='SMTP_AUTH_FAILED'
    import json
    with sqlite3.connect(a.config['DB']) as db:
        saved=json.loads(db.execute('SELECT payload FROM orders WHERE id=?',(body['request_id'],)).fetchone()[0]);saved['invoice_email_attempt_epoch']=0
        db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(saved),body['request_id']))
    r=c.post('/api/orders/'+body['request_id']+'/invoice-email',json={})
    assert r.status_code==502 and r.json['error_code']=='SMTP_AUTH_FAILED'
    assert 'password' in r.json['error'] and len(c.get('/api/orders').json)==1

def test_successful_email_login_provides_redirect_toast(login_system):
    app,c,sent,user=login_system;request_code(c)
    response=c.post('/auth/email/verify',data={'code':sent[0][1]},follow_redirects=True)
    assert response.status_code==200 and b'Signed in successfully.' in response.data
    assert b'id="page-feedback"' in response.data
