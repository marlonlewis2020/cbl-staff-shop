from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.pagebreak import Break
from .order_workflow import operational

def safe(value):
    if isinstance(value,str) and value.startswith(('=','+','-','@')):return "'"+value
    return value

def sorted_orders(orders):
    return sorted(orders,key=lambda o:(o['location'].casefold(),o['employee']['name'].casefold(),str(o['employee']['employee_id']).casefold(),o['order_date'],o['id']))

def pickup_groups(orders):
    groups={}
    for o in sorted_orders(orders):
        if not operational(o):continue
        employee=o['employee'];key=(o['location'],employee['sub'])
        if key not in groups:groups[key]=dict(location=o['location'],employee=employee,items={})
        items=groups[key]['items']
        for line in o['lines']:
            item_key=(line['sku'],line['description'],line['uom'])
            items[item_key]=items.get(item_key,0)+line['quantity']
    return sorted(groups.values(),key=lambda g:(g['location'].casefold(),g['employee']['name'].casefold(),str(g['employee']['employee_id']).casefold(),g['employee']['sub']))

def export_pickup(groups):
    book=Workbook();sheet=book.active;sheet.title='Pickup Items'
    sheet.append(['Location','Employee name','Employee ID','Quantity','Unit','Item description','Material code'])
    for group in groups:
        employee=group['employee']
        for (sku,description,uom),quantity in group['items'].items():
            sheet.append([safe(x) for x in [group['location'],employee['name'],employee['employee_id'],quantity,uom,description,sku]])
    format_sheets({'Pickup Items':sheet})
    return workbook_stream(book)

