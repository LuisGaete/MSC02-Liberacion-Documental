"""
Configuración de MSC-02 · Gestión de liberación documental.

Por defecto usa SQLite para que el sistema corra en cualquier PC con Python,
sin instalar nada más. Para la operación real y las pruebas de concurrencia
se usa PostgreSQL (DB_ENGINE=postgres en el archivo .env).

Las variables se leen del entorno o de un archivo .env en la raíz del proyecto.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _cargar_env(ruta: Path) -> None:
    """Lee un archivo .env simple (CLAVE=valor) sin dependencias externas."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip().strip('"').strip("'"))


_cargar_env(BASE_DIR / ".env")


def env(clave: str, defecto: str = "") -> str:
    return os.environ.get(clave, defecto)


SECRET_KEY = env("SECRET_KEY", "solo-desarrollo-cambiar-en-produccion")
DEBUG = env("DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Módulos de MSC-02 (monolito modular, EVA 2 sección 5)
    "identidad",
    "auditoria",
    "evidencias",
    "clientes",
    "reglas",
    "atencion",
    "continuidad",
    "integracion",
    "control",
    "metricas",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "identidad.context_processors.perfiles",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Base de datos -----------------------------------------------------------
if env("DB_ENGINE", "sqlite") == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", "msc02"),
            "USER": env("DB_USER", "msc02"),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "localhost"),
            "PORT": env("DB_PORT", "5432"),
            "ATOMIC_REQUESTS": False,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LOGIN_URL = "identidad:login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "identidad:login"

# --- Idioma y hora: todo se guarda con zona horaria y se muestra en Chile ---
LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- Almacenamiento privado de evidencias -----------------------------------
# Los respaldos (Finanzas, cédula, poder) NUNCA se sirven como archivos
# estáticos: viven fuera de STATIC y MEDIA públicos y solo se descargan a través
# de una vista que verifica el perfil y registra la lectura (RNF02).
ALMACEN_PRIVADO = Path(env("ALMACEN_PRIVADO", str(BASE_DIR / "almacen_privado")))
EVIDENCIA_MAX_BYTES = 10 * 1024 * 1024  # 10 MB por archivo (EVA 2, UI-04)
IMPORTACION_MAX_BYTES = 10 * 1024 * 1024  # 10 MB por Excel (EVA 2, UI-01)
IMPORTACION_MAX_FILAS = 50_000

# --- Auditoría documental (opcional) -----------------------------------------
# Si MONGO_URI está definido, el comando publicar_outbox envía los eventos a
# MongoDB. Sin él, la auditoría se consulta desde la tabla outbox de SQL.
MONGO_URI = env("MONGO_URI", "")
MONGO_DB = env("MONGO_DB", "msc02_auditoria")
MONGO_COLECCION = "eventos_auditoria"  # EVA 2, sección 9
# Retención de la auditoría en MongoDB (índice TTL). Propuesta: 6 años, a validar con el cliente.
# El outbox de SQL no se borra, así que MongoDB puede reconstruirse desde él.
MONGO_RETENCION_DIAS = int(env("MONGO_RETENCION_DIAS", "2190"))

SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
# Bloqueo por inactividad (S-04): la sesión vence tras 30 min sin uso.
SESSION_COOKIE_AGE = int(env("SESION_MINUTOS", "30")) * 60
SESSION_SAVE_EVERY_REQUEST = True

# --- Producción (servidor con HTTPS detrás de Nginx) --------------------------
# Con DEBUG=0 se exigen cookies seguras, HTTPS y una SECRET_KEY propia.
CSRF_TRUSTED_ORIGINS = [o for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o]
if not DEBUG:
    if SECRET_KEY == "solo-desarrollo-cambiar-en-produccion" or len(SECRET_KEY) < 40:
        raise RuntimeError("Con DEBUG=0 defina una SECRET_KEY propia de al menos 40 caracteres en .env")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env("FORZAR_HTTPS", "0") == "1"  # Nginx ya redirige a HTTPS
    SECURE_HSTS_SECONDS = int(env("HSTS_SEGUNDOS", "3600"))
    SECURE_REFERRER_POLICY = "same-origin"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    # Un 403 por perfil es un comportamiento esperado, no un error del sistema.
    "loggers": {"django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False}},
}
