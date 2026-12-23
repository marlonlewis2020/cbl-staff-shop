import json, sqlite3
import pytest
from app import create_app
from app.domain import schedule

@pytest.fixture
def system(tmp_path,monkeypatch):
    monkeypatch.setenv('APP_MODE','demo')
    monkeypatch.setenv('BOOTSTRAP_TOKEN','test-token')
    app=create_app({'TESTING':True,'WTF_CSRF_ENABLED':False,'DB':str(tmp_path/'db.sqlite'),'SESSION_CACHE_DIR':str(tmp_path/'sessions')})
    c=app.test_client();acknowledge(c);c.post('/auth/demo')
    return app,c

def acknowledge(c):
    return c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes'))

def test_existing_filesystem_session_survives_backend_migration(system):
    from cachelib import FileSystemCache
    from app import DECLARATION_VERSION
    app,_=system
    legacy_cache=FileSystemCache(app.config['SESSION_CACHE_DIR'],threshold=500,mode=0o600)
    sid='legacy-session-id'
    legacy_cache.set('session:'+sid,dict(_permanent=True,declaration_version=DECLARATION_VERSION,user=dict(sub='DEMO',name='Alex Morgan')),timeout=1800)
    client=app.test_client();client.set_cookie('session',sid)
    assert client.get('/api/orders').status_code==200
    client.post('/logout')
    saved=legacy_cache.get('session:'+sid)
    assert 'user' not in saved and 'declaration_version' not in saved
    assert client.get('/api/orders').status_code==401

def seed(app):
    with sqlite3.connect(app.config['DB']) as db:db.execute("INSERT INTO settings VALUES('admins','[\"DEMO\"]')")

def sale(c,**kw):
    data=dict(id='test-sale',name='Test sale',enabled=True,opens_at='2020-01-01T09:00:00-05:00',closes_at='2099-01-01T16:00:00-05:00',pickup_date='2026-12-20',max_spend_cents=5000000,max_distinct_products=0,max_total_quantity=0,single_payment_threshold_cents=500000,payroll_months=['2027-01','2027-02','2027-03','2027-04'],allowed_skus=[],product_limits={},order_policy='multiple');data.update(kw)
    r=c.post('/admin/sales',json=data);assert r.status_code==200,r.data
    return data

def buy(c,quantity=1,sku='AA583001',uom='Case',key='12345678-1234-1234-1234-123456789012',method=None):
    items=[dict(sku=sku,uom=uom,quantity=quantity)]
    q=c.post('/api/quote',json=dict(items=items,sale_id='test-sale',payment_method=method))
    if q.status_code!=200:return q
    return c.post('/api/orders',json=dict(request_id=key,sale_id='test-sale',payment_method=method,items=items,location='Head Office',authorize=True,quote_token=q.json['quote_token'],quoted_total_cents=q.json['total_cents']))

def approve_purchase(c,order):
    response=c.post('/admin/orders/'+order['id']+'/review',json={
        'version':order['order_version'],'action':'approve','reason':'Warehouse checked',
        'lines':[dict(line_id=line['line_id'],quantity=line['quantity']) for line in order['lines']]})
    assert response.status_code==200,response.json
    return response.json

def test_payments():
    assert len(schedule(500000,['2027-01','2027-02'],500000))==1
    assert [p['amount_cents'] for p in schedule(500001,['a','b','c','d'],500000)]==[125001,125000,125000,125000]

def test_catalog_and_access(system):
    app,c=system
    assert c.get('/api/catalog').json==[]
    assert c.get('/admin').status_code==403
    assert c.get('/setup').status_code==410
    assert c.post('/setup',data={'token':'test-token','admins':'DEMO'}).status_code==410
    c.post('/logout');assert c.get('/api/catalog').status_code==401

def test_navigation_is_admin_only_and_signout_is_available(system):
    app,c=system;seed(app);sale(c);oid=buy(c).json['id']
    def nav(response):
        return response.data.split(b'<nav class="site-nav"',1)[1].split(b'</nav>',1)[0]
    for path in ['/', '/admin/reports', '/orders/'+oid+'/invoice']:
        navigation=nav(c.get(path))
        assert b'href="/admin/reports"' in navigation
        dropdown=navigation.split(b'<details class="nav-admin">',1)[1].split(b'</details>',1)[0]
        for href in [b'/admin',b'/admin/reports',b'/admin/access',b'/admin/change-requests']:
            assert b'href="'+href+b'"' in dropdown
        assert b'action="/logout" method="post"' in navigation and b'Sign out' in navigation
    for path in ['/admin','/admin/reports','/admin/access','/admin/change-requests']:
        navigation=nav(c.get(path))
        assert b'nav-admin-toggle is-current' in navigation
        assert b'href="'+path.encode()+b'" aria-current="page"' in navigation
        assert navigation.count(b'aria-current="page"')==1
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[]' WHERE key='admins'")
    for path in ['/', '/orders/'+oid+'/invoice', '/admin/reports']:
        response=c.get(path)
        if path=='/admin/reports':assert response.status_code==403
        navigation=nav(response)
        assert b'href="/admin/reports"' not in navigation and b'href="/admin"' not in navigation
        assert b'nav-admin' not in navigation
        assert b'Sign out' in navigation
    c.post('/logout')
    acknowledge(c)
    navigation=nav(c.get('/'))
    assert b'Sign out' not in navigation and b'href="/admin/reports"' not in navigation

def test_shop_family_filter_and_separate_order_page(system):
    from html.parser import HTMLParser
    app,c=system;seed(app);sale(c);order=buy(c).json
    class Tags(HTMLParser):
        def __init__(self):super().__init__();self.tags=[]
        def handle_starttag(self,tag,attrs):self.tags.append((tag,dict(attrs)))
    shop=c.get('/').get_data(as_text=True)
    tags=Tags();tags.feed(shop)
    details=next(attrs for tag,attrs in tags.tags if tag=='details' and attrs.get('id')=='familyfiltersection')
    assert 'open' not in details and 'hidden' in details
    assert 'id="history"' not in shop and 'href="/my-orders"' in shop
    page=c.get('/my-orders')
    assert page.status_code==200 and b'<h1>My orders</h1>' in page.data
    assert b'id="history"' in page.data and b'id="showdeleted"' in page.data
    assert b'/static/my-orders.js' in page.data and b'id="catalogarea"' not in page.data
    assert c.get('/api/orders').json[0]['id']==order['id']
    c.post('/logout')
    assert c.get('/my-orders').status_code==302 and c.get('/my-orders').location=='/'

def test_navigation_signout_uses_csrf(system):
    import re
    app,c=system;app.config['WTF_CSRF_ENABLED']=True
    page=c.get('/')
    nav=page.data.split(b'<nav class="site-nav"',1)[1].split(b'</nav>',1)[0]
    token=re.search(rb'name="csrf_token" value="([^"]+)"',nav).group(1).decode()
    assert c.post('/logout').status_code==400
    assert c.get('/api/orders').status_code==200
    assert c.post('/logout',data={'csrf_token':token}).status_code==302
    assert c.get('/api/orders').status_code==401

