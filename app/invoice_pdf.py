"""Printable order-invoice PDF, using immutable order item and payment snapshots."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate,Paragraph,Table,TableStyle,Spacer,Image
from .order_documents import document_order,document_context


def invoice_pdf(order):
    order=document_order(order)
    title,notice=document_context(order)
    stream=BytesIO();styles=getSampleStyleSheet();styles.add(ParagraphStyle(name='InvoiceSmall',fontName='Helvetica',fontSize=8,leading=12));styles.add(ParagraphStyle(name='InvoiceTotal',fontSize=16,leading=22,alignment=TA_RIGHT,textColor=colors.HexColor('#174337')))
    def text(value,style='InvoiceSmall'):return Paragraph(escape(str(value)).replace('\n','<br/>'),styles[style])
    def money(cents):return f'JMD {cents/100:,.2f}'
    number=order.get('document_number') or order.get('invoice_number','CBL-'+order['id'].upper());doc=SimpleDocTemplate(stream,pagesize=A4,leftMargin=36,rightMargin=36,topMargin=32,bottomMargin=48,title='CBL '+title+' '+number,author='Celebration Brands Limited')
    logo=Path(__file__).parent/'static/logo.png';header=Table([[Image(str(logo),width=42,height=50),text('CELEBRATION BRANDS LIMITED\nEmployee Product Credit'),text(title.upper()+'\n'+number+'\n'+order['order_date'])]],colWidths=[55,185,283]);header.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,-1),2,colors.HexColor('#174337')),('BOTTOMPADDING',(0,0),(-1,-1),14)]));story=[header,Spacer(1,18)]
    if order.get('document_kind'):story.extend([text(notice),Spacer(1,12)])
    if order.get('document_issued_at'):story.extend([text('Document issued: '+order['document_issued_at']+'. Status and terms reflect issuance; later changes may exist.'),Spacer(1,8)])
    if order.get('document_note'):story.extend([text('Document note: '+order['document_note']),Spacer(1,8)])
    if order.get('credit_for_invoice'):story.extend([text('Adjustment for invoice: '+str(order['credit_for_invoice'])),Spacer(1,8)])
    if order.get('deleted_at'):story.extend([text('DELETED ORDER — '+order['deleted_at'],'Heading2'),text('This order is no longer active. Existing payment, collection or payroll records require separate reconciliation.'),Spacer(1,12)])
    if order.get('demo'):story.extend([text('DEMO ORDER — No live purchase'),Spacer(1,8)])
    details=Table([[text('EMPLOYEE\n'+order['employee']['name']+'\n'+order['employee']['employee_id']+'\n'+order['employee'].get('email','')),text('SALE / COLLECTION\n'+order['sale_name']+'\n'+order['location']+'\nPickup: '+order['pickup_date'])]],colWidths=[261,262]);details.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('BACKGROUND',(0,0),(-1,-1),colors.HexColor('#f1f6ec')),('TOPPADDING',(0,0),(-1,-1),12),('BOTTOMPADDING',(0,0),(-1,-1),12)]));story.extend([details,Spacer(1,14),text('Order status: '+order['order_status']+'\nPayment status: '+order.get('payment_status',order['payroll_status'])),Spacer(1,14)])
    rows=[[text(x) for x in ['Product / material code','Qty','Unit','Unit price','Amount']]]
    for line in order['lines']:rows.append([text(line['description']+'\n'+line['sku']),text(line['quantity']),text(line['uom']),text(money(line['unit_price_cents'])),text(money(line['total_cents']))])
    table=Table(rows,colWidths=[223,30,50,110,110],repeatRows=1);table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e5eddf')),('VALIGN',(0,0),(-1,-1),'TOP'),('BOTTOMPADDING',(0,0),(-1,-1),10),('TOPPADDING',(0,0),(-1,-1),10),('LINEBELOW',(0,0),(-1,-1),.5,colors.HexColor('#dce5d5'))]));story.extend([table,Spacer(1,12),text('Total: '+money(order['total_cents']),'InvoiceTotal'),Spacer(1,14),text('Prices include the tax and deposit treatment supplied in the catalogue; no additional tax or deposit is added.')])
    if order.get('document_kind')!='credit_note':
        story.extend([Spacer(1,12)])
        if order.get('document_kind'):story.append(text('Original employee authorization','Heading2'))
        story.extend([text(order['authorization']),text(('Originally authorized by ' if order.get('document_kind') else 'Authorized by ')+order['employee_signature']+' at '+order['authorization_timestamp']),Spacer(1,12),text('Payment terms','Heading2')])
    if order.get('document_kind')=='credit_note':story.append(text('Any refund or recovery adjustment requires separate reconciliation.'))
    elif order.get('payment_method')=='cod':story.append(text('COD — full payment on delivery or collection. No salary deduction.'))
    else:
        story.append(text('Salary deduction — '+str(len(order['payments']))+' installment(s).'))
        pay=Table([[text('Payroll month'),text('Scheduled deduction')]]+[[text(x['month']),text(money(x['amount_cents']))] for x in order['payments']],colWidths=[261,262],repeatRows=1);pay.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e5eddf')),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8)]));story.extend([Spacer(1,10),pay])
    story.extend([Spacer(1,14),text(notice)])
    if order.get('sales_order_number'):story.append(text('Sales order number: '+order['sales_order_number']))
    def footer(canvas,doc):
        canvas.saveState();canvas.setFont('Helvetica',8);canvas.drawString(36,25,'CBL Staff Shop · '+title+' · Not proof of payment');canvas.drawRightString(A4[0]-36,25,'Page '+str(doc.page))
        if order.get('deleted_at'):canvas.setFillColor(colors.HexColor('#a52b21'));canvas.drawRightString(A4[0]-36,A4[1]-20,'DELETED')
        canvas.restoreState()
    doc.build(story,onFirstPage=footer,onLaterPages=footer);stream.seek(0);return stream
