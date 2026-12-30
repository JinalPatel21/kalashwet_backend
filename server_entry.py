"""Start the Kalashwet server inside the installed desktop app (kalashwet-server.exe).

Built with PyInstaller (kalashwet-server.spec); the desktop app starts it. It is
not used when you run the backend from PyCharm (manage.py runserver).

    kalashwet-server.exe              update the database tables, then serve on ERP_BIND
    kalashwet-server.exe check-db     only test the database connection (setup screen)

Settings come from the file named by KALASHWET_ENV_FILE, which the desktop
app's first-start setup screen writes. No passwords are built into the program.
"""
import os
import sys


def load_settings():
    env_file = os.environ.get('KALASHWET_ENV_FILE', '')
    if env_file and os.path.isfile(env_file):
        import dotenv
        dotenv.load_dotenv(env_file, override=True)
    # The desktop app has no web server in front of Django: Django serves the
    # photos itself, and requests only arrive through the app on this PC or
    # from the shop's counter PCs.
    os.environ.setdefault('DEBUG', 'False')
    os.environ.setdefault('SERVE_MEDIA', 'True')
    os.environ.setdefault('ALLOWED_HOSTS', '*')
    # Plain http inside the shop (no certificate on 127.0.0.1 or a counter
    # PC's address), so the website's https-only rules stay off here.
    for name in ('SECURE_SSL_REDIRECT', 'SESSION_COOKIE_SECURE', 'CSRF_COOKIE_SECURE'):
        os.environ.setdefault(name, 'False')
    os.environ.setdefault('SECURE_HSTS_SECONDS', '0')
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kalashwet_backend.settings')


def check_db():
    """Print OK, or the reason the database can't be reached, for the setup screen."""
    os.environ['ERP_BACKUP_TIMER'] = '0'  # a quick test, not a running server
    try:
        import django
        django.setup()
        from django.db import connection
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.catalog_product') IS NOT NULL")
            has_data = cursor.fetchone()[0]
        print('OK' if has_data else 'OK-EMPTY')
        return 0
    except Exception as exc:  # shown to the person on the setup screen
        print(f'ERROR {exc}'.strip().splitlines()[0])
        return 2


def serve():
    import django
    django.setup()
    from django.core.management import call_command
    # After an update the new program may bring new tables or columns.
    call_command('migrate', interactive=False, verbosity=1)
    bind = os.environ.get('ERP_BIND', '127.0.0.1:8000')
    print(f'Kalashwet server on http://{bind}', flush=True)
    call_command('runserver', bind, use_reloader=False, skip_checks=True)
    return 0


def main():
    load_settings()
    if len(sys.argv) > 1 and sys.argv[1] == 'check-db':
        return check_db()
    return serve()


if __name__ == '__main__':
    sys.exit(main())
