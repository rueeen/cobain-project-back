import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
DEBUG = os.getenv("DEBUG", "True").lower() == "true"
SECRET_KEY = os.getenv("SECRET_KEY") or (
    "django-insecure-local-only-observatorio-arica-dev-key" if DEBUG else ""
)
if not SECRET_KEY:
    raise ImproperlyConfigured("SECRET_KEY es obligatoria en producción.")


def lista_env(nombre, defecto=""):
    return [valor.strip() for valor in os.getenv(nombre, defecto).split(",") if valor.strip()]


ALLOWED_HOSTS = lista_env("ALLOWED_HOSTS", "localhost,127.0.0.1")
CORS_ALLOWED_ORIGINS = lista_env("CORS_ALLOWED_ORIGINS", "http://localhost:5173")
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "corsheaders", "rest_framework", "observatorio",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": os.getenv("DB_NAME") or BASE_DIR / "db.sqlite3",
}}
if os.getenv("DB_ENGINE") == "mysql":
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ["DB_NAME"],
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ["DB_HOST"],
        "PORT": os.getenv("DB_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'"},
    }
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validador}"}
    for validador in (
        "UserAttributeSimilarityValidator", "MinimumLengthValidator",
        "CommonPasswordValidator", "NumericPasswordValidator",
    )
]
LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
}
MAX_ARTICULOS_POR_EJECUCION = int(os.getenv("MAX_ARTICULOS_POR_EJECUCION", "30"))
SERPER_API_KEY = os.getenv("SERPER_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
MAX_BUSQUEDAS_POR_EJECUCION = int(os.getenv("MAX_BUSQUEDAS_POR_EJECUCION", "20"))
BUSQUEDA_PERIODO_DEFECTO = os.getenv("BUSQUEDA_PERIODO_DEFECTO", "w")
FRECUENCIA_BUSQUEDA_DIAS = int(os.getenv("FRECUENCIA_BUSQUEDA_DIAS", "7"))
SERPER_USD_POR_1000 = os.getenv("SERPER_USD_POR_1000", "1.00")
SERPER_ACTIVO = os.getenv("SERPER_ACTIVO", "False").lower() == "true"
TERMINOS_FILTRO = os.getenv(
    "TERMINOS_FILTRO",
    "suicid|se quito la vida|quitarse la vida|autoeliminacion|autoinfligid|atento contra su vida|atentar contra su vida",
).split("|")
DEIS_URL_PLANTILLA = os.getenv(
    "DEIS_URL_PLANTILLA",
    "https://repositoriodeis.minsal.cl/DatosAbiertos/VITALES/DEFUNCIONES_FUENTE_DEIS_{desde}_{hasta}_{fecha}.zip",
)
DEIS_ANIO_DESDE = int(os.getenv("DEIS_ANIO_DESDE", "2024"))
DEIS_ANIO_HASTA = int(os.getenv("DEIS_ANIO_HASTA", "2026"))
DEIS_ACTUALIZAR_EN_PIPELINE = os.getenv("DEIS_ACTUALIZAR_EN_PIPELINE", "False").lower() == "true"