def test_owner_database_backup_and_full_restore(system):
    from io import BytesIO
    app,c=system;seed(app);sale(c);order=buy(c).json
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("INSERT INTO settings VALUES('owners',?)",(json.dumps(['DEMO']),))
        db.execute("UPDATE settings SET value=? WHERE key='admins'",(json.dumps(['DEMO','OTHER']),))
        db.execute("INSERT INTO notification_jobs VALUES(?,?,?,?,?,?,?,?,?)",('job','test-sale','employees','DEMO','2026','2026','queued','{}','{}'))
        db.execute("INSERT INTO pickup_response_tokens(id,order_id,revoked) VALUES('token','order',0)")
        db.execute("INSERT INTO login_codes(id,email) VALUES('old-code','user@example.com')")
    other=app.test_client();acknowledge(other)
    with other.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert other.get('/admin/database/backup').status_code==403
    assert other.post('/admin/database/restore',data={}).status_code==403
    assert b'Database backup and restore' not in other.get('/admin/access').data
    assert b'Database backup and restore' in c.get('/admin/access').data
    app.config['WTF_CSRF_ENABLED']=True
    assert c.post('/admin/database/restore',data={}).status_code==400
    app.config['WTF_CSRF_ENABLED']=False
    response=c.get('/admin/database/backup')
    assert response.status_code==200 and response.data.startswith(b'SQLite format 3\x00')
    with sqlite3.connect(app.config['DB']) as db:
        db.execute("DELETE FROM sales WHERE id='test-sale'")
        db.execute("DELETE FROM orders WHERE id=?",(order['id'],))
        db.execute("INSERT INTO sales VALUES('new-sale','{}')")
        db.execute("UPDATE settings SET value=? WHERE key='owners'",(json.dumps(['DEMO','OTHER']),))
    stale=app.test_client();acknowledge(stale);stale.post('/auth/demo')
    body={'confirmation':'RESTORE','backup':(BytesIO(response.data),'backup.sqlite')}
    restored=c.post('/admin/database/restore',data=body,content_type='multipart/form-data')
    assert restored.status_code==302 and restored.location=='/'
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute('SELECT id FROM sales').fetchall()==[('test-sale',)]
        assert db.execute('SELECT id FROM orders').fetchall()==[(order['id'],)]
        assert json.loads(db.execute("SELECT value FROM settings WHERE key='owners'").fetchone()[0])==['DEMO']
        assert db.execute("SELECT status FROM notification_jobs WHERE id='job'").fetchone()[0]=='skipped'
        assert db.execute("SELECT revoked FROM pickup_response_tokens WHERE id='token'").fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM login_codes').fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='restore_database'").fetchone()[0]==1
    assert stale.get('/api/orders').status_code==401
    assert other.get('/admin/access').status_code==302
    assert c.get('/admin/access').status_code==302
    acknowledge(stale)
    assert stale.post('/auth/demo').status_code==302
    assert stale.get('/admin/access').status_code==200

def test_database_restore_rejects_bad_backups_and_busy_system(system,tmp_path,monkeypatch):
    from io import BytesIO
    import app.database_backup as backup_module
    app,c=system;seed(app);sale(c)
    with sqlite3.connect(app.config['DB']) as db:db.execute("INSERT INTO settings VALUES('owners',?)",(json.dumps(['DEMO']),))
    backup=c.get('/admin/database/backup').data
    def restore(data,confirmation='RESTORE'):
        return c.post('/admin/database/restore',data={'confirmation':confirmation,'backup':(BytesIO(data),'backup.sqlite')},content_type='multipart/form-data')
    assert restore(backup,'wrong').status_code==400
    assert restore(b'not a database').status_code==400
    path=tmp_path/'incompatible.sqlite';path.write_bytes(backup)
    with sqlite3.connect(path) as db:db.execute('DROP TABLE orders')
    assert restore(path.read_bytes()).status_code==400
    activity=app.extensions['database_activity'];assert activity.enter()
    try:assert restore(backup).status_code==503
    finally:activity.leave()
    assert activity.enter(restore=True)
    try:assert c.get('/api/orders').status_code==503
    finally:activity.leave(restore=True)
    monkeypatch.setattr(backup_module,'MAX_DATABASE_BYTES',128)
    assert restore(b'x'*129).status_code==413
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute("SELECT id FROM sales").fetchall()==[('test-sale',)]
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='restore_database'").fetchone()[0]==0
def test_expired_session_redirects_pages_and_preserves_api_errors(system):
    import re
    app,c=system;seed(app);app.config['WTF_CSRF_ENABLED']=True
    page=c.get('/admin')
    token=re.search(rb'<meta name="csrf-token" content="([^"]+)"',page.data).group(1).decode()
    with c.session_transaction() as sess:sess.clear()
    for path in ['/admin','/admin/reports','/admin/export.xlsx','/orders/123/invoice','/auth/microsoft/callback']:
        response=c.get(path)
        assert response.status_code==302 and response.location=='/'
    response=c.post('/admin/access',data={'csrf_token':token,'subject':'DEMO','action':'block'})
    assert response.status_code==302 and response.location=='/'
    response=c.get('/')
    assert response.status_code==302 and response.location.startswith('/declaration?')
    declaration=c.get(response.location)
    token=re.search(rb'name="csrf_token" value="([^"]+)"',declaration.data).group(1).decode()
    assert c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',csrf_token=token)).status_code==302
    home=c.get('/').get_data(as_text=True)
    assert 'Your session has ended. Please sign in again.' in home
    for response in [
        c.get('/api/sales'),
        c.post('/api/orders',json={},headers={'X-CSRFToken':token}),
        c.get('/admin/export.xlsx',headers={'X-Requested-With':'XMLHttpRequest'}),
        c.post('/admin/products/import',data={'csrf_token':token},headers={'X-Requested-With':'XMLHttpRequest'}),
    ]:
        assert response.status_code==401 and response.json['error_code']=='SESSION_EXPIRED'
    assert c.get('/login').status_code==200

def test_admin_crud(system):
    app,c=system;seed(app)
    data=dict(sku='TESTSKU',name='Test product',category='Test',prices={'Bottle':12345})
    assert c.post('/admin/products',json=data).status_code==200
    data['prices']['Bottle']=15000
    assert c.post('/admin/products',json=data).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']=='TESTSKU')['prices']['Bottle']==15000
    assert c.post('/admin/products',json={'sku':'TESTSKU','delete':True}).status_code==200
    assert not any(p['sku']=='TESTSKU' for p in c.get('/api/catalog').json)

def product_workbook(c):
    from io import BytesIO
    from openpyxl import load_workbook
    response=c.get('/admin/products.xlsx')
    assert response.status_code==200
    return load_workbook(BytesIO(response.data))

def upload_products(c,book):
    from io import BytesIO
    stream=BytesIO();book.save(stream);stream.seek(0)
    return c.post('/admin/products/import',data={'file':(stream,'products.xlsx')})

def workbook_row(book,sku):
    sheet=book['Products']
    return next(row for row in sheet.iter_rows(min_row=2) if row[0].value==sku)

def test_product_workbook_unchanged_and_omitted_rows_are_untouched(system):
    app,c=system;seed(app)
    with sqlite3.connect(app.config['DB']) as db:
        before=db.execute('SELECT sku,payload,deleted FROM products ORDER BY sku').fetchall()
    book=product_workbook(c)
    book['Products'].delete_rows(2)
    response=upload_products(c,book)
    assert response.status_code==200,response.json
    assert response.json['updated']==0
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute('SELECT sku,payload,deleted FROM products ORDER BY sku').fetchall()==before
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='save_product'").fetchone()[0]==0

def test_product_workbook_creates_updates_and_reactivates(system):
    app,c=system;seed(app);sale(c)
    order=buy(c);assert order.status_code==201
    old_line=order.json['lines'][0]
    book=product_workbook(c)
    row=workbook_row(book,'AA583001')
    row[1].value='Updated description';row[8].value=1234.56;row[13].value='Yes'
    sheet=book['Products']
    new=[cell.value for cell in row];new[0]='NEW-EXCEL';new[1]='New drink';new[3]='New family';new[5]='Mango';new[13]='No'
    sheet.append(new)
    result=upload_products(c,book)
    assert result.status_code==200,result.json
    assert result.json['updated']==2
    assert not any(p['sku']=='AA583001' for p in c.get('/api/catalog').json)
    created=next(p for p in c.get('/api/catalog').json if p['sku']=='NEW-EXCEL')
    assert created['family']=='New family' and created['flavour']=='Mango' and created['prices']['Pack']==123456
    assert c.get('/api/orders').json[0]['lines'][0]==old_line
    book=product_workbook(c);row=workbook_row(book,'AA583001');assert row[13].value=='Yes';row[13].value='No'
    assert upload_products(c,book).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')['name']=='Updated description'

