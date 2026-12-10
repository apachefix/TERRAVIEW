"""Runner aislado: SQLite efímero, sin conexiones SAP ni HTTP externos.

venv/Scripts/python.exe -m apps.home.tests.run_catalogo_terramar [test labels]
"""
import os
import sys
from unittest.mock import patch


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.MIGRATION_MODULES = {'home': None}
    settings.ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
    settings.STATICFILES_STORAGE = 'django.contrib.staticfiles.storage.StaticFilesStorage'
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
    settings.TERRAMAR_RECEPCION_SAP_GRUPOS_APROBADOS = ()
    import django
    django.setup()
    from django.test.runner import DiscoverRunner
    labels = sys.argv[1:] or ['apps.home.tests.test_catalogo_insumos_recepcion_terramar']
    with patch('apps.home.sap_di_api._connect_hana', side_effect=AssertionError('SAP real prohibido')), \
         patch('requests.sessions.Session.request', side_effect=AssertionError('HTTP externo prohibido')), \
         patch('hdbcli.dbapi.connect', side_effect=AssertionError('HANA real prohibido')):
        # forms.py consulta catálogos durante discovery, antes de crear la BD de tests.
        from django.core.management import call_command
        call_command('migrate', run_syncdb=True, skip_checks=True, verbosity=0)
        fallos = DiscoverRunner(verbosity=2, interactive=False).run_tests(labels)
    return bool(fallos)


if __name__ == '__main__':
    sys.exit(main())
