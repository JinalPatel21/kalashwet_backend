"""
Django settings for kalashwet_backend project.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/6.0/ref/settings/
"""

import base64
from datetime import timedelta
import mimetypes
from pathlib import Path

mimetypes.add_type('image/webp', '.webp')
mimetypes.add_type('image/avif', '.avif')
from corsheaders.defaults import default_headers
import dotenv
import os
import sys
from kalashwet_backend.setting.function import *


def get_env_path():
    from pathlib import Path
    CURRENT_DIR = Path(__file__).resolve().parent
    BASE_DIR = CURRENT_DIR.parent
    return Path(BASE_DIR, '.env')


dotenv.load_dotenv(str(get_env_path()))


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# SECURITY WARNING: keep the secret key used in production secret!
# Stored base64-encoded in .env; decode it back to the real key here.
SECRET_KEY = base64.b64decode(os.environ['SECRET_KEY']).decode()

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = get_bool('DEBUG', False)
ALLOWED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', '').split(',') if h.strip()]
LIVE_RATE_FEED_URL = os.environ.get(
    'LIVE_RATE_FEED_URL',
    'https://bcast.moonstarinc.net:7768/VOTSBroadcastStreaming/Services/xml/GetLiveRateByTemplateID/moonstar',
).strip()
LIVE_RATE_PER_GRAM_DIVISOR = float(os.environ.get('LIVE_RATE_PER_GRAM_DIVISOR', '10'))
if DEBUG:
    for host in ['testserver', 'localhost', '127.0.0.1']:
        if host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(host)
CSRF_TRUSTED_ORIGINS = [
    o.strip().rstrip('/') for o in os.environ.get('CSRF_TRUSTED_ORIGINS', '').split(',')
    if o.strip()
]

# Toggles DRF's BrowsableAPIRenderer and Django Admin gate.
IS_BROWSABLE = get_bool('IS_BROWSABLE', False)
ADMIN_ENABLED = get_bool('ADMIN_ENABLED', DEBUG)
ADMIN_URL = os.environ.get('ADMIN_URL', 'admin/')


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'django_filters',
    'django_celery_beat',

    # Core & shared storefront / ERP domain apps
    'core.apps.CoreConfig',
    'user',
    'pricing',
    'catalog',
    'orders',
    'payments',
    'designs.apps.DesignsConfig',
    'inventory.apps.InventoryConfig',
    'karigar.apps.KarigarConfig',
    'billing.apps.BillingConfig',
    'accounting.apps.AccountingConfig',
    'operations.apps.OperationsConfig',
    'reports.apps.ReportsConfig',
    'crm.apps.CrmConfig',

    'corsheaders',
]
if DEBUG:
    INSTALLED_APPS.append('debug_toolbar')


CORS_ALLOWED_ORIGINS = [
    origin.strip().rstrip('/') for origin in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',')
    if origin.strip()
]

CORS_ALLOW_ALL_ORIGINS = DEBUG and not CORS_ALLOWED_ORIGINS
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_PRIVATE_NETWORK = DEBUG
CORS_ALLOW_HEADERS = (*default_headers, 'ngrok-skip-browser-warning')


DEBUG_TOOLBAR_PANELS = [
    "debug_toolbar.panels.history.HistoryPanel",
    "debug_toolbar.panels.versions.VersionsPanel",
    "debug_toolbar.panels.timer.TimerPanel",
    "debug_toolbar.panels.settings.SettingsPanel",
    "debug_toolbar.panels.headers.HeadersPanel",
    "debug_toolbar.panels.request.RequestPanel",
    "debug_toolbar.panels.sql.SQLPanel",
    "debug_toolbar.panels.staticfiles.StaticFilesPanel",
    "debug_toolbar.panels.templates.TemplatesPanel",
    "debug_toolbar.panels.alerts.AlertsPanel",
    "debug_toolbar.panels.cache.CachePanel",
    "debug_toolbar.panels.signals.SignalsPanel",
    "debug_toolbar.panels.redirects.RedirectsPanel",
]

AUTH_USER_MODEL = 'user.User'


REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': (
        ['rest_framework.renderers.JSONRenderer', 'rest_framework.renderers.BrowsableAPIRenderer']
        if IS_BROWSABLE else
        ['rest_framework.renderers.JSONRenderer']
    ),
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
    ],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],

    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],

    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.LimitOffsetPagination',
    'PAGE_SIZE': get_int('MAX_PAGE_SIZE', 20),

    'DEFAULT_THROTTLE_CLASSES': ['rest_framework.throttling.ScopedRateThrottle'],
    'DEFAULT_THROTTLE_RATES': {
        'login': os.environ.get('THROTTLE_LOGIN', '10/min'),
        'public_lookup': os.environ.get('THROTTLE_PUBLIC_LOOKUP', '20/min'),
        'cart_quote': os.environ.get('THROTTLE_CART_QUOTE', '60/min'),
        'register': os.environ.get('THROTTLE_REGISTER', '10/hour'),
        'token_refresh': os.environ.get('THROTTLE_TOKEN_REFRESH', '60/min'),
        'password_reset': os.environ.get('THROTTLE_PASSWORD_RESET', '5/hour'),
        'review': os.environ.get('THROTTLE_REVIEW', '20/hour'),
        'newsletter': os.environ.get('THROTTLE_NEWSLETTER', '10/hour'),
        'password_reset_confirm': os.environ.get('THROTTLE_PASSWORD_RESET_CONFIRM', '20/hour'),
    },
}

# Password reset links: valid for 1 hour, and they point at the storefront.
PASSWORD_RESET_TIMEOUT = 60 * 60
# Website address used in reset emails when the request's own origin is not
# one of CORS_ALLOWED_ORIGINS. Set it to the live site, e.g. https://kalashwet.com
STOREFRONT_URL = os.environ.get('STOREFRONT_URL', '').strip().rstrip('/')


MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'kalashwet_backend.middleware.HealthCheckMiddleware',
    'kalashwet_backend.middleware.AdminGateMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'pricing.middleware.MetalRateMemoMiddleware',
    'kalashwet_backend.middleware.ActivityLogMiddleware',
]

ROOT_URLCONF = 'kalashwet_backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'kalashwet_backend.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'kalashwet'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'Asia/Kolkata'

USE_I18N = True

USE_TZ = True


# Default primary key field type
# https://docs.djangoproject.com/en/6.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Short-lived access tokens limit what a leaked token (they sit in browser
# storage) can do; all three clients renew them silently with the refresh
# token, so users stay signed in for the refresh lifetime.
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=int(os.environ.get('JWT_ACCESS_MINUTES', '60'))),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=int(os.environ.get('JWT_REFRESH_DAYS', '7'))),
    "ROTATE_REFRESH_TOKENS": True
}


# TODO MEDIA SETTING
from .setting.media import *

# TODO VARIABLE SETTING
from .setting.variables import *

# TODO DEBUGTOOLBAR SETTING
from .setting.debugtoolbar import *


SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# --- Production hardening -------------------------------------------------
# All on by default when DEBUG is off; each can be overridden from the env.
# The test client speaks plain HTTP, so never redirect under `manage.py test`.
TESTING = len(sys.argv) > 1 and sys.argv[1] == 'test'
SECURE_SSL_REDIRECT = get_bool('SECURE_SSL_REDIRECT', not DEBUG) and not TESTING
SESSION_COOKIE_SECURE = get_bool('SESSION_COOKIE_SECURE', not DEBUG)
CSRF_COOKIE_SECURE = get_bool('CSRF_COOKIE_SECURE', not DEBUG)
# HSTS makes browsers refuse plain HTTP for this host. It starts at one hour;
# raise SECURE_HSTS_SECONDS (e.g. 31536000) once HTTPS is confirmed working.
SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '0' if DEBUG else '3600'))
SECURE_HSTS_INCLUDE_SUBDOMAINS = get_bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'

# Keep database connections open between requests instead of reconnecting.
DATABASES['default']['CONN_MAX_AGE'] = int(os.environ.get('DB_CONN_MAX_AGE', '60'))
DATABASES['default']['CONN_HEALTH_CHECKS'] = True

# Rate limits are counted in the cache. The default in-process cache gives
# every worker its own counters, so with N workers each limit is N times
# looser; set CACHE_URL (e.g. redis://localhost:6379/1) in production.
if os.environ.get('CACHE_URL'):
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache',
                          'LOCATION': os.environ['CACHE_URL']}}

# Without this, errors with DEBUG off only go to ADMINS by email (none are
# set), so payment and server errors would be invisible. Log to stderr for
# the process manager / container to collect.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'plain': {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'}},
    'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'}},
    'root': {'handlers': ['console'], 'level': os.environ.get('LOG_LEVEL', 'INFO')},
    'loggers': {'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False}},
}