def test_product_workbook_rejects_bad_rows_and_stale_edits_atomically(system):
    app,c=system;seed(app)
    for problem in ['duplicate','formula','status','price','missing baseline']:
        book=product_workbook(c);sheet=book['Products'];first=workbook_row(book,'AA583001')
        first[1].value='Must not save'
        if problem=='duplicate':sheet.append([cell.value for cell in first])
        elif problem=='formula':first[1].value='=1+1'
        elif problem=='status':first[13].value='maybe'
        elif problem=='price':first[8].value=-1
        else:first[14].value=None
        response=upload_products(c,book)
        assert response.status_code==400 and 'Row ' in response.json['error'],response.json
        assert next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')['name']!='Must not save'
    book=product_workbook(c);first=workbook_row(book,'AA583001');first[1].value='Stale update'
    current=next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')
    current['name']='Newer update';assert c.post('/admin/products',json=current).status_code==200
    response=upload_products(c,book)
    assert response.status_code==400 and 'changed since download' in response.json['error']
    assert next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')['name']=='Newer update'

def test_product_workbook_preserves_legacy_fields_and_skips_stale_unchanged(system):
    app,c=system;seed(app)
    with sqlite3.connect(app.config['DB']) as db:
        original=json.loads(db.execute("SELECT payload FROM products WHERE sku='AA583001'").fetchone()[0])
    assert 'family' not in original and 'flavour' not in original and 'Case' in original['prices']
    book=product_workbook(c);row=workbook_row(book,'AA583001');row[13].value='Yes'
    assert upload_products(c,book).status_code==200
    with sqlite3.connect(app.config['DB']) as db:
        payload,deleted=db.execute("SELECT payload,deleted FROM products WHERE sku='AA583001'").fetchone()
    assert json.loads(payload)==original and deleted==1
    stale=product_workbook(c)
    current=product_workbook(c);workbook_row(current,'AA583001')[13].value='No'
    assert upload_products(c,current).status_code==200
    result=upload_products(c,stale)
    assert result.status_code==200 and result.json['updated']==0
    assert any(p['sku']=='AA583001' for p in c.get('/api/catalog').json)

def test_product_workbook_exports_text_as_literal(system):
    app,c=system;seed(app)
    product=dict(sku='TEXT1',name='=1+1',category='Other',prices={'Bottle':100})
    assert c.post('/admin/products',json=product).status_code==200
    book=product_workbook(c)
    cell=workbook_row(book,'TEXT1')[1]
    assert cell.value=='=1+1' and cell.data_type=='s'
    assert upload_products(c,book).status_code==200

def test_product_workbook_permissions_and_bad_file(system):
    from io import BytesIO
    app,c=system;seed(app)
    assert c.post('/admin/products/import',data={'file':(BytesIO(b'not excel'),'bad.xlsx')}).status_code==400
    app.config['WTF_CSRF_ENABLED']=True
    assert c.post('/admin/products/import',data={'file':(BytesIO(b'bad'),'bad.xlsx')}).status_code==400
    app.config['WTF_CSRF_ENABLED']=False
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert c.get('/admin/products.xlsx').status_code==403
    assert c.post('/admin/products/import',data={'file':(BytesIO(b'bad'),'bad.xlsx')}).status_code==403

def test_admin_sections_show_selected_view(system):
    app,c=system;seed(app)
    sales=c.get('/admin?section=sales').get_data(as_text=True)
    products=c.get('/admin?section=products').get_data(as_text=True)
    assert 'href="/admin?section=sales" aria-current="page"' in sales
    assert 'href="/admin?section=products" aria-current="page"' in products
    assert '<div hidden><section class="panel sale-settings">' in products
    assert '<div hidden>\n<p>Add, edit or remove products.' in sales
    assert '<div hidden>\n<p>Add, edit or remove products.' not in products

def test_saving_multiple_flavours_and_adding_to_existing_product(system):
    app,c=system;seed(app)
    shared=dict(name='Fizz',category='CSD',family='Fizz family',group_name='Fizz',size_pack='500 ml',pack_quantity=6,prices={'Pack':12000})
    mango=dict(shared,sku='FIZZ1',flavour='Mango')
    lime=dict(shared,sku='FIZZ2',flavour='Lime',prices={'Pack':15000})
    assert c.post('/admin/products/variants',json={'products':[mango,lime]}).status_code==200
    saved={p['sku']:p for p in c.get('/api/catalog').json}
    assert (saved['FIZZ1']['flavour'],saved['FIZZ2']['flavour'])==('Mango','Lime')
    assert saved['FIZZ2']['prices']=={'Pack':15000}
    sale(c)
    assert buy(c,sku='FIZZ2',uom='Pack').json['lines'][0]['description']=='Fizz · Lime · 500 ml'
    mango['prices']={'Pack':13000}
    orange=dict(shared,sku='FIZZ3',flavour='Orange')
    assert c.post('/admin/products/variants',json={'products':[mango,orange],'edit_sku':'FIZZ1'}).status_code==200
    saved={p['sku']:p for p in c.get('/api/catalog').json}
    assert saved['FIZZ1']['prices']=={'Pack':13000} and saved['FIZZ3']['flavour']=='Orange'
    assert c.get('/api/orders').json[0]['lines'][0]['unit_price_cents']==15000

def test_variant_batch_rejects_conflicts_without_partial_changes(system):
    app,c=system;seed(app)
    base=dict(name='Fizz',category='CSD',family='Fizz',group_name='Fizz',flavour='Mango',prices={'Pack':12000})
    first=dict(base,sku='NEWFLAVOUR')
    for second,status in [(dict(base,sku='NEWFLAVOUR'),400),(dict(base,sku='AA583001'),409),(dict(base,sku='BAD2',prices={}),400),(dict(base,sku='BAD2',flavour='  '),400)]:
        response=c.post('/admin/products/variants',json={'products':[first,second]})
        assert response.status_code==status
        assert not any(p['sku']=='NEWFLAVOUR' for p in c.get('/api/catalog').json)
    assert c.post('/admin/products/variants',json={'products':[first],'edit_sku':'NEWFLAVOUR'}).status_code==409
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='save_product'").fetchone()[0]==0
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert c.post('/admin/products/variants',json={'products':[first]}).status_code==403

