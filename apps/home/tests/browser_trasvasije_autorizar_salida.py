"""Chrome local sobre el POST y la página reales. SAP simulado y SQLite temporal.

Ejecutar: python -m apps.home.tests.browser_trasvasije_autorizar_salida
Definir CHROMEDRIVER con el controlador Chrome local instalado.
"""
import os
import json
from threading import Event
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:', 'ATOMIC_REQUESTS': True}}
    settings.STATICFILES_DIRS = [str(Path(__file__).resolve().parents[3] / 'apps/static')]
    settings.LOCAL_QA_ASSETS_ENABLED = True
    settings.TEMPLATES[0]['OPTIONS']['context_processors'].append('custom_context_processor.local_qa_assets')
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
    settings.SECURE_SSL_REDIRECT = settings.SESSION_COOKIE_SECURE = settings.CSRF_COOKIE_SECURE = False
    with TemporaryDirectory(prefix='tv-chrome-trasvasije-') as temp, ExitStack() as stack:
        settings.MEDIA_ROOT = str(Path(temp) / 'media')
        settings.TICKET_PESAJE_SHARED_PATH = str(Path(temp) / 'share')
        settings.TICKET_PESAJE_LOCAL_PATH = str(Path(temp) / 'tickets')
        for folder in (settings.MEDIA_ROOT, settings.TICKET_PESAJE_SHARED_PATH, settings.TICKET_PESAJE_LOCAL_PATH):
            Path(folder).mkdir()

        def blocked(*args, **kwargs):
            raise AssertionError('SAP real y red externa prohibidos')

        from requests.sessions import Session
        def only_local(original):
            def checked(self, item, *args, **kwargs):
                url = getattr(item, 'url', None) or kwargs.get('url') or (args[0] if args else '')
                if urlparse(url).hostname not in {'localhost', '127.0.0.1', '::1'}:
                    return blocked()
                return original(self, item, *args, **kwargs)
            return checked
        for obj, name, replacement in (
            (Session, 'request', only_local(Session.request)), (Session, 'send', only_local(Session.send)),
            (import_module('hdbcli.dbapi'), 'connect', blocked),
            (import_module('pyodbc'), 'connect', blocked),
            (import_module('win32com.client.dynamic'), 'Dispatch', blocked),
        ):
            original = getattr(obj, name)
            setattr(obj, name, replacement)
            stack.callback(setattr, obj, name, original)
        import django
        django.setup()
        from django.apps import apps
        from django.contrib.auth.management import create_permissions
        from django.contrib.staticfiles.testing import StaticLiveServerTestCase
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        from django.test.utils import setup_test_environment, teardown_test_environment
        import unittest
        from django.urls import reverse
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        with connection.schema_editor() as editor:
            for model in apps.get_models():
                if model._meta.managed and not model._meta.proxy:
                    editor.create_model(model)
            editor.create_model(MigrationRecorder.Migration)
        for app in apps.get_app_configs():
            create_permissions(app, verbosity=0, interactive=False)
        from apps.home.tests.test_trasvasije_ingreso_definitivo import TrasvasijePostAutorizarTests

        class Navegador(TrasvasijePostAutorizarTests, StaticLiveServerTestCase):
            def abrir_chrome(self):
                options = webdriver.ChromeOptions()
                for arg in ('--headless=new', '--window-size=1600,1400', '--disable-gpu', '--no-sandbox',
                            '--disable-background-networking', '--no-first-run', '--disable-extensions',
                            '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=localhost;127.0.0.1'):
                    options.add_argument(arg)
                options.set_capability('goog:loggingPrefs', {'browser': 'ALL', 'performance': 'ALL'})
                service = Service(os.environ['CHROMEDRIVER'], service_args=['--disable-build-check'])
                self.driver = webdriver.Chrome(service=service, options=options)
                self.addCleanup(self.driver.quit)
                self.wait = WebDriverWait(self.driver, 25)
                self.driver.get(self.live_server_url + '/static/assets/sweetalert2/dist/sweetalert2.min.css')
                self.driver.add_cookie({'name': settings.SESSION_COOKIE_NAME,
                                       'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'path': '/'})
                self.driver.get(self.live_server_url + reverse('operacion_planta_citacion', args=[40295]))

            def boton(self):
                boton = self.wait.until(lambda d: next((btn for btn in d.find_elements(
                    By.CSS_SELECTOR, '.btn-autorizar-salida-terramar[data-sap-trasvasije="true"]')
                    if btn.is_displayed() and btn.is_enabled()), None))
                self.driver.execute_script('arguments[0].scrollIntoView({block:"center"})', boton)
                return boton

            def alerta(self):
                self.wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '.swal2-popup').is_displayed())
                titulo = self.driver.find_element(By.CSS_SELECTOR, '.swal2-title').text
                mensaje = self.driver.find_element(By.CSS_SELECTOR, '.swal2-html-container').text
                self.assertFalse(self.driver.find_elements(By.CSS_SELECTOR, '.op-sap-authorization-progress'))
                return titulo, mensaje

            def cerrar_alerta(self):
                self.driver.find_element(By.CSS_SELECTOR, '.swal2-confirm').click()
                self.wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))

            def cantidad_posts(self):
                solicitudes = []
                for registro in self.driver.get_log('performance'):
                    evento = json.loads(registro['message'])['message']
                    if evento['method'] != 'Network.requestWillBeSent':
                        continue
                    solicitud = evento['params']['request']
                    if solicitud['method'] == 'POST' and urlparse(solicitud['url']).path == self.url:
                        solicitudes.append(evento['params']['requestId'])
                return len(set(solicitudes))

            def assert_exito_chrome(self):
                titulo, mensaje = self.alerta()
                self.assertIn('Salida autorizada', titulo)
                self.assertIn('DocEntry definitivo SAP: 924072', mensaje)
                self.assert_confirmado(26.83, 'MT')
                self.cerrar_alerta()
                self.wait.until(lambda d: 'CONFIRMAR SALIDA DE PLANTA' in d.find_element(By.TAG_NAME, 'body').text)

            def test_chrome_40295_doble_clic_y_espera(self):
                self.abrir_chrome()
                boton = self.boton()
                self.driver.get_log('performance')
                iniciado, liberar = Event(), Event()
                patch_real = self.remote.patch_json

                def patch_con_demora(*args, **kwargs):
                    iniciado.set()
                    if not liberar.wait(timeout=20):
                        raise AssertionError('La prueba no liberó la demora SAP')
                    return patch_real(*args, **kwargs)

                self.remote.patch_json = patch_con_demora
                try:
                    ActionChains(self.driver).double_click(boton).perform()
                    indicador = self.wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '.op-sap-authorization-progress'))
                    self.assertTrue(indicador.is_displayed())
                    self.assertIn('Validando y enviando a SAP…', indicador.text)
                    self.assertTrue(indicador.find_element(By.CSS_SELECTOR, '.fa-spinner.fa-spin').is_displayed())
                    self.assertFalse(boton.is_enabled())
                    self.assertTrue(iniciado.wait(timeout=10))
                    self.assertFalse(self.remote.conversiones)
                    self.assertEqual(self.cantidad_posts(), 1)
                finally:
                    liberar.set()
                self.assert_exito_chrome()
                self.assertEqual(self.cantidad_posts(), 0)
                self.assertEqual(len(self.remote.conversiones), 1)
                self.assertEqual(len(self.remote.patches), 1)
                print('Chrome', self.driver.capabilities['browserVersion'], '#40295: 1 POST, indicador visible, DocEntry 924072, 26.830 MT, CISTER18')

            def test_chrome_falta_vencimiento_intento_50(self):
                self.sembrar_intento_50()
                self.quitar_fecha_documental()
                self.abrir_chrome()
                selector = '.btn-autorizar-salida-terramar[data-sap-trasvasije="true"]'
                boton = self.wait.until(lambda d: d.find_element(By.CSS_SELECTOR, selector))
                self.assertFalse(boton.is_enabled())
                self.assertIn('Falta fecha de vencimiento válida', self.driver.find_element(By.TAG_NAME, 'body').text)
                fecha = self.driver.find_element(By.CSS_SELECTOR, '.fecha-vencimiento-trasvasije')
                self.driver.execute_script("arguments[0].value = '2027-05-15'", fecha)
                confirmar = self.driver.find_element(By.CSS_SELECTOR, '.btn-confirmar-vencimiento-trasvasije')
                self.driver.execute_script('arguments[0].scrollIntoView({block:"center"})', confirmar)
                confirmar.click()
                self.boton().click()
                self.assert_exito_chrome()
                self.assertEqual(self.estado().pk, 50)
                self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], 'LOTE-MP-980047-12-01-01')
                self.assertEqual(len(self.remote.patches), 1)
                self.assertEqual(len(self.remote.conversiones), 1)
                print('Chrome: fecha ausente bloqueada, confirmación documental y reintento del lote reservado #50')

            def test_chrome_destino_distinto_del_borrador(self):
                self.remote.draft['DocumentLines'][0]['WarehouseCode'] = 'CISTER19'
                self.abrir_chrome()
                self.boton().click()
                _, mensaje = self.alerta()
                for texto in ('Concilie', '3577', 'CISTER18', 'CISTER19'):
                    self.assertIn(texto, mensaje)
                self.assert_pendiente()
                self.assertFalse(self.remote.patches)
                self.assertFalse(self.remote.conversiones)
                self.cerrar_alerta()
                self.boton()
                print('Chrome: destino distinto, conciliación requerida y sin escrituras SAP')

            def test_chrome_rechazo_y_reintento(self):
                self.remote.rechazar_conversion = True
                self.abrir_chrome()
                self.boton().click()
                _, mensaje = self.alerta()
                self.assertIn('Saldo rechazado por SAP simulado', mensaje)
                self.assert_pendiente()
                self.assertEqual(self.estado().estado, 'ERROR')
                self.assertEqual(self.remote.draft['DocumentStatus'], 'bost_Open')
                self.cerrar_alerta()
                self.remote.rechazar_conversion = False
                self.boton().click()
                self.assert_exito_chrome()
                self.assertEqual(len(self.remote.patches), 1)
                self.assertEqual(len(self.remote.conversiones), 2)
                print('Chrome: rechazo real mostrado, botón rehabilitado y mismo borrador recuperado')

            def test_chrome_incierto_y_conciliacion(self):
                self.remote.perder_conversion = True
                self.abrir_chrome()
                self.boton().click()
                titulo, _ = self.alerta()
                self.assertEqual(titulo, 'Pendiente de conciliación')
                self.assert_pendiente()
                self.assertEqual(self.estado().estado, 'INCIERTO')
                self.cerrar_alerta()
                boton = self.boton()
                self.assertIn('Conciliar ingreso SAP', boton.text)
                boton.click()
                self.assertEqual(self.alerta()[0], 'Pendiente de conciliación')
                self.assertEqual(len(self.remote.conversiones), 1)
                self.cerrar_alerta()
                self.remote.visible = True
                self.boton().click()
                self.assert_exito_chrome()
                self.assertEqual(len(self.remote.conversiones), 1)
                self.assertEqual(len(self.remote.patches), 1)
                print('Chrome: resultado incierto y conciliación sin repetir conversión')

        setup_test_environment()
        try:
            resultado = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(Navegador(nombre) for nombre in (
                'test_chrome_40295_doble_clic_y_espera', 'test_chrome_falta_vencimiento_intento_50', 'test_chrome_destino_distinto_del_borrador',
                'test_chrome_rechazo_y_reintento', 'test_chrome_incierto_y_conciliacion')))
            return not resultado.wasSuccessful()
        finally:
            teardown_test_environment()
            connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
