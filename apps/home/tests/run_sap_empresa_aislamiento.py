"""SQLite desechable y prohibición de red SAP/DI/ODBC para esta regresión.

venv/Scripts/python.exe -m apps.home.tests.run_sap_empresa_aislamiento
"""
import os
import sys
from contextlib import ExitStack
from importlib import import_module


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.MIGRATION_MODULES = {'home': None}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.ALLOWED_HOSTS = ['testserver', 'localhost']
    settings.STATICFILES_DIRS = []
    import django
    django.setup()
    from django.test.runner import DiscoverRunner
    with ExitStack() as stack:
        def blocked(*args, **kwargs):
            raise AssertionError('Servicio externo prohibido en pruebas')
        # Asignaciones directas: los patch.stopall() de fixtures anteriores no
        # deben retirar la prohibición de red del proceso de pruebas.
        from requests.sessions import Session
        for obj, name in ((Session, 'request'), (Session, 'send'),
                          (import_module('hdbcli.dbapi'), 'connect'),
                          (import_module('pyodbc'), 'connect'),
                          (import_module('win32com.client.dynamic'), 'Dispatch'),
                          (import_module('socket'), 'create_connection')):
            original = getattr(obj, name)
            setattr(obj, name, blocked)
            stack.callback(setattr, obj, name, original)
        # forms.py consulta catálogos al importarse durante discovery.
        # Esta migración ocurre sólo en :memory:, antes de importar las vistas.
        from django.core.management import call_command
        call_command('migrate', run_syncdb=True, skip_checks=True, verbosity=0)
        return bool(DiscoverRunner(verbosity=1, interactive=False).run_tests(sys.argv[1:] or [
            'apps.home.tests.test_sap_empresa_aislamiento',
            'apps.home.tests.test_sap_centralization_final',
            'apps.home.tests.test_sap_di_proforma_central_config',
            'apps.home.tests.test_sap_di_proforma',
            'apps.home.tests.test_sap_config_read_write_separation',
            'apps.home.tests.test_sbh_borrador_calidad_planta.BorradorCalidadPlantaTests',
            'apps.home.tests.test_sbh_ruta_calidad_planta.RutaPatioPlantaTests',
            'apps.home.tests.test_sbh_cierre_borrador',
        ]))


if __name__ == '__main__':
    raise SystemExit(main())
