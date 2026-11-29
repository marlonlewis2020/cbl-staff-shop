"""Run once locally to generate private development secrets."""
from pathlib import Path
import secrets
from cryptography.fernet import Fernet
from dotenv import dotenv_values, set_key


def initialize_secrets(path, skip=()):
    values = dotenv_values(path)
    for name, value in [
        ('SECRET_KEY', secrets.token_hex(32)),
        ('TOKEN_ENCRYPTION_KEY', Fernet.generate_key().decode()),
        ('BOOTSTRAP_TOKEN', secrets.token_urlsafe(32)),
    ]:
        if name not in skip and not values.get(name) and (name != 'BOOTSTRAP_TOKEN' or name in values):
            set_key(str(path), name, value)


if __name__ == '__main__':
    p = Path(__file__).parent / '.env'
    if not p.is_file():
        raise SystemExit('Create .env from .env.example before initializing secrets.')
    initialize_secrets(p)
    print('Generated missing secrets in .env. Use BOOTSTRAP_TOKEN for first-run setup. Keep it private.')
