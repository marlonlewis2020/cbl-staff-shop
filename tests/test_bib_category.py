import json, sqlite3
from test_app import system, seed, sale, buy
from app.domain import product_category, product_in_sale

def test_bib_detection_and_category_exclusion():
    for name in ['Pepsi BIB 5 In Box','TR F/PUN BIB5 BOX','Bag-in-box syrup']:
        product={'sku':'B','name':name,'category':'CSD'}
        assert product_category(product)=='BIB'
        assert product_in_sale(product,{'product_selection_mode':'categories','selected_categories':['BIB']})
        assert not product_in_sale(product,{'product_selection_mode':'categories','selected_categories':['CSD','NCSD']})
    assert product_category({'name':'Pepsi 350ML','category':'CSD'})=='CSD'

def test_existing_saved_bib_and_sale_enforcement(system):
    app,c=system;seed(app)
    with sqlite3.connect(app.config['DB']) as db:
        row=db.execute("SELECT sku,payload FROM products WHERE payload LIKE '%BIB%' LIMIT 1").fetchone()
        p=json.loads(row[1]);p['category']='CSD'
        db.execute('UPDATE products SET payload=? WHERE sku=?',(json.dumps(p),row[0]))
    sale(c,product_selection_mode='categories',selected_categories=['BIB'])
    items=c.get('/api/catalog?sale_id=test-sale').json
    assert items and {p['category'] for p in items}=={'BIB'}
    assert row[0] in {p['sku'] for p in items}
    assert buy(c,sku='AA583001').status_code==400
    assert buy(c,sku=row[0],uom=next(iter(p['prices']))).status_code==201
    sale(c,product_selection_mode='categories',selected_categories=['CSD','NCSD'])
    assert row[0] not in {p['sku'] for p in c.get('/api/catalog?sale_id=test-sale').json}
    assert b'value="BIB"' in c.get('/admin').data

def test_new_bib_product_normalized(system):
    app,c=system;seed(app)
    assert c.post('/admin/products',json={'sku':'NEWBIB','name':'Pepsi BIB5 Box','category':'CSD','prices':{'Case':10000}}).status_code==200
    assert next(p for p in c.get('/api/catalog').json if p['sku']=='NEWBIB')['category']=='BIB'
