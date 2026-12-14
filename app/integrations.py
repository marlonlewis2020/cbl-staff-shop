import os, json, secrets
from urllib.parse import urlencode, quote as urlquote
from pathlib import Path
import requests, msal
from cryptography.fernet import Fernet
from flask import request, session, redirect, abort, jsonify, flash
from .database import connect

def register(app,admin,root):
    cache_path=root/'instance/microsoft.cache.enc'
    def client():
        cache=msal.SerializableTokenCache()
        cipher=Fernet(os.environ['TOKEN_ENCRYPTION_KEY'].encode())
        if cache_path.exists():cache.deserialize(cipher.decrypt(cache_path.read_bytes()).decode())
        c=msal.ConfidentialClientApplication(os.environ['MICROSOFT_CLIENT_ID'],authority='https://login.microsoftonline.com/'+os.environ['MICROSOFT_TENANT_ID'],client_credential=os.environ['MICROSOFT_CLIENT_SECRET'],token_cache=cache)
        return c,cache,cipher
    def save(cache,cipher):
        tmp=cache_path.with_suffix('.tmp');tmp.write_bytes(cipher.encrypt(cache.serialize().encode()));tmp.chmod(0o600);tmp.replace(cache_path)
    @app.get('/admin/microsoft/connect')
    def microsoft_start():
        admin(); c,cache,cipher=client()
        session['msflow']=c.initiate_auth_code_flow(scopes=os.environ['MICROSOFT_SCOPES'].split(),redirect_uri=os.environ['MICROSOFT_REDIRECT_URI'])
        return redirect(session['msflow']['auth_uri'])
    @app.get('/auth/microsoft/callback')
    def microsoft_callback():
        admin();c,cache,cipher=client()
        result=c.acquire_token_by_auth_code_flow(session.pop('msflow',{}),dict(request.args))
        if 'access_token' not in result:abort(400)
        account=result.get('id_token_claims',{}).get('preferred_username','')
        if not os.getenv('MICROSOFT_ALLOWED_ACCOUNT') or account.lower()!=os.environ['MICROSOFT_ALLOWED_ACCOUNT'].lower():abort(403)
        save(cache,cipher);flash('Microsoft account connected.','success');return redirect('/admin')
    @app.post('/admin/sync/<order_id>')
    def sync(order_id):
        admin();c,cache,cipher=client()
        accounts=c.get_accounts(username=os.environ['MICROSOFT_ALLOWED_ACCOUNT'])
        result=c.acquire_token_silent(os.environ['MICROSOFT_SCOPES'].split(),account=accounts[0]) if accounts else None
        if not result or 'access_token' not in result:return jsonify(error='Reconnect the Microsoft account.'),409
        save(cache,cipher)
        with connect(app.config['DB']) as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload,sync_status FROM orders WHERE id=?',(order_id,)).fetchone()
            if not r:abort(404)
            if json.loads(r[0]).get('deleted_at'):return jsonify(error='Deleted orders cannot be synced.'),409
            from .order_workflow import operational
            if not operational(json.loads(r[0])):return jsonify(error='Approve this order before exporting it.'),409
            saved_order=json.loads(r[0])
            if saved_order.get('reconciliation_required') or any(claim['status'] in ('pending','replacement_pending','credit_reconciliation') for claim in saved_order.get('discrepancies',[])):
                return jsonify(error='Resolve this order’s pickup and financial discrepancies before exporting it.'),409
            if r[1]!='pending':return jsonify(error='Sync is not pending. Check Excel before resolving uncertain attempts.'),409
            order=json.loads(r[0]);db.execute('UPDATE orders SET sync_status=? WHERE id=?',('sending',order_id))
        columns=json.loads((root/'data/graph_columns.json').read_text());rows=[]
        for index,line in enumerate(order['lines']):
            values={'OrderID':order['id'],'SaleID':order['sale_id'],'SaleName':order['sale_name'],'LineID':order['id']+'-'+str(index),'EmployeeName':order['employee']['name'],'EmployeeID':order['employee']['employee_id'],'Date':order['order_date'],'DistributionCenter':order['location'],'PickUpDay':order['pickup_date'],'MaterialDescription':line['description'],'MaterialCode':line['sku'],'Quantity':line['quantity'],'UOM':line['uom'],'UnitPrice':line['unit_price_cents']/100,'TotalPrice':line['total_cents']/100,'SubTotal':order['subtotal_cents']/100,'GrandTotal':order['total_cents']/100,'EmployeeSignature':order['employee_signature'],'Authorization':order['authorization'],'AuthorizationTimestamp':order['authorization_timestamp'],'PCOfficer':order['pc_officer'],'CustomerServiceRepresentative':order['customer_service_representative'],'SalesOrderNumber':order['sales_order_number'],'PayrollSchedule':json.dumps(order['payments']),'OrderStatus':order['order_status'],'PayrollStatus':order['payroll_status'],'PaymentMethod':order.get('payment_method','credit'),'CreditMonths':order.get('payment_terms',{}).get('credit_months',len(order['payments'])),'PaymentStatus':order.get('payment_status',order['payroll_status']),'MinimumTenureMonths':order.get('eligibility_snapshot',{}).get('minimum_tenure_months',0),'VerifiedHireDate':order.get('eligibility_snapshot',{}).get('hire_date') or ''}
            rows.append(["'"+values[k] if isinstance(values[k],str) and values[k].startswith(('=','+','-','@')) else values[k] for k in columns])
        base='https://graph.microsoft.com/v1.0/drives/'+urlquote(os.environ['SHAREPOINT_DRIVE_ID'],safe='')+'/items/'+urlquote(os.environ['EXCEL_FILE_ID'],safe='')+'/workbook/tables/'+urlquote(os.environ['EXCEL_TABLE_NAME'],safe='')
        headers={'Authorization':'Bearer '+result['access_token']}
        status='uncertain'
        try:
            check=requests.get(base+'/columns',headers=headers,timeout=30);check.raise_for_status()
            if [x['name'] for x in check.json()['value']]!=columns:
                status='pending';return jsonify(error='Excel table columns do not match data/graph_columns.json.'),409
            response=requests.post(base+'/rows/add',headers=headers,json={'values':rows},timeout=45)
            if response.ok:status='synced'
            else:return jsonify(error='Graph write failed; reconcile Excel before retrying.'),502
        except requests.RequestException:return jsonify(error='Connection failed; reconcile Excel before retrying.'),502
        finally:
            with connect(app.config['DB']) as db:db.execute('UPDATE orders SET sync_status=? WHERE id=?',(status,order_id))
        return jsonify(status=status)
