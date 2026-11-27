"""Run once locally to generate private development secrets."""
from pathlib import Path
import secrets
from cryptography.fernet import Fernet
p=Path(__file__).parent/'.env'
s=p.read_text()
for name,value in [('SECRET_KEY',secrets.token_hex(32)),('TOKEN_ENCRYPTION_KEY',Fernet.generate_key().decode()),('BOOTSTRAP_TOKEN',secrets.token_urlsafe(32))]:
    s=s.replace(name+'=\n',name+'='+value+'\n')
p.write_text(s)
print('Generated missing secrets in .env. Use BOOTSTRAP_TOKEN for first-run setup. Keep it private.')
