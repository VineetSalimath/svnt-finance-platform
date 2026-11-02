"""Initialize local directories and a generated secret; never create a default password."""
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parent.parent
data = Path(os.environ.get('SVNT_DATA_DIR', root / 'var')).resolve()
for folder in (data, data / 'uploads', data / 'reports', data / 'tmp'):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
secret = data / 'secret.key'
if not secret.exists():
    with secret.open('x', encoding='utf-8') as stream:
        stream.write(secrets.token_urlsafe(64))
    if os.name != 'nt':
        secret.chmod(0o600)
print('Local storage prepared. Secret is generated locally and excluded from source control.')
