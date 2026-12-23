"""Chrome local sobre el POST y la página reales. SAP simulado y SQLite temporal.

Ejecutar: python -m apps.home.tests.browser_trasvasije_autorizar_salida
Definir CHROMEDRIVER con el controlador Chrome local instalado.
"""
import os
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
            def test_chrome(self):
                options = webdriver.ChromeOptions()
                for arg in ('--headless=new', '--window-size=1600,1400', '--disable-gpu', '--no-sandbox',
                            '--disable-background-networking', '--no-first-run', '--disable-extensions',
                            '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=localhost;127.0.0.1'):
                    options.add_argument(arg)
                options.set_capability('goog:loggingPrefs', {'browser': 'ALL'})
                service = Service(os.environ['CHROMEDRIVER'], service_args=['--disable-build-check'])
                driver = webdriver.Chrome(service=service, options=options)
                self.addCleanup(driver.quit)
                wait = WebDriverWait(driver, 25)
                driver.get(self.live_server_url + '/static/assets/sweetalert2/dist/sweetalert2.min.css')
                driver.add_cookie({'name': settings.SESSION_COOKIE_NAME,
                                   'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'path': '/'})
                url = self.live_server_url + reverse('operacion_planta_citacion', args=[40295])
                driver.get(url)
                try:
                    button = wait.until(lambda d: next((btn for btn in d.find_elements(By.CSS_SELECTOR, '.btn-autorizar-salida-operacion, .btn-autorizar-salida-terramar') if btn.is_displayed() and btn.is_enabled()), None))
                    driver.execute_script('arguments[0].scrollIntoView({block:"center"})', button)
                    button.click()
                    wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '.swal2-confirm').is_displayed())
                    driver.find_element(By.CSS_SELECTOR, '.swal2-confirm').click()
                    wait.until(lambda d: 'CONFIRMAR SALIDA DE PLANTA' in d.find_element(By.TAG_NAME, 'body').text)
                    self.assert_confirmado(26.83, 'MT')
                    self.assertEqual(len(self.remote.conversiones), 1)
                    self.assertEqual(len(self.remote.patches), 1)
                    print('Chrome', driver.capabilities['browserVersion'], 'POST #40295: DocEntry 924072, 26.830 MT, CISTER18, 1 lote, 1 conversión')
                except Exception:
                    print('URL:', driver.current_url, 'TITULO:', driver.title)
                    print('CUERPO:', driver.find_element(By.TAG_NAME, 'body').text[-4000:])
                    print('CHROME:', driver.get_log('browser')[-10:])
                    raise

        setup_test_environment()
        try:
            resultado = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([Navegador('test_chrome')]))
            return not resultado.wasSuccessful()
        finally:
            teardown_test_environment()
            connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
