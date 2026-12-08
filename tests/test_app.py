import json, sqlite3
import pytest
from app import create_app
from app.domain import schedule

@pytest.fixture
def system(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','demo')
    monkeypatch.setenv('BOOTSTRAP_TOKEN','test-token')
    app=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'db.sqlite'),'SESSION_FILE_DIR':str(tmp_path/'sessions')})
    c=app.test_client();acknowledge(c);c.post('/auth/demo')
    return app,c

def acknowledge(c):
    return c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes'))

def seed(app):
    with sqlite3.connect(app.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins','[\"DEMO\"]')")

def sale(c,**kw):
    data=dict(id='test-sale',name='Test sale',enabled=True,opens_at='2020-01-01T09:00:00-05:00',closes_at='2099-01-01T16:00:00-05:00',pickup_date='2026-12-20',max_spend_cents=5000000,max_distinct_products=0,max_total_quantity=0,single_payment_threshold_cents=500000,payroll_months=['2027-01','2027-02','2027-03','2027-04'],allowed_skus=[],product_limits={});data.update(kw)
    r=c.post('/admin/sales',json=data);assert r.status_code==200,r.data
    return data

def buy(c,quantity=1,sku='AA583001',uom='Case',key='12345678-1234-1234-1234-123456789012',method=None):
    items=[dict(sku=sku,uom=uom,quantity=quantity)]
    q=c.post('/api/quote',json=dict(items=items,sale_id='test-sale',payment_method=method))
    if q.status_code!=200:return q
    return c.post('/api/orders',json=dict(request_id=key,sale_id='test-sale',payment_method=method,items=items,location='Head Office',authorize=True,quote_token=q.json['quote_token'],quoted_total_cents=q.json['total_cents']))

def test_payments():
    assert len(schedule(500000,['2027-01','2027-02'],500000))==1
    assert [p['amount_cents'] for p in schedule(500001,['a','b','c','d'],500000)]==[125001,125000,125000,125000]

def test_catalog_and_access(system):
    app,c=system
    assert c.get('/api/catalog').json==[]
    assert c.get('/admin').status_code==403
    assert c.get('/setup').status_code==403
    assert c.post('/setup',data={'token':'test-token','admins':'DEMO'}).status_code==403
    c.post('/logout');acknowledge(c);assert c.get('/api/catalog').status_code==401

def test_admin_crud(system):
    app,c=system;seed(app)
    data=dict(sku='TESTSKU',name='Test product',category='Test',prices={'Bottle':12345})
    assert c.post('/admin/products',json=data).status_code==200
    data['prices']['Bottle']=15000
    assert c.post('/admin/products',json=data).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']=='TESTSKU')['prices']['Bottle']==15000
    assert c.post('/admin/products',json={'sku':'TESTSKU','delete':True}).status_code==200
    assert not any(p['sku']=='TESTSKU' for p in c.get('/api/catalog').json)

def test_order_limits_duplicate_and_snapshot(system):
    app,c=system;seed(app);sale(c,max_total_quantity=1)
    r=buy(c);assert r.status_code==201,r.data
    assert r.json['total_cents']==368000
    assert buy(c).status_code==200
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==400
    assert len(c.get('/api/orders').json)==1
    assert c.get('/api/orders').json[0]['lines'][0]['unit_price_cents']==368000

def test_closed_sale_and_money_limits(system):
    app,c=system;seed(app);sale(c,max_spend_cents=100)
    assert buy(c).status_code==400
    sale(c,enabled=False);assert buy(c).status_code==400
    sale(c,product_limits={'AA583001':{'max_quantity':1}})
    assert buy(c,quantity=2).status_code==400
    sale(c,allowed_skus=['BA003414']);assert buy(c).status_code==400

def test_distinct_products_across_orders(system):
    app,c=system;seed(app);sale(c,max_distinct_products=1)
    assert buy(c).status_code==201
    assert buy(c,sku='BA003414',key='22345678-1234-1234-1234-123456789012').status_code==400

@pytest.mark.parametrize('limits,error',[
    ({'max_spend_cents':736000},'spending limit'),
    ({'max_total_quantity':2},'Total quantity limit'),
    ({'product_limits':{'AA583001':{'max_quantity':2}}},'Product quantity limit'),
    ({'product_limits':{'AA583001':{'max_cost_cents':736000}}},'Product spending limit'),
])
def test_multiple_orders_share_sale_limits(system,limits,error):
    app,c=system;seed(app);sale(c,**limits)
    assert buy(c).status_code==201
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==201
    rejected=buy(c,key='32345678-1234-1234-1234-123456789012')
    assert rejected.status_code==400 and error in rejected.json['error']
    assert len(c.get('/api/orders').json)==2

def test_review_checks_limits_again_and_submission_handles_changed_usage(system):
    app,c=system;seed(app);sale(c,max_total_quantity=1)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    review=c.post('/api/quote',json=dict(sale_id='test-sale',items=items,check_limits=True))
    assert review.status_code==200
    assert buy(c).status_code==201
    response=c.post('/api/quote',json=dict(sale_id='test-sale',items=items,check_limits=True))
    assert response.status_code==400 and 'Total quantity limit' in response.json['error']
    response=c.post('/api/orders',json=dict(request_id='22345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=review.json['quote_token'],quoted_total_cents=review.json['total_cents']))
    assert response.status_code==400 and 'Total quantity limit' in response.json['error']

def test_sale_limits_are_per_employee_and_sale(system):
    app,c=system;seed(app);sale(c,max_total_quantity=1)
    assert buy(c).status_code==201
    with c.session_transaction() as sess:sess['user']=dict(sess['user'],sub='OTHER',employee_id='OTHER')
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==201
    with c.session_transaction() as sess:sess['user']=dict(sess['user'],sub='DEMO',employee_id='DEMO-1042')
    sale(c,id='second-sale',max_total_quantity=1)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    review=c.post('/api/quote',json=dict(sale_id='second-sale',items=items,check_limits=True))
    assert review.status_code==200
    result=c.post('/api/orders',json=dict(request_id='32345678-1234-1234-1234-123456789012',sale_id='second-sale',items=items,location='Head Office',authorize=True,quote_token=review.json['quote_token'],quoted_total_cents=review.json['total_cents']))
    assert result.status_code==201

def test_declaration_gates_access_and_preserves_destination(system):
    app,_=system;c=app.test_client()
    response=c.get('/login?from=shop')
    assert response.status_code==302 and response.location.startswith('/declaration?')
    page=c.get(response.location)
    assert b'CBL Staff Shop' in page.data and b'waive their right to an appeal' in page.data
    assert c.get('/api/sales').status_code==403
    assert c.post('/auth/demo').status_code==403
    assert c.post('/declaration',data={'employee':'yes'}).status_code==400
    assert c.get('/api/sales').status_code==403
    response=c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',next='/login?from=shop'))
    assert response.status_code==302 and response.location=='/login?from=shop'
    assert c.post('/auth/demo').status_code==302
    assert c.get('/api/sales').status_code==200
    c.post('/logout')
    assert c.get('/api/sales').status_code==403

def test_declaration_rejects_external_redirects(system):
    app,_=system;c=app.test_client()
    response=c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',next='//example.com'))
    assert response.location=='/'

def test_bad_units_quantities_and_price_change(system):
    app,c=system;seed(app);sale(c)
    assert buy(c,uom='Bottle').status_code==400
    assert buy(c,quantity=-1).status_code==400
    r=c.post('/api/orders',json=dict(request_id='12345678-1234-1234-1234-123456789012',sale_id='test-sale',items=[dict(sku='AA583001',uom='Case',quantity=1)],location='Head Office',authorize=True,quoted_total_cents=1))
    assert r.status_code==400

def test_bootstrap_requires_verified_marlon(system,monkeypatch,tmp_path):
    app,c=system;app.config['DEMO']=False
    roster=tmp_path/'roster.json';roster.write_text(json.dumps([dict(sub='marlon',name='Marlon Lewis',email='marlonl@cbljm.co',active=True,permanent=True,employee_id='M',location='Head Office')]))
    monkeypatch.setenv('ELIGIBLE_EMPLOYEES_FILE',str(roster))
    # Demo mode is captured at app construction: build a separate live app.
    monkeypatch.setenv('APP_MODE','live');monkeypatch.setenv('SECRET_KEY','a'*64)
    live=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'live.sqlite'),'SESSION_FILE_DIR':str(tmp_path/'live-sessions')});lc=live.test_client();acknowledge(lc)
    live.extensions['bamboohr'].employee=lambda employee_id:json.loads(roster.read_text())[0]
    live.extensions['bamboohr'].eligible_users=lambda:json.loads(roster.read_text())
    live.extensions['bamboohr'].admin_candidates=lambda:json.loads(roster.read_text())
    with lc.session_transaction() as sess:sess['user']=json.loads(roster.read_text())[0]
    assert lc.get('/setup').status_code==403
    with lc.session_transaction() as sess:sess['verified_email']='wrong@example.com'
    assert lc.post('/setup',data={'token':'test-token','admins':'marlon'}).status_code==403
    with lc.session_transaction() as sess:sess['verified_email']='marlonl@cbljm.co'
    assert lc.get('/setup').status_code==200
    assert lc.post('/setup',data={'token':'wrong','admins':'marlon'}).status_code==403
    assert lc.post('/setup',data={'token':'test-token'}).status_code==400
    assert lc.post('/setup',data={'token':'test-token','admins':'marlon'}).status_code==302
    assert lc.post('/setup',data={'token':'test-token','admins':'marlon'}).status_code==409


