"""Invoice email delivery after the committed order; errors never discard orders."""
import json,os,time,smtplib,ssl
from jinja2 import TemplateNotFound
from email.message import EmailMessage
from flask import render_template
from .domain import now
from .email_auth import send_message
from .database import connect
from .order_documents import document_order, document_context

class InvoiceEmailError(RuntimeError):
    def __init__(self,code):
        self.code=code
        super().__init__(code)

INVOICE_ERROR_HINTS={
    'RECIPIENT_MISSING':'This order has no recorded employee email. Demo or older orders may not have a real recipient.',
    'SENDER_MISSING':'Set SMTP_FROM in .env and restart Flask.',
    'REPORTLAB_MISSING':'Run python -m pip install -r requirements.txt using the same environment that runs Flask.',
    'INVOICE_TEMPLATE_MISSING':'Extract the invoice templates from the invoice patch into app/templates.',
    'INVOICE_FILE_MISSING':'Check app/static/logo.png and that all invoice patch files were installed.',
    'INVOICE_DATA_INVALID':'An expected field is missing or invalid in this order. Check the saved order before retrying.',
    'PDF_GENERATION_FAILED':'The invoice PDF could not be generated. Run the local invoice diagnostic.',
    'SMTP_AUTH_FAILED':'The mail server rejected authentication. Check the mailbox username and password.',
    'SMTP_RECIPIENT_REFUSED':'The mail server rejected the employee recipient address.',
    'SMTP_SENDER_REFUSED':'The mail server rejected the From address. Use the authenticated mailbox.',
    'SMTP_MESSAGE_REJECTED':'The mail server rejected the invoice message or attachment. Check mailbox sending limits and provider logs.',
    'SMTP_TLS_FAILED':'Check the encryption and port pairing: SSL/465 or STARTTLS/587.',
    'SMTP_TIMEOUT':'The SMTP connection timed out. Check network access to the configured mail port.',
    'SMTP_CONNECTION_FAILED':'Could not connect to the SMTP server. Check host, port and network access.',
    'SMTP_DISCONNECTED':'The SMTP server disconnected. Check provider logs before retrying.',
    'SMTP_FEATURE_UNAVAILABLE':'The SMTP server does not support the requested authentication or TLS feature.',
    'SMTP_CONFIG_INVALID':'Check SMTP_HOST, SMTP_PORT, SMTP_SECURITY, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM.',
    'SMTP_ERROR':'The SMTP server rejected this operation. Check provider logs.',
    'INVOICE_EMAIL_FAILED':'Invoice email failed. Run the local invoice diagnostic.',
}

def error_code(error,stage='invoice'):
    if isinstance(error,InvoiceEmailError):return error.code
    if isinstance(error,ModuleNotFoundError) and (error.name or '').split('.')[0]=='reportlab':return 'REPORTLAB_MISSING'
    if isinstance(error,TemplateNotFound):return 'INVOICE_TEMPLATE_MISSING'
    if isinstance(error,FileNotFoundError):return 'INVOICE_FILE_MISSING'
    if stage=='smtp':
        for kind,code in [(smtplib.SMTPAuthenticationError,'SMTP_AUTH_FAILED'),(smtplib.SMTPRecipientsRefused,'SMTP_RECIPIENT_REFUSED'),(smtplib.SMTPSenderRefused,'SMTP_SENDER_REFUSED'),(smtplib.SMTPDataError,'SMTP_MESSAGE_REJECTED'),(smtplib.SMTPNotSupportedError,'SMTP_FEATURE_UNAVAILABLE'),(smtplib.SMTPServerDisconnected,'SMTP_DISCONNECTED'),(smtplib.SMTPConnectError,'SMTP_CONNECTION_FAILED'),(ssl.SSLError,'SMTP_TLS_FAILED'),(TimeoutError,'SMTP_TIMEOUT'),(smtplib.SMTPException,'SMTP_ERROR'),(OSError,'SMTP_CONNECTION_FAILED'),(ValueError,'SMTP_CONFIG_INVALID'),(KeyError,'SMTP_CONFIG_INVALID')]:
            if isinstance(error,kind):return code
        return 'SMTP_ERROR'
    if isinstance(error,(KeyError,TypeError,ValueError)):return 'INVOICE_DATA_INVALID'
    return 'PDF_GENERATION_FAILED' if stage=='pdf' else 'INVOICE_EMAIL_FAILED'

