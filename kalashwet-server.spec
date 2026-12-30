# PyInstaller recipe for kalashwet-server.exe (the server inside the desktop installer).
#   .venv\Scripts\python.exe -m PyInstaller kalashwet-server.spec --noconfirm
# Output: dist\kalashwet-server\  (the ERP installer picks it up from there).
# The .env file is NOT included: the installed app writes its own settings.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

LOCAL_APPS = [
    'kalashwet_backend', 'core', 'user', 'pricing', 'catalog', 'orders', 'payments', 'designs',
    'inventory', 'karigar', 'billing', 'accounting', 'operations', 'reports', 'crm',
]
LIBRARIES = [
    'django', 'rest_framework', 'rest_framework_simplejwt', 'rest_framework_recursive', 'django_filters',
    'django_celery_beat', 'timezone_field', 'corsheaders', 'storages', 'celery', 'kombu', 'dotenv',
]

import os


def app_modules(package):
    """Every .py file of one of our apps, read from the folder (importing them
    here would need a running Django)."""
    found = []
    for folder, dirs, files in os.walk(package):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'tests')]
        if '__init__.py' not in files:
            continue
        base = folder.replace(os.sep, '.')
        found.append(base)
        found += [f'{base}.{f[:-3]}' for f in files if f.endswith('.py') and f != '__init__.py']
    return found


hidden = ['psycopg2', 'PIL', 'tzdata', 'zoneinfo', 'cron_descriptor', 'crontab']
for name in LOCAL_APPS:
    # Django finds models, migrations, management commands, admin and URL
    # files by name at run time, so every one of them has to be inside.
    hidden += app_modules(name)
for name in LIBRARIES:
    hidden += collect_submodules(name, filter=lambda m: '.tests' not in m and '.gis' not in m, on_error='ignore')

datas = [
    ('orders/templates', 'orders/templates'),
    ('orders/static', 'orders/static'),
    ('user/templates', 'user/templates'),
]
for name in ['django', 'rest_framework', 'django_celery_beat', 'django_filters', 'timezone_field', 'tzdata']:
    datas += collect_data_files(name)

a = Analysis(
    ['server_entry.py'],
    pathex=['.'],
    hiddenimports=hidden,
    datas=datas,
    excludes=['debug_toolbar', 'django_stubs_ext', 'mypy', 'tkinter', 'pytest', 'IPython'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='kalashwet-server',
    console=True,  # the desktop app hides the window; its output goes to server.log
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name='kalashwet-server', upx=False)
