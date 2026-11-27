"""Optional separate worker. Set NOTIFICATION_WORKER_ENABLED=false in the web process."""
import os,time
os.environ['NOTIFICATION_WORKER_ENABLED']='false'
from app import create_app
from app.sale_notifications import process_next
app=create_app()
if app.config['DEMO']:raise SystemExit('Sale email notifications are disabled in demo mode.')
while True:
    try:worked=process_next(app)
    except Exception:app.logger.warning('Notification worker failed; queued jobs retained.');worked=False
    time.sleep(.25 if worked else 3)
