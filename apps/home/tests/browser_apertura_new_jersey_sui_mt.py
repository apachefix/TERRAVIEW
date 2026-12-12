"""Navegador real contra Django/SQLite desechable. Solo se permite red loopback.

venv/Scripts/python.exe -m apps.home.tests.browser_apertura_new_jersey_sui_mt
La citación 39815 de este ejecutor es SINTÉTICA, no el registro operacional.
"""
import base64
import json
import os
import re
import shutil
import sys
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[3]
EVIDENCIA = Path(os.environ.get('TERRAVIEW_QA_EVIDENCIA', str(ROOT / 'reportes' / 'new_jersey_sui_mt_qa')))


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.MIGRATION_MODULES = {'home': None}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.ALLOWED_HOSTS = ['localhost', '127.0.0.1', 'testserver']
    settings.STATICFILES_DIRS = [str(ROOT / 'apps' / 'static')]
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    settings.BODEGA_VIRTUAL_NEW_JERSEY = 'B_NJ_QA'

    with ExitStack() as stack:
        def blocked(*args, **kwargs):
            raise AssertionError('SAP o red externa prohibidos en validación visual')
        from requests.sessions import Session
        original_request, original_send = Session.request, Session.send
        def only_local(original):
            def checked(self, request_or_method, *args, **kwargs):
                url = (getattr(request_or_method, 'url', None) or kwargs.get('url')
                       or (args[0] if args else ''))
                if urlparse(url).hostname not in {'localhost', '127.0.0.1', '::1'}:
                    return blocked()
                return original(self, request_or_method, *args, **kwargs)
            return checked
        for obj, name, replacement in (
            (Session, 'request', only_local(original_request)),
            (Session, 'send', only_local(original_send)),
            (import_module('hdbcli.dbapi'), 'connect', blocked),
            (import_module('win32com.client.dynamic'), 'Dispatch', blocked),
        ):
            original = getattr(obj, name)
            setattr(obj, name, replacement)
            stack.callback(setattr, obj, name, original)
        import django
        django.setup()
        from django.core.management import call_command
        call_command('migrate', run_syncdb=True, skip_checks=True, verbosity=0)
        from django.test.runner import DiscoverRunner
        from django.contrib.staticfiles.testing import StaticLiveServerTestCase
        from django.test import Client
        from django.urls import reverse
        from django.template import Context, Template
        from django.utils import timezone
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from apps.home.models import CITACION, CITACION_DETALLE_OPERACIONAL, DATO_OPERACION
        from apps.home.services import apertura_lote as estanque
        from apps.home.services import apertura_lote_new_jersey as apertura
        from apps.home.tests import test_apertura_new_jersey as fixture
        from apps.home import views
        from unittest.mock import patch

        class FlujoVisual(StaticLiveServerTestCase):
            sap_get = fixture.AperturaNewJerseyTests.sap_get
            sap_post = fixture.AperturaNewJerseyTests.sap_post

            def crear_citacion(self):
                ci = CITACION.objects.create(pk=39815, US_NID=self.actor, EP_NID_id=2,
                    PL_NID=self.plan, SC_NID=self.secuencia, CI_FFECHACITACION=timezone.now(),
                    CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='Insumo Programado',
                    CI_CNUMERODOCUMENTO='QA-39815')
                CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=ci, EP_NID_id=2,
                    CDO_CORIGEN='planificacion', CDO_CALMACEN_DESTINO='SBH',
                    CDO_CESTANQUE_DESTINO='TK18', CDO_CINSUMO='Producto QA')
                return ci

            def setUp(self):
                fixture.AperturaNewJerseyTests.setUpTestData.__func__(type(self))
                fixture.AperturaNewJerseyTests.setUp(self)
                # La cabecera global consulta SQL PostgreSQL ajeno a la apertura.
                patch.object(views, 'get_notificaciones', return_value=[]).start()
                self.sap_client = self.client
                self.client = Client()
                DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=estanque.CAMPO_SUI_CONFIRMADO).delete()
                self.camion.CPA_CSUI = 'REPORTE-DESDE-INGRESO'
                self.camion.save(update_fields=['CPA_CSUI'])

            def test_confirmar_guardar_reabrir_en_pantalla(self):
                EVIDENCIA.mkdir(parents=True, exist_ok=True)
                options = webdriver.ChromeOptions()
                chrome = os.environ.get('CHROME_BINARY')
                if chrome:
                    options.binary_location = chrome
                for arg in ('--headless=new', '--window-size=1600,1400', '--disable-gpu',
                            '--no-sandbox', '--disable-dev-shm-usage', '--disable-extensions',
                            '--disable-background-networking', '--no-first-run',
                            '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=localhost;127.0.0.1'):
                    options.add_argument(arg)
                options.set_capability('goog:loggingPrefs', {'browser': 'ALL', 'performance': 'ALL'})
                driver_path = os.environ.get('CHROMEDRIVER') or shutil.which('chromedriver')
                if not driver_path:
                    raise RuntimeError('Defina CHROMEDRIVER con la ruta del controlador instalado y compatible con Chrome.')
                driver = webdriver.Chrome(service=Service(driver_path, service_args=['--disable-build-check']), options=options)
                self.addCleanup(driver.quit)
                source = (ROOT / 'apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8')
                funciones = '\n'.join(re.search(r'    function ' + nombre + r'\([^\n]*\) \{.*?\n    \}', source, re.S).group()
                                      for nombre in ('pesoTicketParaPantalla', 'unidadTicketParaPantalla'))
                for nj, esperados in ((True, ['20', '20,123456', '0,000001', 'MT']),
                                      (False, ['20000', '20123.456', '0.001', 'kg'])):
                    javascript = Template(funciones).render(Context({'es_new_jersey_p1': nj}))
                    valores = driver.execute_script(javascript + "return ['20000','20123.456','0.001'].map(pesoTicketParaPantalla).concat(unidadTicketParaPantalla());")
                    self.assertEqual(valores, esperados)
                wait = WebDriverWait(driver, 20)
                self.client.force_login(self.actor)
                driver.get(self.live_server_url + '/static/assets/js/apertura-lote.js')
                driver.add_cookie({'name': settings.SESSION_COOKIE_NAME,
                                   'value': self.client.session.session_key, 'path': '/'})
                url = self.live_server_url + reverse('new_jersey_apertura_lote',
                    args=[self.plan.pk, self.citacion.pk]) + '?_empresa_id=2'
                driver.get(url)
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '[data-fila]'))

                def foto(nombre):
                    driver.execute_script("""
                        let aviso = document.getElementById('evidencia-qa-local');
                        if (!aviso) {
                            aviso = document.createElement('p'); aviso.id = 'evidencia-qa-local';
                            aviso.textContent = 'QA LOCAL · Caso equivalente #39815 · Datos sintéticos · Sin SAP real';
                            aviso.style.cssText = 'background:#e5f2ff;color:#113755;padding:12px;font-weight:600';
                            document.querySelector('main header').prepend(aviso);
                        }
                    """)
                    driver.execute_script('window.scrollTo(0, 0)')
                    size = driver.execute_cdp_cmd('Page.getLayoutMetrics', {})['cssContentSize']
                    capture = driver.execute_cdp_cmd('Page.captureScreenshot',
                        {'format': 'png', 'captureBeyondViewport': True, 'fromSurface': True,
                         'clip': {'x': 0, 'y': 0, 'width': size['width'], 'height': size['height'], 'scale': 1}})
                    (EVIDENCIA / nombre).write_bytes(base64.b64decode(capture['data']))

                self.assertFalse(driver.find_elements(By.ID, 'unidad-captura'))
                self.assertIn('Sin información', driver.find_element(By.ID, 'unidad').text)
                self.assertIn('cantidad por lote (mt)', driver.find_element(By.ID, 'grupos-lote').text.casefold())
                self.assertEqual(driver.find_element(By.CSS_SELECTOR, '.unidad-cantidad').text, 'MT')
                entrada = driver.find_element(By.ID, 'sui-comun')
                self.assertEqual(entrada.get_attribute('value'), 'REPORTE-DESDE-INGRESO')
                self.assertFalse(entrada.get_property('readOnly'))
                foto('01_ingreso_mt_sui_pendiente.png')

                entrada.clear()
                entrada.send_keys('X' * 31)
                driver.find_element(By.ID, 'confirmar-sui').click()
                wait.until(lambda d: 'No se guardó ni se truncó' in d.find_element(By.ID, 'sui-estado').text)
                self.assertFalse(apertura.estado_sui(self.citacion)['sui_confirmado'])
                foto('02_sui_invalida.png')

                entrada.clear()
                entrada.send_keys('REPORTE-QA-39815')
                driver.find_element(By.ID, 'confirmar-sui').click()
                wait.until(lambda d: d.find_element(By.ID, 'sui-estado').text == 'SUI confirmado')
                self.assertTrue(apertura.estado_sui(self.citacion)['sui_confirmado'])
                self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
                driver.refresh()
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '[data-fila]'))
                self.assertTrue(driver.find_element(By.ID, 'sui-comun').get_property('readOnly'))
                self.assertFalse(driver.find_element(By.ID, 'confirmar-sui').is_enabled())
                self.assertEqual(driver.find_element(By.ID, 'sui-comun').get_attribute('value'), 'REPORTE-QA-39815')
                foto('03_sui_confirmada_tras_recargar.png')

                driver.find_element(By.ID, 'agregar-lote').click()
                filas = driver.find_elements(By.CSS_SELECTOR, '[data-fila]')
                DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA).update(DO_CVALOR='20000')
                for fila, cantidad, codigo, fecha in zip(filas, ('10', '10'), ('44852', '44799'), ('01', '02')):
                    for campo, valor in {'cantidad': cantidad, 'sernapesca': codigo,
                                         'elaboracion': '2026-11-' + fecha,
                                         'vencimiento': '2027-11-' + fecha}.items():
                        driver.execute_script("arguments[0].value=arguments[1]; arguments[0].dispatchEvent(new Event('input',{bubbles:true}));",
                            fila.find_element(By.CSS_SELECTOR, '[data-campo="' + campo + '"]'), valor)
                self.assertEqual(driver.find_element(By.ID, 'total-general').text, '20')
                from apps.home import sap_di_api
                def guardar_error(texto):
                    driver.find_element(By.ID, 'guardar-apertura').click()
                    wait.until(lambda d: texto in d.find_element(By.ID, 'estado-guardado').text)
                    wait.until(lambda d: d.find_element(By.ID, 'guardar-apertura').is_enabled())
                    self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
                    self.assertEqual([e.get_attribute('value') for e in driver.find_elements(By.CSS_SELECTOR, '[data-campo="cantidad"]')], ['10', '10'])
                    self.assertEqual([e.get_attribute('value') for e in driver.find_elements(By.CSS_SELECTOR, '[data-campo="sernapesca"]')], ['44852', '44799'])
                with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[
                        {'Code': '44852', 'Name': 'Producto válido A', 'Canceled': 'N'}]):
                    guardar_error('Lote B, fila 1:')
                self.assertEqual(len(driver.find_elements(By.CSS_SELECTOR, 'tr.table-danger')), 1)
                self.assertIn('44799', driver.find_element(By.CSS_SELECTOR, '.is-invalid + small').text)
                foto('04_error_lote_b_sin_guardado_parcial.png')
                with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[]):
                    guardar_error('Lote A, fila 1:')
                self.assertEqual(len(driver.find_elements(By.CSS_SELECTOR, 'tr.table-danger')), 2)
                self.assertIn('Lote B, fila 1:', driver.find_element(By.ID, 'estado-guardado').text)
                foto('05_errores_en_ambos_lotes.png')
                driver.execute_script("""
                    const original = window.fetch;
                    window.fetch = (...args) => {
                        window.fetch = original;
                        return Promise.resolve(new Response('<html>Falla interna</html>',
                            {status:502, headers:{'Content-Type':'text/html'}}));
                    };
                """)
                guardar_error('El servidor no pudo completar la solicitud')
                self.assertNotIn('JSON.parse', driver.find_element(By.ID, 'estado-guardado').text)
                self.assertFalse(driver.find_elements(By.CSS_SELECTOR, '.is-invalid'))
                foto('06_respuesta_no_json_conserva_captura.png')
                with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', side_effect=sap_di_api.SapDiApiError('Falla técnica simulada')):
                    guardar_error('No se pudo validar el catálogo')
                self.assertFalse(driver.find_elements(By.CSS_SELECTOR, '.is-invalid'))
                foto('07_catalogo_no_disponible.png')
                driver.find_element(By.ID, 'guardar-apertura').click()
                wait.until(lambda d: 'guardados en TerraView' in d.find_element(By.ID, 'estado-guardado').text)
                driver.refresh()
                wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '[data-fila]')) == 2)
                self.assertEqual(driver.find_element(By.ID, 'total-general').text, '20')
                self.assertEqual([e.get_attribute('value') for e in driver.find_elements(By.CSS_SELECTOR, '[data-campo="cantidad"]')], ['10', '10'])
                self.assertEqual(driver.find_element(By.ID, 'sui-estado').text, 'SUI confirmado')
                self.assertFalse(driver.find_elements(By.ID, 'unidad-captura'))
                foto('08_20_mt_guardadas_reabiertas.png')

                guardado = apertura.cargar(self.citacion)
                self.assertEqual(guardado['unidad'], 'MT')
                self.assertEqual(guardado['sui_comun'], 'REPORTE-QA-39815')
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                self.sap_client.post_stock_transfer.assert_not_called()
                self.sap_client.post_draft.assert_not_called()
                posts = []
                for entry in driver.get_log('performance'):
                    event = json.loads(entry['message'])['message']
                    if event['method'] == 'Network.requestWillBeSent':
                        request = event['params']['request']
                        if request['method'] == 'POST':
                            posts.append({'url': request['url'], 'datos': json.loads(request.get('postData') or '{}')})
                self.assertEqual([p['datos'].get('accion') for p in posts], ['confirmar_sui'] + ['guardar'] * 4)
                resultado = {'caso': 'Equivalente local sintético #39815; no se leyó ni alteró la citación operacional',
                    'base': 'SQLite desechable', 'sap_real': False, 'selector_unidad': False,
                    'unidad_captura': guardado['unidad'], 'unidad_pedido_sap': 'Sin información',
                    'sui': apertura.estado_sui(self.citacion), 'total_mt': '20', 'lotes_mt': ['10', '10'],
                    'errores_probados': ['B inválido, A válido', 'A y B inválidos', 'HTML 502', 'catálogo no disponible'],
                    'posts_apertura': posts, 'posts_contabilizacion': 0,
                    'capturas': sorted(p.name for p in EVIDENCIA.glob('*.png'))}
                (EVIDENCIA / 'resultado.json').write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding='utf-8')

        import unittest
        class VisualRunner(DiscoverRunner):
            def build_suite(self, *args, **kwargs):
                return unittest.defaultTestLoader.loadTestsFromTestCase(FlujoVisual)
        return bool(VisualRunner(verbosity=1).run_tests([]))


if __name__ == '__main__':
    raise SystemExit(main())
