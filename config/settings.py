"""
Django settings for config project.
"""
import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Optional local .env support (hosts inject env vars directly)
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / '.env')
except ImportError:
    pass

# Default False so a missing env var in production does not enable debug pages.
DEBUG = os.environ.get('DJANGO_DEBUG', 'False').lower() in ('1', 'true', 'yes')

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'django-insecure-dev-only-change-me'
    else:
        raise ImproperlyConfigured(
            'DJANGO_SECRET_KEY environment variable is required when DEBUG is False'
        )

# Vercel sets VERCEL=1 plus the deployment's own hostnames.
ON_VERCEL = bool(os.environ.get('VERCEL'))
VERCEL_HOSTS = sorted({
    os.environ[name]
    for name in ('VERCEL_URL', 'VERCEL_BRANCH_URL', 'VERCEL_PROJECT_PRODUCTION_URL')
    if os.environ.get(name)
})

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        'DJANGO_ALLOWED_HOSTS',
        'localhost,127.0.0.1',
    ).split(',')
    if host.strip()
] + VERCEL_HOSTS

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('CSRF_TRUSTED_ORIGINS', '').split(',')
    if origin.strip()
] + [f'https://{host}' for host in VERCEL_HOSTS]
# Local defaults when developing. Production must set CSRF_TRUSTED_ORIGINS
# to the exact app origin(s) — no wildcard defaults.
if not CSRF_TRUSTED_ORIGINS:
    if DEBUG:
        CSRF_TRUSTED_ORIGINS = [
            'http://127.0.0.1:8000',
            'http://localhost:8000',
        ]
    else:
        raise ImproperlyConfigured(
            'CSRF_TRUSTED_ORIGINS must be set to your exact HTTPS origin(s) when DEBUG is False'
        )

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'analytics',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'analytics.demo.demo_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

if ON_VERCEL and not os.environ.get('DATABASE_URL'):
    # Vercel's disk is temporary, so a SQLite fallback would silently lose data.
    raise ImproperlyConfigured('DATABASE_URL must be set on Vercel')

DATABASES = {
    'default': dj_database_url.config(
        default=f'sqlite:///{BASE_DIR / "db.sqlite3"}',
        conn_max_age=600,
        conn_health_checks=True,
        # Neon's pooled connections do not support server-side cursors.
        disable_server_side_cursors=ON_VERCEL,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Rate limits and cached insights live here. Vercel runs several short-lived
# instances, so they share a database table (created by createcachetable).
if ON_VERCEL:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
            'LOCATION': 'django_cache',
            'TIMEOUT': 300,
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'salesdash-cache',
            'TIMEOUT': 300,
        }
    }

# Vercel rejects request bodies over 4.5 MB and keeps no files between requests.
MAX_UPLOAD_BYTES = 4_300_000 if ON_VERCEL else 10_000_000
STORE_UPLOADS = not ON_VERCEL
# Vercel overwrites this header itself, so visitors cannot spoof it there.
CLIENT_IP_HEADER = 'HTTP_X_REAL_IP' if ON_VERCEL else None
if ON_VERCEL:
    os.environ.setdefault('MPLCONFIGDIR', '/tmp/matplotlib')  # imported by Prophet

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'login'

# AI chat. Both providers share the same request format. Groq is used when its key
# is set because it has a free API tier; Mistral's API needs billing enabled.
if os.environ.get('GROQ_API_KEY'):
    AI_CHAT = {
        'provider': 'Groq',
        'url': 'https://api.groq.com/openai/v1/chat/completions',
        'api_key': os.environ['GROQ_API_KEY'].strip(),
        'model': os.environ.get('AI_MODEL', 'openai/gpt-oss-20b'),
        'extra': {'reasoning_effort': 'low'},
    }
else:
    AI_CHAT = {
        'provider': 'Mistral',
        'url': 'https://api.mistral.ai/v1/chat/completions',
        'api_key': os.environ.get('MISTRAL_API_KEY', '').strip(),
        'model': os.environ.get('AI_MODEL', 'mistral-small-latest'),
        'extra': {},
    }

# Invalidate cookies signed with the old committed SECRET_KEY
CSRF_COOKIE_NAME = 'csrftoken_v2'
SESSION_COOKIE_NAME = 'sessionid_v2'

# Store CSRF secret in the session (avoids Brave/cookie sync mismatches
# where the form token and csrftoken cookie drift apart).
CSRF_USE_SESSIONS = True
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SAMESITE = 'Lax'

# Always harden against clickjacking / MIME sniffing (safe in DEBUG too)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_REFERRER_POLICY = 'same-origin'

# Only trust forwarded HTTPS headers behind a real proxy (Vercel)
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', 'True').lower() in (
        '1', 'true', 'yes',
    )
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

CSRF_FAILURE_VIEW = 'analytics.views.csrf_failure'
