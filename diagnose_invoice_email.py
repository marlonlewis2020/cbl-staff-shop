"""Read-only invoice preflight. Generates a PDF in memory, never sends email."""
import argparse,json,os,sqlite3,sys
from pathlib import Path
from dotenv import load_dotenv
from app.database import connect, database_path, postgres, mysql
root=Path(__file__).resolve().parent;load_dotenv(root/'.env')
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('order_reference',help='Order UUID or CBL invoice reference');args=parser.parse_args()
ref=args.order_reference.strip()
if ref.upper().startswith('CBL-'):ref=ref[4:].lower()
path=database_path(os.getenv('DATABASE_PATH','instance/orders.sqlite'),root)
if postgres(path) or mysql(path):
    with connect(path) as db:
        db.execute('SET TRANSACTION READ ONLY')
        row=db.execute('SELECT payload FROM orders WHERE id=?',(ref,)).fetchone()
else:
    path=Path(path)
    if not path.exists():sys.exit('Database not found at DATABASE_PATH; no database was created.')
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        row=db.execute('SELECT payload FROM orders WHERE id=?',(ref,)).fetchone()
if not row:sys.exit('Order not found. Use its full reference from My orders or the dashboard.')
order=json.loads(row[0]);print('Order found: yes');print('Employee email recorded:',bool(order.get('employee',{}).get('email')))
print('Company logo present:',(root/'app/static/logo.png').is_file())
print('Previous delivery status:',order.get('invoice_email_status','not sent'));print('Previous safe error code:',order.get('invoice_email_error_code') or 'none')
for name in ['SMTP_HOST','SMTP_PORT','SMTP_SECURITY']:
    print(name+':',os.getenv(name) or '(missing)')
for name in ['SMTP_USERNAME','SMTP_PASSWORD','SMTP_FROM']:print(name+':','configured (hidden)' if os.getenv(name) else '(missing)')
if not order.get('employee',{}).get('email'):print('RECIPIENT_MISSING: This order has no recorded recipient. No address was guessed or changed.')
try:
    from app.invoice_pdf import invoice_pdf
    pdf=invoice_pdf(order).getvalue()
    print('PDF generation: PASS ('+str(len(pdf))+' bytes)')
except ModuleNotFoundError as e:
    if (e.name or '').split('.')[0]=='reportlab':print('REPORTLAB_MISSING: Run python -m pip install -r requirements.txt, then restart Flask.')
    else:print('PDF dependency missing; reinstall requirements.txt.')
    sys.exit(1)
except Exception as e:
    print('PDF generation: FAILED ('+type(e).__name__+'). Check invoice files, logo and saved order fields. Raw errors are hidden to avoid exposing data.')
    sys.exit(1)
print('No email was sent and no order data or rate limits were changed. If PDF passes, retry Email invoice once after the cooldown and read the new safe error code in Flask/Network Response.')