@pytest.mark.parametrize('adding_to_existing',[False,True])
def test_new_product_can_reuse_deleted_material_code(system,adding_to_existing):
    app,c=system;seed(app);sale(c)
    old_line=buy(c).json['lines'][0]
    assert c.post('/admin/products',json={'sku':'AA583001','delete':True}).status_code==200
    replacement=dict(sku='AA583001',name='Replacement drink',category='Other',flavour='Lime',prices={'Bottle':2500})
    assert c.post('/admin/products/variants',json={'products':[replacement],'edit_sku':'AA583001'}).status_code==409
    request={'products':[replacement]}
    if adding_to_existing:
        existing=dict(sku='EXISTING',name='Existing drink',category='Other',flavour='Mango',prices={'Bottle':1000})
        assert c.post('/admin/products/variants',json={'products':[existing]}).status_code==200
        existing['name']='Updated existing drink'
        request={'products':[existing,replacement],'edit_sku':'EXISTING'}
    result=c.post('/admin/products/variants',json=request)
    assert result.status_code==200,result.json
    saved=[p for p in c.get('/api/catalog').json if p['sku']=='AA583001']
    assert len(saved)==1
    assert saved[0]['name']==replacement['name'] and saved[0]['prices']==replacement['prices']
    with sqlite3.connect(app.config['DB']) as db:
        payload,deleted=db.execute("SELECT payload,deleted FROM products WHERE sku='AA583001'").fetchone()
    assert deleted==0 and 'source_row' not in json.loads(payload) and 'pack_quantity' not in json.loads(payload)
    assert c.get('/api/orders').json[0]['lines'][0]==old_line
    assert c.post('/admin/products/variants',json={'products':[replacement]}).status_code==409
    order=buy(c,sku='AA583001',uom='Bottle',key='22345678-1234-1234-1234-123456789012')
    assert order.status_code==201
    assert order.json['lines'][0]['unit_price_cents']==2500

def test_admin_product_attributes_and_order_snapshots(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app)
    product=dict(sku='NEW1',name='Fizz drink',category='CSD',category_explicit=True,family='New Family',group_name='Fizz',flavour='Mango',size_pack='500 ml, 6 pack',pack_quantity=6,prices={'Pack':12000,'Bottle':2000})
    assert c.post('/admin/products',json=product).status_code==200
    saved=next(p for p in c.get('/api/catalog').json if p['sku']=='NEW1')
    for key in ['family','group_name','flavour','size_pack','pack_quantity','prices']:assert saved[key]==product[key]
    sale(c)
    order=buy(c,sku='NEW1',uom='Pack');assert order.status_code==201
    approve_purchase(c,order.json)
    line=order.json['lines'][0]
    assert line['description']=='Fizz drink · Mango · 500 ml, 6 pack'
    assert line['uom']=='Pack' and line['unit_price_cents']==12000
    product.update(flavour='Lime',size_pack='1 litre',pack_quantity=12,prices={'Bottle':3000})
    assert c.post('/admin/products',json=product).status_code==200
    assert c.get('/api/orders').json[0]['lines'][0]==line
    orders=load_workbook(BytesIO(c.get('/admin/reports/orders.xlsx').data))
    assert orders['Order Items']['E2'].value==line['description']
    pickup=load_workbook(BytesIO(c.get('/admin/reports/pickup.xlsx').data))
    assert list(pickup.active.values)[1][3:]==(1,'Pack',line['description'],'NEW1')
    assert buy(c,sku='NEW1',uom='Pack',key='22345678-1234-1234-1234-123456789012').status_code==400

def test_product_metadata_script_loads_before_page_scripts(system):
    app,c=system;seed(app)
    for path,script in [('/admin',b'/static/admin.js'),('/',b'/static/shop.js')]:
        page=c.get(path).data
        assert page.index(b'/static/product-metadata.js')<page.index(script)

def test_case_prices_are_exposed_as_pack_and_legacy_orders_remain_unchanged(system):
    app,c=system;seed(app);sale(c)
    product=next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')
    assert product['prices']=={'Pack':368000}
    old=buy(c).json
    with sqlite3.connect(app.config['DB']) as db:
        old['lines'][0]['uom']='Case'
        db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(old),old['id']))
        payload=json.loads(db.execute('SELECT payload FROM products WHERE sku=?',(product['sku'],)).fetchone()[0])
        payload['prices']['Pack']=123000
        db.execute('UPDATE products SET payload=? WHERE sku=?',(json.dumps(payload),product['sku']))
    assert next(p for p in c.get('/api/catalog').json if p['sku']==product['sku'])['prices']=={'Pack':123000}
    result=buy(c,uom='Case',key='22345678-1234-1234-1234-123456789012')
    assert result.status_code==201
    assert result.json['lines'][0]['uom']=='Pack' and result.json['lines'][0]['unit_price_cents']==123000
    assert next(o for o in c.get('/api/orders').json if o['id']==old['id'])['lines'][0]['uom']=='Case'
    duplicate=[dict(sku=product['sku'],uom=unit,quantity=1) for unit in ['Case','Pack']]
    assert c.post('/api/quote',json=dict(sale_id='test-sale',items=duplicate)).status_code==400
    data=dict(sku=product['sku'],name=product['name'],category=product['category'],prices={'Case':50000,'Pack':60000})
    assert c.post('/admin/products',json=data).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']==product['sku'])['prices']=={'Pack':60000}

def test_product_metadata_validation_and_legacy_preservation(system):
    app,c=system;seed(app)
    original=next(p for p in c.get('/api/catalog').json if p['sku']=='AA583001')
    assert original.get('pack_quantity')
    update=dict(sku=original['sku'],name=original['name'],category=original['category'],prices=original['prices'])
    assert c.post('/admin/products',json=update).status_code==200
    updated=next(p for p in c.get('/api/catalog').json if p['sku']==original['sku'])
    assert updated['pack_quantity']==original['pack_quantity'] and updated['source_row']==original['source_row']
    for extra in [dict(flavour=['Mango']),dict(size_pack='x'*101),dict(pack_quantity=0),dict(pack_quantity=True),dict(prices={'Pack':-1}),dict(category_explicit='yes')]:
        assert c.post('/admin/products',json=dict(update,**extra)).status_code==400

def test_custom_category_is_selectable_and_explicit_category_is_respected(system):
    app,c=system;seed(app)
    data=dict(sku='NEWBIB2',name='Example BIB',category='Custom',category_explicit=True,family='New Family',prices={'Pack':10000})
    assert c.post('/admin/products',json=data).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']==data['sku'])['category']=='CUSTOM'
    assert b'value="CUSTOM"' in c.get('/admin').data
    sale(c,product_selection_mode='categories',selected_categories=['CUSTOM'])
    assert [p['sku'] for p in c.get('/api/catalog?sale_id=test-sale').json]==['NEWBIB2']