def send_invoice(order):
    order=document_order(order)
    recipient=order['employee'].get('email','')
    sender=os.getenv('SMTP_FROM','')
    if not recipient:raise InvoiceEmailError('RECIPIENT_MISSING')
    if not sender:raise InvoiceEmailError('SENDER_MISSING')
    msg=EmailMessage();msg['From']=sender;msg['To']=recipient
    title,notice=document_context(order)
    number=order.get('document_number') or order.get('invoice_number','CBL-'+order['id'].upper())
    msg['Subject']=('DELETED · ' if order.get('deleted_at') else '')+'CBL '+title.lower()+' '+number
    msg['Message-ID']='<invoice-'+order['id']+'-'+str(time.time_ns())+'@propawfm.com>'
    status='DELETED' if order.get('deleted_at') else order['order_status']
    lines='\n'.join(f"{x['description']} ({x['sku']}): {x['quantity']} {x['uom']} - JMD {x['total_cents']/100:,.2f}" for x in order['lines'])
    details=''
    if order.get('document_issued_at'):details+='\nDocument issued: '+order['document_issued_at']+'. Status and terms reflect issuance; later changes may exist.'
    if order.get('document_note'):details+='\nDocument note: '+order['document_note']
    if order.get('credit_for_invoice'):details+='\nAdjustment for invoice: '+str(order['credit_for_invoice'])
    if order.get('document_kind') in {'invoice','proforma'}:
        details+='\nOriginal employee authorization: '+order.get('authorization','')+'\nRecorded by '+order.get('employee_signature','')+' at '+order.get('authorization_timestamp','')
    msg.set_content(f"Hello {order['employee']['name']},\n\nYour {title.lower()} {number} is attached.\n{notice}\nStatus: {status}\n{lines}\nTotal: JMD {order['total_cents']/100:,.2f}\nPayment: {order.get('payment_method','credit')}{details}\n\nDeleting an order does not reverse existing collections or deductions.")
    html=render_template('invoice_email.html',order=order)
    msg.add_alternative(html,subtype='html')
    try:
        from .invoice_pdf import invoice_pdf
        content=invoice_pdf(order).getvalue()
    except Exception as error:raise InvoiceEmailError(error_code(error,'pdf')) from None
    msg.add_attachment(content,maintype='application',subtype='pdf',filename=number+'.pdf')
    try:send_message(msg)
    except Exception as error:raise InvoiceEmailError(error_code(error,'smtp')) from None

def deliver_invoice(app,order_id,automatic=False):
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE');r=db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()
        if not r:raise ValueError('Order not found.')
        order=json.loads(r[0]);last=order.get('invoice_email_attempt_epoch',0)
        if order.get('workflow_version'):
            from .order_documents import enqueue_document
            try:enqueue_document(db,order,order.get('current_document_id'),'invoice_email')
            except ValueError:
                if not automatic:raise
            return order
        if order.get('invoice_email_status')=='sending' or time.time()-last<60:
            if automatic:return order
            raise ValueError('Please wait before resending this invoice. A delivery may be in progress.')
        order.update(invoice_email_status='sending',invoice_email_attempt_epoch=time.time(),invoice_email_attempted_at=now().isoformat())
        db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(order),order_id))
    status='sent';failure=None
    try:
        with app.app_context():app.config.get('INVOICE_EMAIL_SENDER',send_invoice)(order)
    except Exception as error:
        failure=error_code(error);status='failed'
        app.logger.warning('Invoice email delivery failed [%s]; order remains saved. %s',failure,INVOICE_ERROR_HINTS.get(failure,''))
    with connect(app.config['DB']) as db:
        db.execute('BEGIN IMMEDIATE');latest=json.loads(db.execute('SELECT payload FROM orders WHERE id=?',(order_id,)).fetchone()[0])
        latest['invoice_email_status']=status
        latest['invoice_email_error_code']=failure
        if status=='sent':latest['invoice_email_sent_at']=now().isoformat()
        db.execute('UPDATE orders SET payload=? WHERE id=?',(json.dumps(latest),order_id))
        db.execute('INSERT INTO audit VALUES(?,?,?,?)',(now().isoformat(),'invoice_email','invoice_email_'+status,order_id))
    return latest
