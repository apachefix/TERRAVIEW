"""Pruebas de cierre SBH en SQLite desechable, sin usar la BD configurada.

Ejecutar: venv/Scripts/python.exe -m apps.home.tests.run_sbh_cierre
"""
import os
import sys


def main():
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.MIGRATION_MODULES = {'home': None}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    settings.ALLOWED_HOSTS = ['testserver', 'localhost']
    settings.STATICFILES_DIRS = []
    import django
    django.setup()
    from django.core.management import call_command
    call_command('migrate', run_syncdb=True, skip_checks=True, verbosity=0)
    from django.test.runner import DiscoverRunner
    return bool(DiscoverRunner(verbosity=1).run_tests(sys.argv[1:] or [
        'apps.home.tests.test_sbh_cierre_borrador',
        'apps.home.tests.test_sbh_cierre_40262_romana',
        'apps.home.tests.test_sbh_cierre_40265_saldo_aviso',
        'apps.home.tests.test_operacion_planta_autorizar_salida_visual',
    ]))


if __name__ == '__main__':
    raise SystemExit(main())