def test_order_limits_duplicate_and_snapshot(system):
    app,c=system;seed(app);sale(c,max_total_quantity=1)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    q=c.post('/api/quote',json=dict(items=items,sale_id='test-sale')).json
    request=dict(request_id='12345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=q['quote_token'],quoted_total_cents=q['total_cents'])
    r=c.post('/api/orders',json=request);assert r.status_code==201,r.data
    assert r.json['total_cents']==368000
    assert c.post('/api/orders',json=request).status_code==200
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

def test_sale_collection_locations_validate_and_preserve_existing_orders(system):
    app,c=system;seed(app);base=sale(c)
    original=buy(c).json
    settings=dict(base,disabled_locations=['Head Office','Garmex'])
    saved=c.post('/admin/sales',json=settings)
    assert saved.status_code==200 and saved.json['disabled_locations']==['Head Office','Garmex']
    assert c.get('/api/sales').json[0]['disabled_locations']==['Head Office','Garmex']
    assert c.get('/api/orders').json[0]['location']==original['location']=='Head Office'
    assert b'name="disabled_locations" value="Head Office"' in c.get('/admin').data
    for invalid in [None,'Head Office',['Invalid'],['Garmex','Garmex'],[{}]]:
        assert c.post('/admin/sales',json=dict(base,disabled_locations=invalid)).status_code==400
    assert c.post('/admin/sales',json=base).json['disabled_locations']==['Head Office','Garmex']
    assert c.post('/admin/sales',json=dict(base,disabled_locations=[])).json['disabled_locations']==[]

def test_sale_location_enforced_at_submission_and_after_sale_changes(system):
    app,c=system;seed(app);base=sale(c)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    quote=c.post('/api/quote',json=dict(sale_id='test-sale',items=items)).json
    body=dict(request_id='22345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    sale(c,disabled_locations=['Head Office'])
    assert c.post('/api/orders',json=body).status_code==400
    quote=c.post('/api/quote',json=dict(sale_id='test-sale',items=items)).json
    body.update(quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    rejected=c.post('/api/orders',json=body)
    assert rejected.status_code==400 and 'unavailable' in rejected.json['error']
    body['location']='Garmex'
    accepted=c.post('/api/orders',json=body)
    assert accepted.status_code==201 and accepted.json['location']=='Garmex'
    from app.domain import LOCATIONS
    sale(c,disabled_locations=LOCATIONS)
    quote=c.post('/api/quote',json=dict(sale_id='test-sale',items=items)).json
    body.update(request_id='32345678-1234-1234-1234-123456789012',quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    assert c.post('/api/orders',json=body).status_code==400
    assert len(c.get('/api/orders').json)==1

def test_sale_location_changes_are_independent_and_legacy_sales_allow_all(system):
    app,c=system;seed(app);sale(c,disabled_locations=['Head Office'])
    sale(c,id='second-sale',disabled_locations=['Garmex'])
    with sqlite3.connect(app.config['DB']) as db:
        row=db.execute('SELECT payload FROM sales WHERE id=?',('second-sale',)).fetchone()
        legacy=json.loads(row[0]);legacy.pop('disabled_locations')
        db.execute('UPDATE sales SET payload=? WHERE id=?',(json.dumps(legacy),'second-sale'))
    assert buy(c).status_code==400
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    quote=c.post('/api/quote',json=dict(sale_id='second-sale',items=items)).json
    body=dict(request_id='42345678-1234-1234-1234-123456789012',sale_id='second-sale',items=items,location='Head Office',authorize=True,quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    assert c.post('/api/orders',json=body).status_code==201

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
    assert b'CBL Staff Shop' in page.data and b'forfeit any right to appeal such action' in page.data
    assert c.get('/api/sales').status_code==401
    assert c.post('/auth/demo').status_code==403
    assert c.post('/declaration',data={'employee':'yes'}).status_code==400
    assert c.get('/api/sales').status_code==401
    response=c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',next='/login?from=shop'))
    assert response.status_code==302 and response.location=='/login?from=shop'
    assert c.post('/auth/demo').status_code==302
    assert c.get('/api/sales').status_code==200
    c.post('/logout')
    assert c.get('/api/sales').status_code==401

def test_declaration_rejects_external_redirects(system):
    app,_=system;c=app.test_client()
    response=c.post('/declaration',data=dict(employee='yes',limits='yes',payment='yes',disclaimer='yes',next='//example.com'))
    assert response.location=='/'

@pytest.mark.parametrize('limits,items,message',[
    (dict(max_spend_cents=368000),[dict(sku='AA583001',uom='Case',quantity=2)],'spending limit'),
    (dict(max_total_quantity=1),[dict(sku='AA583001',uom='Case',quantity=2)],'Total quantity limit'),
    (dict(max_distinct_products=1),[dict(sku='AA583001',uom='Case',quantity=1),dict(sku='BA003414',uom='Case',quantity=1)],'Distinct-product limit'),
    (dict(product_limits={'AA583001':{'max_quantity':1}}),[dict(sku='AA583001',uom='Case',quantity=2)],'Product quantity limit'),
    (dict(product_limits={'AA583001':{'max_cost_cents':368000}}),[dict(sku='AA583001',uom='Case',quantity=2)],'Product spending limit'),
])
def test_quote_enforces_sale_limits(system,limits,items,message):
    app,c=system;seed(app);sale(c,**limits)
    allowed=c.post('/api/quote',json=dict(sale_id='test-sale',items=[dict(sku='AA583001',uom='Case',quantity=1)]))
    assert allowed.status_code==200
    rejected=c.post('/api/quote',json=dict(sale_id='test-sale',items=items))
    assert rejected.status_code==400 and message in rejected.json['error']

def test_quote_counts_previous_orders_and_submit_rechecks(system):
    app,c=system;seed(app);sale(c,max_spend_cents=736000,max_total_quantity=2)
    assert buy(c).status_code==201
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    quote=c.post('/api/quote',json=dict(sale_id='test-sale',items=items))
    assert quote.status_code==200
    too_many=c.post('/api/quote',json=dict(sale_id='test-sale',items=[dict(sku='AA583001',uom='Case',quantity=2)]))
    assert too_many.status_code==400
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==201
    request=dict(request_id='32345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=quote.json['quote_token'],quoted_total_cents=quote.json['total_cents'])
    assert c.post('/api/orders',json=request).status_code==400

def test_submission_rechecks_sale_changed_during_request(system,monkeypatch):
    import app as module
    app,c=system;seed(app);configured=sale(c)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    quote=c.post('/api/quote',json=dict(sale_id='test-sale',items=items)).json
    original=module.payment_terms
    def change_sale(*args):
        configured['max_spend_cents']=100
        with sqlite3.connect(app.config['DB']) as db:db.execute('UPDATE sales SET payload=? WHERE id=?',(json.dumps(configured),configured['id']))
        return original(*args)
    monkeypatch.setattr(module,'payment_terms',change_sale)
    request=dict(request_id='72345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    response=c.post('/api/orders',json=request)
    assert response.status_code==400 and 'Review and authorize again' in response.json['error']
    assert c.get('/api/orders').json==[]

def test_bad_units_quantities_and_price_change(system):
    app,c=system;seed(app);sale(c)
    assert buy(c,uom='Bottle').status_code==400
    assert buy(c,quantity=-1).status_code==400
    r=c.post('/api/orders',json=dict(request_id='12345678-1234-1234-1234-123456789012',sale_id='test-sale',items=[dict(sku='AA583001',uom='Case',quantity=1)],location='Head Office',authorize=True,quoted_total_cents=1))
    assert r.status_code==400

def test_collection_dashboard_and_export(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c)
    order=approve_purchase(c,buy(c).json);oid=order['id']
    assert c.post('/api/orders/'+oid+'/pickup',json={'version':order['order_version'],'answer':'yes'}).status_code==200
    assert 'awaiting verification' in c.get('/api/orders').json[0]['order_status']
    assert c.post('/admin/orders/'+oid,json={'confirm_pickup':True}).status_code==400
    assert c.post('/admin/orders/'+oid,json={'confirm_pickup':True,'collection_signature_reference':'Signed sheet 1 row 2','pc_officer':'Officer A','sales_order_number':'SO-1'}).status_code==200
    assert c.get('/admin/reports').status_code==200
    r=c.get('/admin/export.xlsx?sale_id=test-sale');assert r.status_code==200
    wb=load_workbook(BytesIO(r.data));assert wb.sheetnames==['Orders','Order Items','Payroll Schedule','Pickup Sign-off']
    assert wb['Orders']['I2'].value==3680
    assert wb['Pickup Sign-off']['H2'].value is None
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    assert c.post('/api/orders/'+oid+'/pickup',json={}).status_code==404
    assert c.get('/admin/export.xlsx').status_code==403

def test_reports_history_and_exports(system):
    from copy import deepcopy
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c,single_payment_threshold_cents=0)
    original=approve_purchase(c,buy(c).json)
    old=sale(c,id='old-sale',name='Previous sale',enabled=False,opens_at='2020-01-01T09:00:00-05:00',closes_at='2021-01-01T16:00:00-05:00')
    sale(c,id='empty-sale',name='Empty past sale',enabled=False,opens_at='2018-01-01T09:00:00-05:00',closes_at='2019-01-01T16:00:00-05:00')
    records=[]
    for oid,location,name,employee_id,method,deleted in [
        ('z-order','Kingston','Zoe','3','credit',False),
        ('a-order','Garmex','Amy','1','credit',True),
        ('b-order','Garmex','Bob','2','cod',False),
        ('c-order','Garmex','=Formula','4','credit',False),
    ]:
        o=deepcopy(original);o.update(id=oid,location=location,sale_id=old['id'],sale_name=old['name'],payment_method=method)
        o['employee'].update(name=name,employee_id=employee_id)
        if deleted:o.update(deleted_at='2021-01-01',order_status='Deleted',deletion_requires_reconciliation=True)
        if method=='cod':
            o.update(payments=[],payment_terms={'method':'cod','label':'Cash on delivery / collection','credit_months':0},payment_status='COD received',payment_received_at='2021-01-02',payment_reference='Receipt 1')
        records.append(o)
    with sqlite3.connect(app.config['DB']) as db:
        for o in records:db.execute('INSERT INTO orders(id,employee,campaign,total,payload) VALUES(?,?,?,?,?)',(o['id'],o['employee']['employee_id'],o['sale_id'],o['total_cents'],json.dumps(o)))
    page=c.get('/admin/reports')
    assert page.status_code==200 and b'Previous sale' in page.data and b'Empty past sale' in page.data and b'Deleted' in page.data
    orders_table=page.data.split(b'<table id="report-orders">',1)[1].split(b'</table>',1)[0]
    assert orders_table.index(b'=Formula')<orders_table.index(b'Amy')<orders_table.index(b'Bob')<orders_table.index(b'Alex Morgan')<orders_table.index(b'Zoe')
    def workbook(path):
        response=c.get(path);assert response.status_code==200
        assert response.mimetype=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        return load_workbook(BytesIO(response.data))
    orders=workbook('/admin/reports/orders.xlsx')
    assert [orders['Orders'].cell(i,1).value for i in range(2,7)]==['c-order','a-order','b-order',original['id'],'z-order']
    assert [orders['Order Items'].cell(i,1).value for i in range(2,7)]==['c-order','a-order','b-order',original['id'],'z-order']
    assert orders['Order Items']['J2'].value=='Garmex' and orders['Order Items']['K2'].value=="'=Formula"
    assert orders['Payroll Schedule']['G2'].value=='Garmex'
    assert orders['Orders']['C2'].value=="'=Formula"
    assert 'a-order' not in [row[0].value for row in orders['Payroll Schedule'].iter_rows(min_row=2)]
    payments=workbook('/admin/reports/payments.xlsx')
    assert payments.sheetnames==['Payment Terms','Payment Schedule']
    terms=list(payments['Payment Terms'].values);schedule=list(payments['Payment Schedule'].values)
    assert [r[4] for r in terms[1:]]==['c-order','a-order','b-order',original['id'],'z-order']
    assert terms[1][1]=="'=Formula"
    deleted=next(r for r in terms if r[4]=='a-order')
    assert deleted[6:9]==('Deleted','2021-01-01','Yes')
    cod=next(r for r in terms if r[4]=='b-order')
    assert cod[9]=='cod' and cod[13]=='COD received' and cod[17]=='Receipt 1'
    assert not any(r[4]=='b-order' for r in schedule[1:])
    assert not any(r[4]=='a-order' for r in schedule[1:])
    assert [r[8] for r in schedule[1:] if r[4]=='c-order']==['2027-01','2027-02','2027-03','2027-04']
    deleted_payments=workbook('/admin/reports/payments.xlsx?view=deleted')
    assert deleted_payments['Payment Terms']['E2'].value=='a-order'
    assert deleted_payments['Payment Schedule'].max_row==1
    for path,sheet,column in [('/admin/reports/orders.xlsx','Orders',1),('/admin/reports/payments.xlsx','Payment Terms',5)]:
        filtered=workbook(path+'?sale_id=old-sale&location=Garmex&view=active')
        assert [filtered[sheet].cell(i,column).value for i in range(2,filtered[sheet].max_row+1)]==['c-order','b-order']
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    for path in ['/admin/reports','/admin/reports/orders.xlsx','/admin/reports/payments.xlsx']:assert c.get(path).status_code==403
    c.post('/logout')
    for path in ['/admin/reports','/admin/reports/orders.xlsx','/admin/reports/payments.xlsx']:assert c.get(path).status_code==302

def test_reports_list_each_order_item_and_quantity(system):
    from html import escape
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c)
    products=c.get('/api/catalog?sale_id=test-sale').json[:2]
    items=[dict(sku=p['sku'],uom=next(iter(p['prices'])),quantity=i+2) for i,p in enumerate(products)]
    quote=c.post('/api/quote',json=dict(items=items,sale_id='test-sale')).json
    response=c.post('/api/orders',json=dict(request_id='52345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents']))
    assert response.status_code==201
    order=response.json
    row=next(row for row in c.get('/admin/reports').get_data(as_text=True).split('<tr>') if 'data-delete-order="'+order['id']+'"' in row)
    assert order['employee']['name'] in row
    for line in order['lines']:
        assert f"{line['quantity']} {escape(line['uom'])} &times; {escape(line['description'])} ({escape(line['sku'])})" in row
    workbook=load_workbook(BytesIO(c.get('/admin/reports/orders.xlsx').data))
    rows=list(workbook['Order Items'].values)[1:]
    assert [(r[0],r[3],r[5],r[6],r[10]) for r in rows]==[(order['id'],line['sku'],line['quantity'],line['uom'],order['employee']['name']) for line in order['lines']]

def test_unified_reports_filters_actions_and_legacy_redirect(system):
    from copy import deepcopy
    from html.parser import HTMLParser
    from io import BytesIO
    from urllib.parse import parse_qs, urlsplit
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c)
    active=approve_purchase(c,buy(c).json)
    deleted=deepcopy(active)
    deleted.update(id='deleted-order',deleted_at='2026-01-01',order_status='Deleted',deletion_requires_reconciliation=True)
    deleted['employee'].update(sub='deleted-person',name='Deleted Person',employee_id='DELETED')
    with sqlite3.connect(app.config['DB']) as db:
        db.execute('INSERT INTO orders(id,employee,campaign,total,payload) VALUES(?,?,?,?,?)',(deleted['id'],'DELETED',deleted['sale_id'],deleted['total_cents'],json.dumps(deleted)))
    default=c.get('/admin/reports').get_data(as_text=True)
    assert 'value="all" selected' in default and active['id'] in default and deleted['id'] in default
    row=next(row for row in default.split('<tr data-search-row') if active['id'] in row)
    assert active['order_date'] in row and 'data-delete-order="' in row and 'data-payroll-order="' in row and 'data-confirm="' in row
    assert 'Reconciliation' in default or 'Review payment / collection / SharePoint' in default
    query='sale_id=test-sale&location=Head+Office&view=deleted&approval=approved'
    redirect=c.get('/admin/dashboard?'+query)
    assert redirect.status_code==302 and urlsplit(redirect.location).path=='/admin/reports'
    assert parse_qs(urlsplit(redirect.location).query)==parse_qs(query)
    page=c.get(redirect.location).get_data(as_text=True)
    orders_table=page.split('<table id="report-orders">',1)[1].split('</table>',1)[0]
    assert deleted['id'] in orders_table and active['id'] not in orders_table
    assert 'Participating employees · matching orders</small><h2>1</h2>' in page
    assert 'including pending, cancelled or deleted orders when selected' in page
    assert page.index('class="filters"')<page.index('class="report-downloads"')<page.index('class="grid dashboard-kpis"')
    class Links(HTMLParser):
        def __init__(self):super().__init__();self.hrefs=[]
        def handle_starttag(self,tag,attrs):
            if tag=='a':self.hrefs.append(dict(attrs).get('href',''))
    links=Links();links.feed(page)
    for path in ['/admin/export.xlsx','/admin/reports/orders.xlsx','/admin/reports/payments.xlsx','/admin/reports/pickup']:
        href=next(link for link in links.hrefs if urlsplit(link).path==path)
        assert parse_qs(urlsplit(href).query)==parse_qs(query)
    pickup=next(link for link in links.hrefs if urlsplit(link).path=='/admin/reports/pickup.xlsx')
    assert parse_qs(urlsplit(pickup).query)=={'sale_id':['test-sale'],'location':['Head Office'],'approval':['approved']}
    rows=list(load_workbook(BytesIO(c.get(pickup).data)).active.values)
    assert len(rows)==2 and rows[1][1]==active['employee']['name']
    pickup_page=c.get(next(link for link in links.hrefs if urlsplit(link).path=='/admin/reports/pickup')).get_data(as_text=True)
    pickup_links=Links();pickup_links.feed(pickup_page)
    back=next(link for link in pickup_links.hrefs if urlsplit(link).path=='/admin/reports' and urlsplit(link).query)
    assert parse_qs(urlsplit(back).query)==parse_qs(query)

def test_pickup_report_groups_items_and_filters(system):
    from copy import deepcopy
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c)
    original=approve_purchase(c,buy(c).json)
    old=sale(c,id='old-sale',name='Previous sale',enabled=False,opens_at='2020-01-01T09:00:00-05:00',closes_at='2021-01-01T16:00:00-05:00')
    with sqlite3.connect(app.config['DB']) as db:
        for oid,location,sub,name,quantity,sale_id,collected,deleted in [
            ('first','Garmex','amy','Amy',2,'test-sale',False,False),
            ('second','Garmex','amy','Amy',3,old['id'],True,False),
            ('deleted','Garmex','amy','Amy',100,'test-sale',False,True),
            ('third','Kingston','amy','Amy',4,'test-sale',False,False),
            ('fourth','Garmex','bob','Bob',1,'test-sale',False,False),
        ]:
            o=deepcopy(original);o.update(id=oid,location=location,sale_id=sale_id)
            o['employee'].update(sub=sub,name=name,employee_id=sub.upper())
            o['lines'][0].update(sku='SKU-1',description='Pepsi Lime 20 Oz',quantity=quantity,uom='Case')
            if oid=='first':
                o['lines'].append(dict(sku='SKU-2',description='Pepsi Cherry 12 Oz',quantity=1,uom='Bottle'))
                o['lines'].append(dict(sku='SKU-1',description='Pepsi Lime 20 Oz',quantity=6,uom='Bottle'))
            if collected:o['pickup_confirmed_at']='2026-01-01'
            if deleted:o.update(deleted_at='2026-01-01',order_status='Deleted')
            db.execute('INSERT INTO orders(id,employee,campaign,total,payload) VALUES(?,?,?,?,?)',(oid,sub,sale_id,o['total_cents'],json.dumps(o)))
    page=c.get('/admin/reports/pickup')
    assert page.status_code==200
    html=page.get_data(as_text=True)
    assert html.index('Amy')<html.index('Bob')<html.index('Alex Morgan')<html.rindex('Amy')
    assert '5 Case &times; Pepsi Lime 20 Oz (SKU-1)' in html
    assert '1 Bottle &times; Pepsi Cherry 12 Oz (SKU-2)' in html
    assert '6 Bottle &times; Pepsi Lime 20 Oz (SKU-1)' in html
    assert '100 Case' not in html
    response=c.get('/admin/reports/pickup.xlsx')
    assert response.status_code==200
    rows=list(load_workbook(BytesIO(response.data)).active.values)
    assert rows[1:4]==[('Garmex','Amy','AMY',5,'Case','Pepsi Lime 20 Oz','SKU-1'),('Garmex','Amy','AMY',1,'Bottle','Pepsi Cherry 12 Oz','SKU-2'),('Garmex','Amy','AMY',6,'Bottle','Pepsi Lime 20 Oz','SKU-1')]
    assert [(r[0],r[1]) for r in rows[1:]]==[('Garmex','Amy'),('Garmex','Amy'),('Garmex','Amy'),('Garmex','Bob'),('Head Office','Alex Morgan'),('Kingston','Amy')]
    filtered=c.get('/admin/reports/pickup?sale_id=test-sale&location=Garmex&view=deleted').get_data(as_text=True)
    assert '2 Case &times; Pepsi Lime 20 Oz' in filtered and '5 Case &times; Pepsi Lime 20 Oz' not in filtered
    filtered_rows=list(load_workbook(BytesIO(c.get('/admin/reports/pickup.xlsx?sale_id=test-sale&location=Garmex').data)).active.values)
    assert filtered_rows[1][3]==2 and all(r[0]=='Garmex' for r in filtered_rows[1:])
    with c.session_transaction() as sess:sess['user']={'sub':'OTHER','name':'Other'}
    for path in ['/admin/reports/pickup','/admin/reports/pickup.xlsx']:assert c.get(path).status_code==403
    c.post('/logout')
    for path in ['/admin/reports/pickup','/admin/reports/pickup.xlsx']:assert c.get(path).status_code==302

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
    app=create_app({'TESTING':True,'DB':str(tmp_path/'csrf.sqlite'),'SESSION_CACHE_DIR':str(tmp_path/'sessions')})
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
    assert r.json['authorization'].startswith('I Alex Morgan, hereby declare and agree')
    assert 'I will not resell, trade or commercially distribute these products under any circumstances.' in r.json['authorization']
    assert 'pay JMD 3,680.00 on delivery or collection' in r.json['authorization']
    assert r.json['payroll_status']=='Not applicable - COD'
    oid=r.json['id']
    approve_purchase(c,r.json)
    assert c.post('/admin/orders/'+oid,json={'cod_payment_received':True}).status_code==400
    assert c.post('/admin/orders/'+oid,json={'cod_payment_received':True,'payment_reference':'Receipt 123'}).json['payment_status']=='COD received'
    assert not c.get('/api/orders').json[0].get('pickup_confirmed_at')
    wb=load_workbook(BytesIO(c.get('/admin/export.xlsx').data))
    assert wb['Payroll Schedule'].max_row==1
    assert wb['Orders']['U2'].value=='cod'
    assert wb['Pickup Sign-off']['L2'].value=='cod'

def test_credit_declaration_is_reviewed_and_saved(system):
    app,c=system;seed(app);sale(c)
    items=[dict(sku='AA583001',uom='Case',quantity=1)]
    quote=c.post('/api/quote',json=dict(items=items,sale_id='test-sale')).json
    expected=('I Alex Morgan, hereby declare and agree that all products purchased through the Employee Product Credit facility are strictly for my personal and household consumption. '
              'I will not resell, trade or commercially distribute these products under any circumstances. '
              'This request is subject to warehouse approval and stock availability. I agree that unavailable items may be removed or quantities reduced before approval, '
              'provided the total decreases. My original authorization and any reductions will remain recorded. '
              'No scheduled deduction will increase or move earlier as a result of a stock reduction. '
              'I authorize Celebration Brands Limited to deduct the total order amount as outlined in the schedule below. '
              'In the event that my employment is terminated or separated for any reason prior to the full settlement, I agree that any remaining balance becomes immediately due and payable, and I authorize the company to withhold the outstanding amount from my final salary, severance or any other final emolument.')
    assert quote['authorization']==expected
    request=dict(request_id='62345678-1234-1234-1234-123456789012',sale_id='test-sale',items=items,location='Head Office',authorize=True,quote_token=quote['quote_token'],quoted_total_cents=quote['total_cents'])
    with c.session_transaction() as sess:sess['user']={**sess['user'],'name':'Different Name'}
    assert c.post('/api/orders',json=request).status_code==400
    with c.session_transaction() as sess:sess['user']={**sess['user'],'name':'Alex Morgan'}
    order=c.post('/api/orders',json=request);assert order.status_code==201
    assert order.json['authorization']==expected
    assert order.json['payment_terms']['authorization']==expected
    checkout=c.get('/').data
    assert checkout.index(b'id="authtext"')<checkout.index(b'id="schedule"')
    invoice=c.get('/orders/'+order.json['id']+'/invoice').data
    assert expected.encode() in invoice
    assert invoice.index(expected.encode())<invoice.index(b'Payroll month')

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
    assert c.get('/admin/reports?view=deleted').status_code==200

def test_processed_deletion_retains_limit_and_cannot_be_updated(system):
    from io import BytesIO
    from openpyxl import load_workbook
    app,c=system;seed(app);sale(c,max_total_quantity=1);order=approve_purchase(c,buy(c).json);oid=order['id']
    c.post('/api/orders/'+oid+'/pickup',json={'version':order['order_version'],'answer':'yes'})
    r=c.post('/api/orders/'+oid+'/delete',json={});assert r.json['deletion_requires_reconciliation']
    assert buy(c,key='22345678-1234-1234-1234-123456789012').status_code==400
    assert c.post('/api/orders/'+oid+'/pickup',json={}).status_code==409
    assert c.post('/admin/orders/'+oid,json={'sales_order_number':'X'}).status_code==409
    wb=load_workbook(BytesIO(c.get('/admin/export.xlsx?view=deleted').data))
    assert wb['Orders'].max_row==2 and wb['Orders']['J2'].value=='Deleted'
    assert wb['Pickup Sign-off'].max_row==1 and wb['Payroll Schedule'].max_row==1
    assert b'DELETED' in c.get('/orders/'+oid+'/invoice').data

def test_dashboard_parish_map_and_tooltip_values(system):
    from html.parser import HTMLParser
    from xml.etree import ElementTree
    app,c=system;seed(app);sale(c);approve_purchase(c,buy(c).json)
    class Markers(HTMLParser):
        def __init__(self):super().__init__();self.markers=[];self.rows={};self.row=None
        def handle_starttag(self,tag,attrs):
            values=dict(attrs)
            if tag=='g' and 'data-map-detail' in values:self.markers.append(values)
            if tag=='tr' and 'data-location-row' in values:self.row=values['data-location-row']
            if tag=='button' and self.row:self.rows[self.row]=values
        def handle_endtag(self,tag):
            if tag=='tr':self.row=None
    parser=Markers();parser.feed(c.get('/admin/reports').get_data(as_text=True))
    assert len(parser.markers)==10
    head=next(marker for marker in parser.markers if marker['data-map-detail'].startswith('Head Office'))
    assert head['data-map-detail']=='Head Office · Employees: 1 · Recorded balance: JMD 3,680.00'
    assert head['aria-label']==head['data-map-detail'] and head['tabindex']=='0'
    assert set(parser.rows)=={marker['data-map-location'] for marker in parser.markers}
    assert all(button['type']=='button' and button['aria-pressed']=='false' for button in parser.rows.values())
    filtered=Markers();filtered.feed(c.get('/admin/reports?location=Head+Office').get_data(as_text=True))
    assert len(filtered.markers)==1 and set(filtered.rows)=={filtered.markers[0]['data-map-location']}
    assert filtered.markers[0]['data-map-detail'].startswith('Head Office')
    response=c.get('/static/jamaica-parishes.svg')
    assert response.status_code==200
    root=ElementTree.fromstring(response.data)
    paths=root.findall('.//{http://www.w3.org/2000/svg}path')
    assert {path.get('id') for path in paths}=={f'JM-{i:02}' for i in range(1,15)}
    assert all(path.get('d') for path in paths)

def test_payroll_payment_recording_corrections_and_deletion(system):
    app,c=system;seed(app);sale(c);order=approve_purchase(c,buy(c).json);oid=order['id']
    url='/admin/orders/'+oid+'/payroll-payments'
    payment=dict(action='record',amount_cents=10000,date=order['order_date'][:10],reference='Payroll-1')
    for changes in [dict(amount_cents=True),dict(amount_cents=0),dict(amount_cents=order['total_cents']+1),
                    dict(date='2999-01-01'),dict(date='bad'),dict(reference='  ')]:
        assert c.post(url,json=dict(payment,**changes)).status_code==400
    response=c.post(url,json=payment);assert response.status_code==200
    recorded=response.json['payroll_payments'][0]
    assert response.json['payment_status']=='Payroll recovery partially recorded'
    assert c.post(url,json=dict(payment,reference='payroll-1')).status_code==409
    assert c.post(url,json=dict(payment,reference='Payroll-2',amount_cents=order['total_cents']-9999)).status_code==400
    assert b'Payroll-1' in c.get('/admin/reports').data
    assert c.post(url,json={'action':'void','payment_id':recorded['id'],'reason':' '}).status_code==400
    corrected=c.post(url,json={'action':'void','payment_id':recorded['id'],'reason':'Wrong amount'})
    assert corrected.status_code==200 and corrected.json['payment_status']=='Awaiting payroll recovery'
    assert corrected.json['payroll_payments'][0]['void_reason']=='Wrong amount'
    assert c.post(url,json=payment).status_code==409
    assert c.post(url,json={'action':'void','payment_id':recorded['id'],'reason':'Again'}).status_code==409
    full=c.post(url,json=dict(payment,reference='Payroll-2',amount_cents=order['total_cents']))
    assert full.status_code==200 and full.json['payment_status']=='Payroll recovery recorded in full'
    with sqlite3.connect(app.config['DB']) as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action IN ('payroll_payment_record','payroll_payment_void')").fetchone()[0]==3
    deleted=c.post('/api/orders/'+oid+'/delete',json={})
    assert deleted.json['deletion_requires_reconciliation']
    assert c.post(url,json=dict(payment,reference='Payroll-3')).status_code==409
    assert b'Voided by DEMO' in c.get('/admin/reports?view=deleted').data

def test_payroll_payment_admin_only_and_cod_rejected(system):
    app,c=system;seed(app);sale(c,payment_methods=['cod'],enforced_payment_method='cod')
    order=approve_purchase(c,buy(c,method='cod').json)
    url='/admin/orders/'+order['id']+'/payroll-payments'
    body=dict(action='record',amount_cents=1,date=order['order_date'][:10],reference='x')
    assert c.post(url,json=body).status_code==400
    with sqlite3.connect(app.config['DB']) as db:db.execute("UPDATE settings SET value='[]' WHERE key='admins'")
    assert c.post(url,json=body).status_code==403

def test_concurrent_payroll_entries_cannot_overpay(system):
    from concurrent.futures import ThreadPoolExecutor
    app,c=system;seed(app);sale(c);order=approve_purchase(c,buy(c).json)
    url='/admin/orders/'+order['id']+'/payroll-payments'
    def submit(reference):
        client=app.test_client();acknowledge(client);client.post('/auth/demo')
        return client.post(url,json=dict(action='record',amount_cents=order['total_cents'],date=order['order_date'][:10],reference=reference)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit,['one','two']))==[200,400]

def test_invoice_ownership_and_order_terms(system):
    app,c=system;seed(app);sale(c);r=buy(c);oid=r.json['id']
    page=c.get('/orders/'+oid+'/invoice');assert page.status_code==200
    assert b'Proforma invoice' in page.data and b'AA583001' in page.data and b'3,680.00' in page.data
    assert b'2027-01' in page.data and b'not proof of payment' in page.data.lower()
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
    assert 'I Alex Morgan, hereby declare' in text and 'final emolument.' in ' '.join(text.split())
    assert text.index('hereby declare')<text.index('Payroll month')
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
