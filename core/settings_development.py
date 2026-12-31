"""Configuración local sin secretos. Seleccionar con --settings=core.settings_development.

No importa core.settings ni modifica el arranque de IIS/producción.
Las integraciones necesitan configuración privada explícita en el equipo local.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CORE_DIR = str(BASE_DIR)
# WeasyPrint requiere GTK/Pango en Windows. Ruta local o instalación explícita.
if os.name == 'nt':
    _gtk_dir = Path(os.environ.get('GTK_DLL_DIRECTORY', str(BASE_DIR / 'gtk' / 'bin')))
    if _gtk_dir.is_dir():
        _gtk_dll_handle = os.add_dll_directory(str(_gtk_dir))

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'terraview-local-development-only')
DEBUG = True
ALLOWED_HOSTS = ['localhost', '127.0.0.1', 'testserver']
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
INSTALLED_APPS = [
    'django.contrib.admin', 'django.contrib.auth', 'django.contrib.contenttypes',
    'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles',
    'django.contrib.sites', 'django.contrib.humanize', 'apps.home',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.home.middleware_archivo_citacion.CitacionArchivadaMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
ROOT_URLCONF = 'core.urls'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [BASE_DIR / 'apps' / 'templates'], 'APP_DIRS': True,
    'OPTIONS': {'context_processors': [
        'django.template.context_processors.debug', 'django.template.context_processors.request',
        'django.contrib.auth.context_processors.auth',
        'django.contrib.messages.context_processors.messages',
        'custom_context_processor.get_users_active', 'apps.home.context_processors.empresa_context',
    ]},
}]
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': BASE_DIR / 'local.sqlite3'}}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'
LANGUAGE_CODE = 'es-cl'
TIME_ZONE = 'America/Santiago'
USE_I18N = True
USE_TZ = True
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'apps' / 'static']
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
SITE_ID = 1

# Tanto la vista como el POST requieren habilitación explícita.
TICKET_MANUAL = os.getenv("TICKET_MANUAL", "").strip().lower() == "true"
# Sin excepciones QA por defecto. El backend también valida empresa/sociedad SAP.
QA_PESAJE = os.environ.get('QA_PESAJE', 'False').strip().lower() in {'1', 'true', 'yes', 'on'}
# core.settings carga .env antes de importar este módulo. Respetar la bandera
# explícita; la política común exige además empresa 2 y destino SAP QA válido.
QA_PESAJE_SBH = os.environ.get('QA_PESAJE_SBH', 'False').strip().lower() in {'1', 'true', 'yes', 'on'}
QA_PESAJE_TERRAMAR = False
SAP_RECEPCION_PREVIEW_ENABLED = False
SAP_DESPACHO_PREVIEW_ENABLED = False
SAP_RECEPCION_ENVIAR_LOTE_EN_UPDATE_DRAFT = False
SAP_GOODS_RECEIPT_DRAFT_SERIES = 17
SAP_GOODS_RECEIPT_DRAFT_OBJECT_CODE = 'oPurchaseDeliveryNotes'