def test_collection_dashboard_and_export(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c)
    r=buy(c);oid=r.json['id']
    assert c.post('/api/orders/'+oid+'/pickup',json={}).status_code==200
    assert 'awaiting verification' in c.get('/api/orders').json[0]['order_status']
    assert c.post('/admin/orders/'+oid,json={'confirm_pickup':True}).status_code==400
    assert c.post('/admin/orders/'+oid,json={'confirm_pickup':True,'collection_signature_reference':'Signed sheet 1 row 2','pc_officer':'Officer A','sales_order_number':'SO-1'}).status_code==200
    assert c.get('/admin/dashboard').status_code==200
    r=c.get('/admin/export.xlsx?sale_id=test-sale');assert r.status_code==200
    wb=load_workbook(BytesIO(r.data));assert wb.sheetnames==['Orders','Order Items','Payroll Schedule','Pickup Sign-off']
    assert wb['Orders']['I2'].value==3680
    assert wb['Pickup Sign-off']['H2'].value is None
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert c.post('/api/orders/'+oid+'/pickup',json={}).status_code==404
    assert c.get('/admin/export.xlsx').status_code==403

def test_stale_quote(system):
    app,c=system;seed(app);sale(c)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    q=c.post('/api/quote',json={'items':items,'sale_id':'test-sale'}).json
    sale(c,payroll_months=['2028-01'])
    r=c.post('/api/orders',json=dict(request_id='12345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=q['quote_token'],quoted_total_cents=q['total_cents']))
    assert r.status_code==400

def test_sale_window_boundaries(system,monkeypatch):
    from datetime import datetime
    import app as module
    app,c=system;seed(app)
    sale(c,opens_at='2026-12-01T09:00:00-05:00',closes_at='2026-12-02T16:00:00-05:00')
    body=dict(items=[dict(sku='AA583001',uom='Case',quantity=1)],sale_id='test-sale')
    monkeypatch.setattr(module,'now',lambda:datetime.fromisoformat('2026-12-01T08:59:59-05:00'))
    assert c.post('/api/quote',json=body).status_code==400
    monkeypatch.setattr(module,'now',lambda:datetime.fromisoformat('2026-12-01T09:00:00-05:00'))
    assert c.post('/api/quote',json=body).status_code==200
    monkeypatch.setattr(module,'now',lambda:datetime.fromisoformat('2026-12-02T16:00:00-05:00'))
    assert c.post('/api/quote',json=body).status_code==400

def test_csrf_is_required(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','demo')
    app=create_app({'TESTING':True,'DB':str(tmp_path/'csrf.sqlite'),'SESSION_FILE_DIR':str(tmp_path/'sessions')})
    c=app.test_client()
    assert c.post('/auth/demo').status_code==400
    assert acknowledge(c).status_code==400
    import re
    page=c.get('/declaration')
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    assert c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',csrf_token=token)).status_code==302


@pytest.mark.parametrize('months',range(1,7))
def test_credit_one_to_six_months(system,months):
    app,c=system;seed(app)
    sale(c,payment_methods=['credit'],payment_selection='enforced',enforced_payment_method='credit',single_payment_threshold_cents=0,payroll_months=['2027-%02d'%i for i in range(1,months+1)])
    r=buy(c,quantity=2);assert r.status_code==201,r.data
    assert len(r.json['payments'])==months
    assert sum(p['amount_cents'] for p in r.json['payments'])==r.json['total_cents']
    assert r.json['payment_method']=='credit'

def test_cod_enforced_and_recorded(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app)
    sale(c,payment_methods=['credit','cod'],payment_selection='enforced',enforced_payment_method='cod')
    assert buy(c,method='credit').status_code==400
    r=buy(c,method='cod');assert r.status_code==201,r.data
    assert r.json['payments']==[]
    assert 'deduct' not in r.json['authorization'].lower()
    assert r.json['payroll_status']=='Not applicable - COD'
    oid=r.json['id']
    assert c.post('/admin/orders/'+oid,json={'cod_payment_received':True}).status_code==400
    assert c.post('/admin/orders/'+oid,json={'cod_payment_received':True,'payment_reference':'Receipt 123'}).json['payment_status']=='COD received'
    assert not c.get('/api/orders').json[0].get('pickup_confirmed_at')
    wb=load_workbook(BytesIO(c.get('/admin/export.xlsx').data))
    assert wb['Payroll Schedule'].max_row==1
    assert wb['Orders']['U2'].value=='cod'
    assert wb['Pickup Sign-off']['L2'].value=='cod'

def test_employee_payment_choice_and_quote_binding(system):
    app,c=system;seed(app)
    sale(c,payment_methods=['credit','cod'],payment_selection='employee_choice',enforced_payment_method='credit')
    assert buy(c).status_code==400
    assert buy(c,method='cod').status_code==201
    assert buy(c,method='credit',key='22345678-1234-1234-1234-123456789012').status_code==201
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    q=c.post('/api/quote',json=dict(items=items,sale_id='test-sale',payment_method='cod')).json
    r=c.post('/api/orders',json=dict(request_id='32345678-1234-1234-1234-123456789012',items=items,sale_id='test-sale',payment_method='credit',quote_token=q['quote_token'],quoted_total_cents=q['total_cents'],authorize=True,location='Head Office'))
    assert r.status_code==400

def test_tenure_missing_short_and_exact(system,monkeypatch):
    from datetime import datetime
    import app as module
    app,c=system;seed(app);sale(c,minimum_tenure_months=3)
    monkeypatch.setattr(module,'now',lambda:datetime.fromisoformat('2026-11-26T12:00:00-05:00'))
    assert buy(c).status_code==400
    with c.session_transaction() as sess:
        user=dict(sess['user']);user['hire_date']='2026-08-27';sess['user']=user
    assert buy(c).status_code==400
    with c.session_transaction() as sess:
        user=dict(sess['user']);user['hire_date']='2026-08-26';sess['user']=user
    assert buy(c).status_code==201

def test_tenure_calendar_month_end():
    from app.domain import completed_months
    from datetime import date
    assert completed_months('2026-01-31',date(2026,2,28))==1
    assert completed_months('2026-01-31',date(2026,2,27))==0
    with pytest.raises(ValueError):completed_months('2027-01-01',date(2026,2,28))

def test_quantity_only_sale(system):
    app,c=system;seed(app);sale(c,max_spend_cents=0,max_total_quantity=1)
    assert buy(c).status_code==201
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==400

def test_invalid_terms_and_duration(system):
    app,c=system;seed(app);base=sale(c)
    for changes in [dict(payroll_months=['2027-%02d'%i for i in range(1,8)]),dict(payroll_months=['2027-01','2027-03']),dict(payment_methods=[]),dict(payment_methods=['cod'],enforced_payment_method='credit'),dict(minimum_tenure_months=-1),dict(minimum_tenure_months=1.5),dict(max_spend_cents=0,max_distinct_products=0,max_total_quantity=0)]:
        assert c.post('/admin/sales',json=dict(base,**changes)).status_code==400

def test_bundled_pcj_assets_and_admin_edit(system):
    from pathlib import Path
    app,c=system;seed(app)
    catalog=c.get('/api/catalog').json
    matched=[p for p in catalog if p.get('image_origin')=='supplied_pcj_portfolio']
    assert len(matched)==72
    for product in matched:
        assert (Path(app.root_path)/product['image'].lstrip('/')).is_file()
    p=next(p for p in matched if p['sku']=='AA583001')
    assert c.get(p['image']).status_code==200
    assert c.post('/admin/products',json=p).status_code==200
    p['image']='/static/products/../../.env'
    assert c.post('/admin/products',json=p).status_code==400

def test_employee_delete_is_audited_and_releases_unprocessed_limit(system):
    app,c=system;seed(app);sale(c,max_total_quantity=1);r=buy(c);oid=r.json['id']
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[\"OTHER_ADMIN\"]' WHERE key='admins'")
    r=c.post('/api/orders/'+oid+'/delete',json={'reason':'Ordered wrong product'})
    assert r.status_code==200 and r.json['deleted_by']=='DEMO'
    assert not r.json['deletion_requires_reconciliation']
    assert c.get('/api/orders').json==[]
    assert c.get('/api/orders?view=all').json[0]['order_status']=='Deleted'
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==201
    assert c.post('/api/orders/'+oid+'/delete',json={}).status_code==200
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='delete_order'").fetchone()[0]==1

def test_delete_access_and_admin_other_order(system):
    app,c=system;seed(app);sale(c);oid=buy(c).json['id']
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other Employee'}
    assert c.post('/api/orders/'+oid+'/delete',json={}).status_code==404
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[\"OTHER\"]' WHERE key='admins'")
    assert c.post('/api/orders/'+oid+'/delete',json={}).status_code==200
    assert c.get('/admin/dashboard?view=deleted').status_code==200

def test_processed_deletion_retains_limit_and_cannot_be_updated(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c,max_total_quantity=1);oid=buy(c).json['id']
    c.post('/api/orders/'+oid+'/pickup',json={})
    r=c.post('/api/orders/'+oid+'/delete',json={});assert r.json['deletion_requires_reconciliation']
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==400
    assert c.post('/api/orders/'+oid+'/pickup',json={}).status_code==409
    assert c.post('/admin/orders/'+oid,json={'sales_order_number':'X'}).status_code==409
    wb=load_workbook(BytesIO(c.get('/admin/export.xlsx?view=deleted').data))
    assert wb['Orders'].max_row==2 and wb['Orders']['J2'].value=='Deleted'
    assert wb['Pickup Sign-off'].max_row==1 and wb['Payroll Schedule'].max_row==1
    assert b'DELETED' in c.get('/orders/'+oid+'/invoice').data

def test_invoice_ownership_and_order_terms(system):
    app,c=system;seed(app);sale(c);r=buy(c);oid=r.json['id']
    page=c.get('/orders/'+oid+'/invoice');assert page.status_code==200
    assert b'Order invoice' in page.data and b'AA583001' in page.data and b'3,680.00' in page.data
    assert b'2027-01' in page.data and b'not proof of payment' in page.data
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert c.get('/orders/'+oid+'/invoice').status_code==404
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[\"OTHER\"]' WHERE key='admins'")
    assert c.get('/orders/'+oid+'/invoice').status_code==200

def test_product_limit_form_has_structured_rows(system):
    app,c=system;seed(app)
    page=c.get('/admin');assert page.status_code==200
    assert b'Add product limit' in page.data and b'id="limitrows"' in page.data
    assert b'<textarea name="product_limits"' not in page.data

def test_pdf_invoice_download_and_deleted_watermark(system):
    import fitz
    app,c=system;seed(app);sale(c);oid=buy(c).json['id']
    r=c.get('/orders/'+oid+'/invoice.pdf');assert r.status_code==200 and r.mimetype=='application/pdf'
    doc=fitz.open(stream=r.data,filetype='pdf');text=''.join(p.get_text() for p in doc)
    assert '3,680.00' in text and '2027-01' in text and 'AA583001' in text
    c.post('/api/orders/'+oid+'/delete',json={})
    r=c.get('/orders/'+oid+'/invoice.pdf');doc=fitz.open(stream=r.data,filetype='pdf')
    assert 'DELETED' in ''.join(p.get_text() for p in doc)
    with c.session_transaction() as sess:sess['user']={'sub':'UNRELATED','name':'Unrelated'}
    assert c.get('/orders/'+oid+'/invoice.pdf').status_code==404


def test_employee_catalog_requires_open_selected_sale(system):
    app,c=system;seed(app);sale(c,allowed_skus=['AA583001'])
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[\"OTHER_ADMIN\"]' WHERE key='admins'")
    assert c.get('/api/catalog').json==[]
    assert c.get('/api/catalog?sale_id=unknown').status_code==400
    r=c.get('/api/catalog?sale_id=test-sale');assert r.status_code==200
    assert [p['sku'] for p in r.json]==['AA583001']
    items=[dict(sku='BA003414',uom='Case',quantity=1)]
    assert c.post('/api/quote',json={'items':items,'sale_id':'test-sale'}).status_code==400

def test_catalog_rejects_disabled_future_expired_and_tenure(system):
    app,c=system;seed(app)
    for changes in [dict(enabled=False),dict(opens_at='2098-01-01T00:00:00-05:00'),dict(closes_at='2020-02-01T00:00:00-05:00'),dict(minimum_tenure_months=3)]:
        sale(c,**changes)
        r=c.get('/api/catalog?sale_id=test-sale');assert r.status_code==400
        assert isinstance(r.json,dict) and 'error' in r.json

def test_shop_initially_hides_product_area(system):
    app,c=system
    r=c.get('/');assert r.status_code==200
    assert b'id="catalogarea" class="hidden"' in r.data
    assert b'Select an open sale to view products.' in r.data

def test_sale_category_selection_filters_shop_and_quotes(system):
    app,c=system;seed(app)
    saved=sale(c,product_selection_mode='categories',selected_categories=['Brewed','Spirits'])
    r=c.get('/api/catalog?sale_id=test-sale');assert r.status_code==200
    assert len(r.json)==96
    assert {p['category'] for p in r.json}=={'BREWED','SPIRITS'}
    assert buy(c,sku='AA583001').status_code==400
    assert buy(c,sku='BA003414').status_code==201
    sale(c,product_selection_mode='categories',selected_categories=['CSD'])
    assert {p['category'] for p in c.get('/api/catalog?sale_id=test-sale').json}=={'CSD'}

def test_sale_specific_selection_and_all_mode(system):
    app,c=system;seed(app)
    sale(c,product_selection_mode='products',allowed_skus=['AA583001','BA003414'])
    assert {p['sku'] for p in c.get('/api/catalog?sale_id=test-sale').json}=={'AA583001','BA003414'}
    assert buy(c,sku='BA008104').status_code==400
    sale(c,product_selection_mode='all',allowed_skus=['AA583001'])
    assert len(c.get('/api/catalog?sale_id=test-sale').json)==202

def test_sale_selection_validation_and_legacy(system):
    app,c=system;seed(app);base=sale(c)
    for changes in [dict(product_selection_mode='products',allowed_skus=[]),dict(product_selection_mode='products',allowed_skus=['NO_SUCH_PRODUCT']),dict(product_selection_mode='categories',selected_categories=[]),dict(product_selection_mode='categories',selected_categories=['INVALID']),dict(product_selection_mode='categories',selected_categories='CSD'),dict(product_selection_mode='unknown')]:
        assert c.post('/admin/sales',json=dict(base,**changes)).status_code==400
    sale(c,allowed_skus=['AA583001'])
    assert [p['sku'] for p in c.get('/api/catalog?sale_id=test-sale').json]==['AA583001']
    assert b'Included material codes' not in c.get('/admin').data
    assert b'Choose specific products' in c.get('/admin').data

def test_category_sale_dynamically_includes_new_matching_products(system):
    app,c=system;seed(app);sale(c,product_selection_mode='categories',selected_categories=['CSD'])
    assert c.post('/admin/products',json=dict(sku='NEWCSD',name='New CSD product',category='CSD',prices={'Case':10000})).status_code==200
    assert c.post('/admin/products',json=dict(sku='NEWNCSD',name='New NCSD product',category='NCSD',prices={'Case':10000})).status_code==200
    skus={p['sku'] for p in c.get('/api/catalog?sale_id=test-sale').json}
    assert 'NEWCSD' in skus and 'NEWNCSD' not in skus