def format_sheets(sheets):
    for name,s in sheets.items():
        s.freeze_panes='A2';s.auto_filter.ref=s.dimensions;s.sheet_view.showGridLines=False
        s.print_title_rows='1:1';s.page_setup.orientation='landscape';s.page_setup.paperSize=s.PAPERSIZE_A3;s.page_setup.fitToWidth=1;s.page_setup.fitToHeight=0;s.sheet_properties.pageSetUpPr.fitToPage=True
        s.oddFooter.center.text='CBL Employee Product Credit · Page &P of &N'
        for c in s[1]:c.font=Font(color='FFFFFF',bold=True);c.fill=PatternFill('solid',fgColor='174337');c.alignment=Alignment(wrap_text=True,vertical='center')
        s.row_dimensions[1].height=34
        for col in s.columns:s.column_dimensions[col[0].column_letter].width=24
        for row in s.iter_rows(min_row=2):
            for c in row:c.alignment=Alignment(wrap_text=True,vertical='top');c.fill=PatternFill('solid',fgColor='F1F6EC' if c.row%2==0 else 'FFFFFF')
        if name=='Pickup Sign-off':
            s.column_dimensions['F'].width=65;s.column_dimensions['H'].width=30
            for r in range(2,s.max_row+1):s.row_dimensions[r].height=max(90,20*((len(str(s.cell(r,6).value))//60)+1))
        else:
            for r in range(2,s.max_row+1):s.row_dimensions[r].height=44
        for col in s.columns:
            if '(JMD)' in str(col[0].value):
                for c in col[1:]:c.number_format='#,##0.00'

def workbook_stream(book):
    stream=BytesIO();book.save(stream);stream.seek(0);return stream

def export_orders(orders,grouped=False):
    book=Workbook();book.remove(book.active)
    tabs={
      'Orders':['Order reference','Sale','Employee name','Employee ID','Distribution centre','Order date','Pickup date','Subtotal (JMD)','Grand total (JMD)','Order status','Payroll status','Employee reported pickup','Admin confirmed pickup','P&C officer','Customer service representative','Sales order number','Authorization','Authorized at','Employee signature (authorization)','Collection signature reference','Payment method','Credit months','Payment status','Minimum tenure (months)','Verified hire date','Deleted at','Deleted by','Deletion reason','Reconciliation required','Employee pickup response','Pickup response date','Pickup response source','Collection dispute unresolved'],
      'Order Items':['Order reference','Sale','Employee ID','Material code','Material description','Quantity','UOM','Unit price (JMD)','Line total (JMD)'],
      'Payroll Schedule':['Order reference','Employee ID','Employee name','Payroll month','Scheduled deduction (JMD)','Payroll status'],
      'Pickup Sign-off':['Sale','Order reference','Employee name','Employee ID','Distribution centre','Items to collect','Total (JMD)','Employee signature at collection','Actual pickup date / time','Issued by / witness','Sales order number','Payment method','Payment terms','Payment received reference']}
    if grouped:
        tabs['Order Items']+=['Distribution centre','Employee name']
        tabs['Payroll Schedule']+=['Distribution centre']
    sheets={}
    for name,headers in tabs.items():sheets[name]=book.create_sheet(name);sheets[name].append(headers)
    for o in orders:
        u=o['employee'];sheets['Orders'].append([safe(x) for x in [o['id'],o['sale_name'],u['name'],u['employee_id'],o['location'],o['order_date'],o['pickup_date'],o['subtotal_cents']/100,o['total_cents']/100,o['order_status'],o['payroll_status'],o.get('pickup_reported_at',''),o.get('pickup_confirmed_at',''),o['pc_officer'],o['customer_service_representative'],o['sales_order_number'],o['authorization'],o['authorization_timestamp'],o['employee_signature'],o.get('collection_signature_reference',''),o.get('payment_method','credit'),o.get('payment_terms',{}).get('credit_months',len(o['payments'])),o.get('payment_status',o['payroll_status']),o.get('eligibility_snapshot',{}).get('minimum_tenure_months',0),o.get('eligibility_snapshot',{}).get('hire_date',''),o.get('deleted_at',''),o.get('deleted_by',''),o.get('deletion_reason',''),'Yes' if o.get('deletion_requires_reconciliation') else 'No',o.get('pickup_response_answer',''),o.get('pickup_response_at',''),o.get('pickup_response_source',''),'Yes' if o.get('collection_disputed_at') and not o.get('collection_dispute_resolved_at') else 'No']])
        for l in o['lines']:sheets['Order Items'].append([safe(x) for x in [o['id'],o['sale_name'],u['employee_id'],l['sku'],l['description'],l['quantity'],l['uom'],l['unit_price_cents']/100,l['total_cents']/100]+([o['location'],u['name']] if grouped else [])])
        for pay in (o['payments'] if operational(o) else []):sheets['Payroll Schedule'].append([safe(x) for x in [o['id'],u['employee_id'],u['name'],pay['month'],pay['amount_cents']/100,o['payroll_status']]+([o['location']] if grouped else [])])
        items='; '.join(f"{l['quantity']} {l['uom']} {l['description']} ({l['sku']})" for l in o['lines'])
        if operational(o):sheets['Pickup Sign-off'].append([safe(x) for x in [o['sale_name'],o['id'],u['name'],u['employee_id'],o['location'],items,o['total_cents']/100,'','','',o['sales_order_number'],o.get('payment_method','credit'),'COD in full at collection' if o.get('payment_method')=='cod' else str(len(o['payments']))+' salary installment(s)',o.get('payment_reference','')]])
    format_sheets(sheets)
    return workbook_stream(book)


def export_order_items(orders):
    book=Workbook();sheet=book.active;sheet.title='Order Items'
    sheet.append(['Order reference','Sale','Employee ID','Material code','Material description','Quantity','UOM','Unit price (JMD)','Line total (JMD)'])
    for order in orders:
        employee=order['employee']
        for line in order['lines']:
            sheet.append([safe(value) for value in [
                order['id'],order['sale_name'],employee['employee_id'],line['sku'],
                line['description'],line['quantity'],line['uom'],
                line['unit_price_cents']/100,line['total_cents']/100,
            ]])
    format_sheets({'Order Items':sheet})
    return workbook_stream(book)


def export_payment_terms(orders):
    book=Workbook();book.remove(book.active)
    terms=book.create_sheet('Payment Terms')
    terms.append(['Distribution centre','Employee name','Employee ID','Sale','Order reference','Order date','Order status','Deleted at','Reconciliation required','Payment method','Payment terms','Credit months','Order total (JMD)','Payment status','Payroll status','COD pickup date','Payment received at','Payment reference','Authorization'])
    schedule_sheet=book.create_sheet('Payment Schedule')
    schedule_sheet.append(['Distribution centre','Employee name','Employee ID','Sale','Order reference','Order status','Deleted at','Reconciliation required','Payroll month','Scheduled deduction (JMD)','Payroll status'])
    for o in sorted_orders(orders):
        u=o['employee'];deleted=o.get('deleted_at','');reconcile='Yes' if o.get('deletion_requires_reconciliation') else 'No'
        method=o.get('payment_method','credit');payments=o['payments'];details=o.get('payment_terms') or {}
        label=details.get('label') or ('Cash on delivery / collection' if method=='cod' else 'Salary deduction')
        terms.append([safe(x) for x in [o['location'],u['name'],u['employee_id'],o['sale_name'],o['id'],o['order_date'],o['order_status'],deleted,reconcile,method,label,details.get('credit_months',len(payments)),o['total_cents']/100,o.get('payment_status',o['payroll_status']),o['payroll_status'],o['pickup_date'] if method=='cod' else '',o.get('payment_received_at',''),o.get('payment_reference',''),o['authorization']]])
        for pay in (payments if operational(o) else []):
            schedule_sheet.append([safe(x) for x in [o['location'],u['name'],u['employee_id'],o['sale_name'],o['id'],o['order_status'],deleted,reconcile,pay['month'],pay['amount_cents']/100,o['payroll_status']]])
    format_sheets({'Payment Terms':terms,'Payment Schedule':schedule_sheet})
    return workbook_stream(book)
