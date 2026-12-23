"""Django settings. Everything environment-specific comes from environment variables
so the same code runs on a laptop (SQLite) and in production (PostgreSQL)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Optional .env file (KEY=value per line) — used on hosts like PythonAnywhere.
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes", "on")


SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-key-change-me")
# Off unless asked for: a server that forgets to set DEBUG must not show error pages with code and settings.
DEBUG = env_bool("DEBUG", False)
if not DEBUG and SECRET_KEY.startswith("dev-only") and os.environ.get("SECRET_KEY") != "build":
    raise RuntimeError("Set a real SECRET_KEY environment variable (or DEBUG=true on your own computer)")
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "roster",
    "homecare",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "roster.middleware.CurrentOrganizationMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "roster.context_processors.membership",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: SQLite by default; set POSTGRES_DB (and friends) to use PostgreSQL.
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("SQLITE_PATH", BASE_DIR / "db.sqlite3"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("TIME_ZONE", "Africa/Cairo")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

# Shared by all server processes, so the login lock counts every attempt (memory cache is per process).
CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                      "LOCATION": os.environ.get("CACHE_DIR", BASE_DIR / ".cache")}}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

# Signed-in sessions end after 12 hours, or when the browser closes.
SESSION_COOKIE_AGE = 12 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

# Auto-scheduler: solver threads and time limit (small shared hosts: 1–2 threads).
SCHEDULER_WORKERS = int(os.environ.get("SCHEDULER_WORKERS", "8"))
SCHEDULER_TIME_LIMIT = int(os.environ.get("SCHEDULER_TIME_LIMIT", "25"))
# "Thorough" runs until the plan is proven best, or this many seconds (web requests on small hosts end near 5 min)
SCHEDULER_THOROUGH_LIMIT = int(os.environ.get("SCHEDULER_THOROUGH_LIMIT", "240"))


def env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


# Website + nurse app API (api/). Sites allowed to call the public API, e.g. https://vipcare.example
API_ALLOWED_ORIGINS = env_list("API_ALLOWED_ORIGINS")
SITE_ORG_SLUG = os.environ.get("SITE_ORG_SLUG", "")  # organization that receives website bookings

# New-booking alerts. Email needs EMAIL_HOST etc.; with none set, emails are printed to the server log.
BOOKING_EMAIL_TO = env_list("BOOKING_EMAIL_TO")
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
                               if os.environ.get("EMAIL_HOST") else "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "VIP Care <no-reply@localhost>")
# WhatsApp Cloud API (Meta). The template must be approved in WhatsApp Manager first.
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
BOOKING_WHATSAPP_TO = os.environ.get("BOOKING_WHATSAPP_TO", "")  # the team's number, e.g. 201001234567
WHATSAPP_TEMPLATE = os.environ.get("WHATSAPP_TEMPLATE", "new_booking")
WHATSAPP_TEMPLATE_LANG = os.environ.get("WHATSAPP_TEMPLATE_LANG", "en")
WHATSAPP_API_VERSION = os.environ.get("WHATSAPP_API_VERSION", "v21.0")

# Paymob (Egypt) online payments. Keys from the Paymob dashboard; test keys work the same way.
PAYMOB_SECRET_KEY = os.environ.get("PAYMOB_SECRET_KEY", "")
PAYMOB_PUBLIC_KEY = os.environ.get("PAYMOB_PUBLIC_KEY", "")
PAYMOB_HMAC_SECRET = os.environ.get("PAYMOB_HMAC_SECRET", "")
PAYMOB_INTEGRATION_IDS = [int(x) if x.isdigit() else x for x in env_list("PAYMOB_INTEGRATION_IDS")]
PAYMOB_INTENTION_URL = os.environ.get("PAYMOB_INTENTION_URL", "https://accept.paymob.com/v1/intention/")
PAYMOB_CHECKOUT_URL = os.environ.get("PAYMOB_CHECKOUT_URL", "https://eg.checkout.paymob.com/")
PAYMOB_RETURN_URL = os.environ.get("PAYMOB_RETURN_URL", "")  # where families land after paying, e.g. the website

# Assistant (Claude API). Off until a key is set.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
ASSISTANT_MODEL = os.environ.get("ASSISTANT_MODEL", "claude-sonnet-5-6")  # bookings and harder questions
ASSISTANT_SMALL_MODEL = os.environ.get("ASSISTANT_SMALL_MODEL", "claude-haiku-5-5")  # short first questions
ASSISTANT_DAILY_LIMIT = int(os.environ.get("ASSISTANT_DAILY_LIMIT", "200"))  # AI answers a day, to cap the bill
