"""Regresion de codigo activo: SQLite en memoria, sin migraciones ni red.

python -m apps.home.tests.run_produccion_sincronizada [etiquetas...]
Se crean tablas directamente desde los modelos actuales, solo en :memory:.
No se importa configuracion privada ni se ejecutan comandos de migracion.
"""
import os
import socket
import sys
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory


DEFAULT_TESTS = '''
    test_despacho_transportista_contractual
    test_camion_patio_guardia_multiple_modal
    test_camion_patio_modalidad
    test_patio_asociacion_destino
    test_iniciar_proforma
    test_proforma_mensual_terramar
    test_proforma_transportistas
    test_traslado_bodegas
    test_ticket_pesaje_reutilizacion_qa_sbh
    test_ticket_pesaje_qa_sbh
    test_ticket_pesaje_empresas
    test_ticket_pesaje_seguridad_global
    test_ticket_pesaje_parser_fecha.TicketPesajeParserTests
    test_ticket_pesaje_ventana_operacional
    test_ticket_pesaje_lectura_sin_recursion
    test_sap_transferencia_new_jersey_p3
    test_new_jersey_p3_cierre_unificado
    test_new_jersey_p3_origen_p2
    test_new_jersey_p3_conciliacion
    test_operacion_planta_autorizar_salida_visual
'''.split()


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    os.environ['TV_P3_RUN_BROWSER'] = '0'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.STATICFILES_DIRS = []
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
    with TemporaryDirectory(prefix='tv-produccion-tests-') as temporary, ExitStack() as stack:
        settings.MEDIA_ROOT = str(Path(temporary) / 'media')
        settings.TICKET_PESAJE_SHARED_PATH = str(Path(temporary) / 'share')
        settings.TICKET_PESAJE_LOCAL_PATH = str(Path(temporary) / 'tickets')
        for folder in (settings.MEDIA_ROOT, settings.TICKET_PESAJE_SHARED_PATH, settings.TICKET_PESAJE_LOCAL_PATH):
            Path(folder).mkdir()

        def blocked(*args, **kwargs):
            raise AssertionError('Servicio externo prohibido en pruebas de sincronizacion')

        # Asignacion directa: patch.stopall() de otras pruebas no retira la barrera.
        from requests.sessions import Session
        for obj, name in (
            (Session, 'request'), (Session, 'send'),
            (import_module('hdbcli.dbapi'), 'connect'),
            (import_module('pyodbc'), 'connect'),
            (import_module('win32com.client.dynamic'), 'Dispatch'),
            (socket, 'create_connection'), (socket.socket, 'connect'),
        ):
            original = getattr(obj, name)
            setattr(obj, name, blocked)
            stack.callback(setattr, obj, name, original)

        import django
        django.setup()
        from django.apps import apps
        from django.contrib.auth.management import create_permissions
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        from django.test.runner import DiscoverRunner

        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        # forms.py consulta catalogos durante discovery; deben existir previamente.
        with connection.schema_editor() as editor:
            for model in apps.get_models():
                if model._meta.managed and not model._meta.proxy:
                    editor.create_model(model)
            editor.create_model(MigrationRecorder.Migration)
        for app in apps.get_app_configs():
            create_permissions(app, verbosity=0, interactive=False)

        class MemorySchemaRunner(DiscoverRunner):
            def setup_databases(self, **kwargs):
                return []

            def teardown_databases(self, old_config, **kwargs):
                connection.close()

        labels = sys.argv[1:] or ['apps.home.tests.' + name for name in DEFAULT_TESTS]
        return bool(MemorySchemaRunner(verbosity=1, interactive=False).run_tests(labels))


if __name__ == '__main__':
    raise SystemExit(main())
