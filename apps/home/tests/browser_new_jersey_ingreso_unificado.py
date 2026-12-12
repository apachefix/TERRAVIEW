"""Chrome + vistas reales + SAP simulado. Solo SQLite desechable y red loopback.

La página de planificación usa su template real con un listado vacío de prueba;
los endpoints de revisión, asignación, apertura, preview e ingreso son reales.
"""
import json
import os
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
EVIDENCIA = Path(os.environ.get('TERRAVIEW_QA_EVIDENCIA', str(ROOT / 'reportes/new_jersey_ingreso_unificado_qa')))


def main():
    from apps.home.tests.entorno_sintetico import configurar
    configurar()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'core.settings_development'
    from django.conf import settings
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    settings.DATABASES['default']['ATOMIC_REQUESTS'] = True
    settings.MIGRATION_MODULES = {'home': None}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.ALLOWED_HOSTS = ['localhost', '127.0.0.1', 'testserver']
    settings.STATICFILES_DIRS = [str(ROOT / 'apps/static')]
    settings.SECURE_SSL_REDIRECT = settings.SESSION_COOKIE_SECURE = settings.CSRF_COOKIE_SECURE = False
    settings.BODEGA_VIRTUAL_NEW_JERSEY = 'EPSBH'
    with ExitStack() as stack:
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
        from django.core.management import call_command
        call_command('migrate', run_syncdb=True, skip_checks=True, verbosity=0)
        from django.contrib.staticfiles.testing import StaticLiveServerTestCase
        from django.test import Client
        from django.test.runner import DiscoverRunner
        from django.shortcuts import render
        from django.http import HttpResponse
        from django.urls import reverse
        from django.utils import timezone
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from unittest.mock import patch
        from apps.home import views, urls, sap_recepcion_new_jersey as sap
        from apps.home.models import CITACION, ETAPA_LOG
        from apps.home.services import apertura_lote_new_jersey as apertura
        from apps.home.tests import test_new_jersey_ingreso_unificado as fixture
        from apps.home.tests import test_new_jersey_revision_envio as revision_fixture

        class Navegador(StaticLiveServerTestCase):
            sap_get = fixture.IngresoUnificadoNewJerseyTests.sap_get
            sap_post = fixture.IngresoUnificadoNewJerseyTests.sap_post
            datos = fixture.IngresoUnificadoNewJerseyTests.datos
            etapa_cd = fixture.IngresoUnificadoNewJerseyTests.etapa_cd

            def crear_citacion(self):
                ci = fixture.IngresoUnificadoNewJerseyTests.crear_citacion(self)
                # Un identificador sintético distinto de #39815.
                self.assertNotEqual(ci.pk, 39815)
                return ci

            def setUp(self):
                from django.core.signals import got_request_exception
                import traceback
                def error_servidor(**kwargs):
                    print('EXCEPCION_HTTP', traceback.format_exc())
                got_request_exception.connect(error_servidor, weak=False)
                self.addCleanup(got_request_exception.disconnect, error_servidor)
                fixture.IngresoUnificadoNewJerseyTests.setUpTestData.__func__(type(self))
                fixture.IngresoUnificadoNewJerseyTests.setUp(self)
                detalle = self.citacion.detalle_operacional
                detalle.CDO_CDI = ''
                detalle.CDO_CTIPO_RECEPCION = 'IMPORTACION'
                detalle.save()
                self.camion.CPA_CDI = ''
                self.camion.save()
                self.secuencia.SE_CNOMBRE = 'Sector New Jersey - Contenedor a Piso con Calidad'
                self.secuencia.save(update_fields=['SE_CNOMBRE'])
                self.client = Client()
                patch.object(views, 'get_notificaciones', return_value=[]).start()
                patch.object(views, 'qa_feature_enabled', return_value=True).start()
                def pagina(request, pk):
                    self.assertEqual(pk, self.plan.pk)
                    return render(request, 'home/PLANIFICACION/pla_listone.html', {
                        'planificacion': self.plan, 'empresa_id': 2, 'empresa_activa_id': 2,
                        'local_qa_assets': True, 'object_list': [], 'flujo_etapa0': 'INGRESO_MERCADERIA',
                    })
                patron = next(p for p in urls.urlpatterns if p.name == 'pla_listone')
                original = patron.callback
                patron.callback = pagina
                self.addCleanup(setattr, patron, 'callback', original)
                options = webdriver.ChromeOptions()
                for arg in ('--headless=new', '--window-size=1600,1400', '--disable-gpu', '--no-sandbox',
                            '--disable-background-networking', '--no-first-run', '--disable-extensions',
                            '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=localhost;127.0.0.1'):
                    options.add_argument(arg)
                options.set_capability('goog:loggingPrefs', {'browser': 'ALL', 'performance': 'ALL'})
                driver_path = os.environ.get('CHROMEDRIVER')
                if not driver_path:
                    raise RuntimeError('Defina CHROMEDRIVER con un controlador instalado.')
                self.driver = webdriver.Chrome(service=Service(driver_path, service_args=['--disable-build-check']), options=options)
                self.addCleanup(self.driver.quit)
                self.wait = WebDriverWait(self.driver, 20)
                EVIDENCIA.mkdir(parents=True, exist_ok=True)

            def login(self, usuario):
                self.client.force_login(usuario)
                session = self.client.session
                session['empresa_id'] = 2
                session.save()
                self.driver.get(self.live_server_url + '/static/assets/js/apertura-lote.js')
                self.driver.add_cookie({'name': settings.SESSION_COOKIE_NAME,
                    'value': self.client.session.session_key, 'path': '/'})

            def abrir_asignacion(self):
                self.login(self.cd)
                url = views._url_notificacion_asistente_cd(self.citacion, incluir_evento=False)
                self.driver.get(self.live_server_url + url + '&abrir_ingreso=1&ingreso_seccion=lotes')
                try:
                    self.wait.until(lambda d: d.find_elements(By.ID, 'nj_p1_lotes'))
                    self.wait.until(lambda d: d.find_element(By.CSS_SELECTOR, 'label[for="recepcion_documentos_revisados"]').is_displayed())
                except Exception:
                    self.foto('error_cd_inicio.png')
                    (EVIDENCIA / 'error_cd_inicio.html').write_text(self.driver.page_source, encoding='utf-8')
                    print('ESTADO_CD', self.driver.execute_script("return {alert:$('#estanque_camion_alert').text(), form:$('#estanque_camion_form_section').attr('style'), modal:$('#ModalEstanqueCamion').attr('class'), errores:window.__errores};"))
                    print('CHROME', self.driver.get_log('browser')[-8:])
                    raise

            def foto(self, nombre):
                self.driver.save_screenshot(str(EVIDENCIA / nombre))

            def red_ingreso(self):
                eventos = []
                for registro in self.driver.get_log('performance'):
                    evento = json.loads(registro['message'])['message']
                    params = evento.get('params', {})
                    if evento['method'] == 'Network.requestWillBeSent':
                        dato = params.get('request', {})
                        if dato.get('method') != 'POST':
                            continue
                    elif evento['method'] == 'Network.responseReceived':
                        dato = params.get('response', {})
                    else:
                        continue
                    ruta = urlparse(dato.get('url', '')).path
                    if ruta.endswith('/new-jersey/ingreso-sap/') or (ruta.startswith('/pla-citacion-borrador-sap-peso-guia/') and ruta.endswith('/enviar/')):
                        eventos.append({'evento': evento['method'], 'ruta': ruta,
                                        'requestId': params['requestId'],
                                        'metodo': dato.get('method'), 'status': dato.get('status')})
                return eventos

            def test_retorno_cd_y_confirmacion_sin_generacion_manual(self):
                self.abrir_asignacion()
                d, wait = self.driver, self.wait
                self.red_ingreso()  # Vaciar eventos anteriores a la confirmación.
                self.assertFalse(d.find_elements(By.ID, 'btn_generar_lote_sap_new_jersey_p1'))
                self.assertFalse(d.find_elements(By.ID, 'lote_sap_new_jersey_p1'))
                d.find_element(By.LINK_TEXT, 'Ver apertura de lotes New Jersey').click()
                wait.until(lambda d: d.find_elements(By.ID, 'volver-apertura'))
                self.assertEqual(d.find_element(By.ID, 'volver-apertura').text, 'Volver al ingreso de camión')
                self.assertFalse(d.find_element(By.ID, 'guardar-apertura').is_enabled())
                self.foto('01_apertura_cd_solo_lectura.png')
                d.find_element(By.ID, 'volver-apertura').click()
                wait.until(lambda d: d.find_elements(By.ID, 'nj_p1_lotes'))
                self.assertTrue(d.find_element(By.ID, 'ModalEstanqueCamion').is_displayed())
                wait.until(lambda d: d.execute_script('return document.activeElement.id') == 'nj_p1_lotes')
                self.assertFalse(d.find_elements(By.CSS_SELECTOR, '#ModalRevisionAsistente.show'))
                self.assertIn(f'citacion={self.citacion.pk}', d.current_url)
                self.assertNotIn('revision_citacion', d.current_url)
                d.find_element(By.CSS_SELECTOR, 'label[for="recepcion_documentos_revisados"]').click()
                wait.until(lambda d: d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').is_enabled())
                # Guardar el mismo destino conserva MT y permite continuar.
                d.find_element(By.ID, 'btn_guardar_estanque').click()
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '.swal2-confirm'))
                d.find_element(By.CSS_SELECTOR, '.swal2-confirm').click()
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))
                self.assertEqual(d.find_element(By.ID, 'recepcion_peso_informado').get_attribute('value'), '20')
                wait.until(lambda d: d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').is_enabled())
                self.assertFalse(d.find_element(By.ID, 'btn_enviar_estanque').is_enabled())
                # La previsualización puede reservar candidatos, pero nunca contabiliza.
                d.find_element(By.ID, 'btn_preview_borrador_sap_recepcion').click()
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '.swal2-confirm'))
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                self.assertFalse(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])
                d.find_element(By.CSS_SELECTOR, '.swal2-confirm').click()
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))
                d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').click()
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '.swal2-cancel'))
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                self.foto('02_confirmacion_antes_del_post.png')
                d.find_element(By.CSS_SELECTOR, '.swal2-cancel').click()
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                self.assertEqual(self.red_ingreso(), [])
                # Dos invocaciones mientras la confirmación está abierta producen un solo envío.
                d.execute_script("""
                    window.__confirmaciones = [];
                    const original = Swal.fire.bind(Swal);
                    Swal.fire = (...args) => {
                        const promesa = original(...args);
                        promesa.then(r => window.__confirmaciones.push(r));
                        return promesa;
                    };
                """)
                d.execute_script('crearBorradorSapRecepcion(); crearBorradorSapRecepcion();')
                wait.until(lambda d: d.execute_script('return Swal.isVisible() && Swal.getConfirmButton() && !Swal.getConfirmButton().disabled'))
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                d.execute_script('Swal.clickConfirm()')
                try:
                    wait.until(lambda d: 'Ingreso SAP creado' in d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').text)
                except Exception:
                    self.foto('error_confirmacion.png')
                    print('ERROR_CONFIRMACION', d.execute_script("return {texto:document.body.innerText.slice(-2500), swal:document.querySelector('.swal2-html-container')?.textContent};"))
                    print('SAP_ESTADO', sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion))
                    print('SAP_POSTS', self.sap_client.post_purchase_delivery_note.call_count)
                    print('CONFIRMACIONES', d.execute_script('return window.__confirmaciones'))
                    print('ERRORES_CHROME', d.get_log('browser')[-8:])
                    raise
                self.sap_client.post_purchase_delivery_note.assert_called_once()
                linea = self.posted['DocumentLines'][0]
                self.assertEqual(linea['Quantity'], 20)
                self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10, 10])
                self.assertEqual(linea['WarehouseCode'], 'EPSBH')
                self.assertNotIn('U_DI', linea)
                red = self.red_ingreso()
                envios = [e for e in red if e['evento'] == 'Network.requestWillBeSent']
                respuestas = [e for e in red if e['evento'] == 'Network.responseReceived']
                exclusiva = reverse('pla_citacion_new_jersey_p1_ingreso_sap', args=[self.citacion.pk])
                self.assertEqual([e['ruta'] for e in envios], [exclusiva])
                self.assertEqual([e['status'] for e in respuestas], [200])
                (EVIDENCIA / 'network_ingreso_exclusivo.json').write_text(json.dumps({
                    'citacion_sintetica': self.citacion.pk, 'atomic_requests': True,
                    'cancelar_posts': 0, 'di_vacia_omitida': True,
                    'almacen_sap': linea['WarehouseCode'], 'eventos': red,
                }, indent=2), encoding='utf-8')
                self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])
                d.find_element(By.CSS_SELECTOR, '.swal2-confirm').click()
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))
                wait.until(lambda d: d.find_element(By.ID, 'btn_enviar_estanque').is_enabled())
                self.assertIn('DocEntry: 991', d.find_element(By.ID, 'nj_p1_ingreso_sap_estado').text)
                d.execute_script("document.getElementById('nj_p1_lotes').scrollIntoView({block:'center'})")
                self.foto('03_ingreso_confirmado_docentry.png')
                # Reabrir recupera la confirmación y bloquea un segundo ingreso.
                self.abrir_asignacion()
                self.assertFalse(d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').is_enabled())
                self.sap_client.post_purchase_delivery_note.assert_called_once()
                self.assertFalse(CITACION.objects.filter(pk=39815).exists())
                (EVIDENCIA / 'resultado_cd.json').write_text(json.dumps({
                    'citacion_sintetica': self.citacion.pk, 'retorno_cd': True, 'solo_lectura_cd': True,
                    'confirmacion_cancelada_sin_post': True, 'posts_sap_simulados': 1,
                    'cantidad_mt': linea['Quantity'], 'lotes_mt': [b['Quantity'] for b in linea['BatchNumbers']],
                    'docentry': sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['docentry'],
                }, indent=2), encoding='utf-8')

            def test_ruta_antigua_muestra_motivo_sin_post_sap(self):
                self.abrir_asignacion()
                d, wait = self.driver, self.wait
                d.find_element(By.CSS_SELECTOR, 'label[for="recepcion_documentos_revisados"]').click()
                wait.until(lambda d: d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').is_enabled())
                self.red_ingreso()
                # Simula una pestaña que aún conserva la URL anterior. Todo es sintético.
                antigua = reverse('pla_citacion_borrador_sap_peso_guia_enviar', args=[self.citacion.pk])
                d.execute_script('estanqueCamionIngresoNewJerseyUrl = arguments[0]; crearBorradorSapRecepcion();', antigua)
                wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '.swal2-cancel'))
                d.execute_script('Swal.clickConfirm()')
                wait.until(lambda d: d.execute_script("return document.querySelector('.swal2-html-container')?.textContent.includes('Recargue la planificación')"))
                texto = d.find_element(By.CSS_SELECTOR, '.swal2-html-container').text
                self.assertIn('No se envió esta solicitud a SAP', texto)
                self.assertNotIn('Traceback', texto)
                self.assertFalse(d.find_element(By.ID, 'btn_enviar_estanque').is_enabled())
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                red = self.red_ingreso()
                self.assertEqual([e['status'] for e in red if e['evento'] == 'Network.responseReceived'], [409])
                self.foto('05_ruta_antigua_mensaje.png')
                (EVIDENCIA / 'network_ruta_antigua.json').write_text(json.dumps(red, indent=2), encoding='utf-8')

            def test_error_no_json_no_expone_traceback(self):
                self.abrir_asignacion()
                d, wait = self.driver, self.wait
                d.find_element(By.CSS_SELECTOR, 'label[for="recepcion_documentos_revisados"]').click()
                wait.until(lambda d: d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').is_enabled())
                with patch.object(views, 'PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR',
                                  return_value=HttpResponse('<html>Traceback: detalle técnico privado</html>', status=500)):
                    d.find_element(By.ID, 'btn_crear_borrador_sap_recepcion').click()
                    wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '.swal2-cancel'))
                    d.execute_script('Swal.clickConfirm()')
                    wait.until(lambda d: d.execute_script("return document.querySelector('.swal2-html-container')?.textContent.includes('HTTP 500')"))
                texto = d.find_element(By.CSS_SELECTOR, '.swal2-html-container').text
                self.assertIn('Revise el estado del ingreso antes de reintentar', texto)
                self.assertNotIn('Traceback', texto)
                self.assertNotIn('privado', texto)
                self.assertFalse(d.find_element(By.ID, 'btn_enviar_estanque').is_enabled())
                self.sap_client.post_purchase_delivery_note.assert_not_called()

            def test_retorno_asistente_recepcion_conserva_revision(self):
                ETAPA_LOG.objects.filter(CI_NID=self.citacion, EL_FFECHAFIN=None).update(EL_FFECHAFIN=timezone.now())
                ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, SC_NID=self.secuencia,
                    ET_NID=self.etapas[1], US_INICIO_ID=self.actor, EL_FFECHAINICIO=timezone.now())
                self.login(self.actor)
                url = reverse('new_jersey_apertura_lote', args=[self.plan.pk, self.citacion.pk])
                self.driver.get(self.live_server_url + url + '?_empresa_id=2')
                self.wait.until(lambda d: d.find_elements(By.ID, 'terminar-volver'))
                self.assertEqual(self.driver.find_element(By.ID, 'terminar-volver').text, 'Volver a la recepción')
                self.driver.find_element(By.ID, 'terminar-volver').click()
                self.wait.until(lambda d: d.find_elements(By.ID, 'revision_validacion_seccion'))
                self.assertTrue(self.driver.find_element(By.ID, 'ModalRevisionAsistente').is_displayed())
                self.assertFalse(self.driver.find_elements(By.CSS_SELECTOR, '#ModalEstanqueCamion.show'))
                self.foto('04_retorno_revision_recepcion.png')
                self.sap_client.post_purchase_delivery_note.assert_not_called()

        class NavegadorRevision(Navegador):
            def setUp(self):
                super().setUp()
                revision_fixture.RevisionEnvioNewJerseyTests.etapa_cd(self)
                revision_fixture.RevisionEnvioNewJerseyTests.preparar_ruta(self)
                self.assertNotIn(self.citacion.pk, (39815, 39830))

            def abrir_revision(self):
                self.login(self.actor)
                self.driver.get(self.live_server_url + f'/pla_listone/{self.plan.pk}?revision_citacion={self.citacion.pk}&revision_seccion=validacion&_empresa_id=2')
                self.wait.until(lambda d: d.find_elements(By.ID, 'revision_lote_contenedor')
                                and d.find_element(By.ID, 'revision_lote_contenedor').is_displayed())

            def test_contenedor_precargado_retorno_y_envio_unico(self):
                self.comprobar_revision_y_envio('CONT-QA')

            def comprobar_revision_y_envio(self, contenedor_esperado, obligatorio=True):
                from apps.home.models import DATO_OPERACION, NOTIFICACION, OPERACION_PLANTA_LOG
                self.abrir_revision()
                d, wait = self.driver, self.wait
                campo = d.find_element(By.ID, 'revision_lote_contenedor')
                self.assertEqual(campo.get_attribute('value'), contenedor_esperado)
                self.assertEqual(campo.get_property('required'), obligatorio)
                self.assertEqual('*' in d.find_element(By.CSS_SELECTOR, 'label[for="revision_lote_contenedor"]').text, obligatorio)
                if obligatorio:
                    self.assertFalse(d.find_element(By.ID, 'revision_lote_contenedor_error').is_displayed())
                else:
                    self.assertFalse(d.find_elements(By.ID, 'revision_lote_contenedor_error'))
                self.assertEqual(d.find_element(By.ID, 'revision_peso_informado_guia').get_attribute('value'), '20')
                self.assertIn('20 MT', d.find_element(By.ID, 'revision_nj_total_mt').text)
                d.find_element(By.LINK_TEXT, 'Apertura de lote').click()
                wait.until(lambda d: d.find_elements(By.ID, 'terminar-volver'))
                self.assertEqual(d.find_element(By.ID, 'total-general').text, '20')
                d.find_element(By.ID, 'terminar-volver').click()
                wait.until(lambda d: d.find_elements(By.ID, 'revision_nj_total_mt'))
                wait.until(lambda d: d.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                d.execute_script("$('#revision_peso_informado_guia').val('19').trigger('input')")
                self.assertFalse(d.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                self.assertIn('20 MT', d.find_element(By.ID, 'revision_nj_bloqueos').text)
                self.assertIn('19 MT', d.find_element(By.ID, 'revision_nj_bloqueos').text)
                d.execute_script("$('#revision_peso_informado_guia').val('20').trigger('input')")
                self.assertTrue(d.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                d.execute_script("document.getElementById('revision_validacion_seccion').scrollIntoView({block:'start'})")
                sufijo = 'registrado' if contenedor_esperado else 'vacio'
                self.foto('01_revision_lista_20_mt_' + sufijo + '.png')
                self.enviar_revision_y_verificar(contenedor_esperado, obligatorio, sufijo)

            def enviar_revision_y_verificar(self, contenedor_esperado, obligatorio, sufijo):
                from apps.home.models import DATO_OPERACION, NOTIFICACION, OPERACION_PLANTA_LOG
                d, wait = self.driver, self.wait
                d.get_log('performance')
                d.execute_script('aprobarRevisionAsistente(); aprobarRevisionAsistente();')
                wait.until(lambda d: d.execute_script("return Swal.getTitle()?.textContent === 'Aprobado'"))
                solicitudes = []
                for registro in d.get_log('performance'):
                    evento = json.loads(registro['message'])['message']
                    if evento['method'] == 'Network.requestWillBeSent':
                        req = evento['params']['request']
                        if req.get('method') == 'POST':
                            solicitudes.append(urlparse(req['url']).path)
                self.assertEqual(solicitudes, [reverse('pla_citacion_aprobar_asistente', args=[self.citacion.pk])])
                self.citacion.refresh_from_db()
                self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])
                self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
                avisos = NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd,
                    NOT_CURL__contains=f'citacion={self.citacion.pk}')
                self.assertEqual(avisos.count(), 1)
                self.sap_client.post_purchase_delivery_note.assert_not_called()
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
                self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=apertura.CAMPO_ASIGNACIONES).exists())
                if obligatorio:
                    self.assertEqual(views._lote_contenedor_revision_new_jersey_p1(self.citacion), contenedor_esperado)
                    self.assertEqual(self.citacion.detalle_operacional.CDO_CBL_CONTENEDOR, contenedor_esperado)
                else:
                    # Sin Calidad conserva su guardado histórico de BL en el detalle.
                    # El campo opcional enviado permanece vacío en la validación AR.
                    self.assertEqual(DATO_OPERACION.objects.get(CI_NID=self.citacion,
                        CAMP_NID__CA_CCODIGO='AR_LOTE_CONTENEDOR').DO_CVALOR, '')
                (EVIDENCIA / ('network_revision_envio_' + sufijo + '.json')).write_text(json.dumps({
                    'citacion_sintetica': self.citacion.pk, 'posts': solicitudes,
                    'notificaciones_cd': avisos.count(), 'posts_sap': 0,
                    'peso_mt': 20, 'lotes_mt': [10, 10], 'almacen_peso_kg': '20000',
                    'lote_contenedor': contenedor_esperado, 'contenedor_obligatorio': obligatorio,
                    'etapa_siguiente': self.citacion.ETAPA_ACTUAL.pk,
                }, indent=2), encoding='utf-8')
                self.abrir_asignacion()
                self.assertTrue(d.find_element(By.ID, 'ModalEstanqueCamion').is_displayed())
                d.execute_script("document.getElementById('nj_p1_lotes').scrollIntoView({block:'center'})")
                self.foto('02_pendiente_asistente_cd_' + sufijo + '.png')

            def test_con_calidad_bloquea_vacio_y_envia_con_contenedor_ingresado(self):
                detalle = self.citacion.detalle_operacional
                detalle.CDO_CBL_CONTENEDOR = ''
                detalle.save()
                self.camion.CPA_CLOTE_CONTENEDOR = ''
                self.camion.save()
                self.abrir_revision()
                d, wait = self.driver, self.wait
                campo = d.find_element(By.ID, 'revision_lote_contenedor')
                self.assertEqual(campo.get_attribute('value'), '')
                self.assertTrue(campo.get_property('required'))
                self.assertIn('*', d.find_element(By.CSS_SELECTOR, 'label[for="revision_lote_contenedor"]').text)
                self.assertEqual(d.find_element(By.ID, 'revision_lote_contenedor_error').text,
                    'Ingresa el lote o contenedor para enviar a Asistente_C_D')
                self.assertFalse(d.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                d.execute_script("document.getElementById('revision_validacion_seccion').scrollIntoView({block:'start'})")
                self.foto('03_contenedor_obligatorio_faltante.png')
                d.get_log('performance')
                d.execute_script('aprobarRevisionAsistente()')
                wait.until(lambda d: d.execute_script("return Swal.getTitle()?.textContent === 'Datos pendientes'"))
                posts = [json.loads(r['message'])['message'] for r in d.get_log('performance')]
                self.assertFalse(any(e['method'] == 'Network.requestWillBeSent'
                    and e['params']['request'].get('method') == 'POST' for e in posts))
                d.execute_script('Swal.clickConfirm()')
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, '.swal2-container'))
                d.execute_script("$('#revision_lote_contenedor').val('CONT-INGRESADO').trigger('input')")
                wait.until(lambda d: d.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                self.assertFalse(d.find_element(By.ID, 'revision_lote_contenedor_error').is_displayed())
                self.enviar_revision_y_verificar('CONT-INGRESADO', True, 'ingresado')

            def test_sin_calidad_conserva_contenedor_opcional(self):
                self.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD'
                self.secuencia.SE_CNOMBRE = 'Sector New Jersey - Contenedor a Piso sin Calidad'
                self.secuencia.save()
                detalle = self.citacion.detalle_operacional
                detalle.CDO_CBL_CONTENEDOR = ''
                detalle.save()
                self.camion.CPA_CLOTE_CONTENEDOR = ''
                self.camion.save()
                self.comprobar_revision_y_envio('', obligatorio=False)

            def test_ruta_pendiente_muestra_otro_requisito(self):
                self.citacion.TAR_NID = None
                self.citacion.RUT_NID = None
                self.citacion.save()
                self.abrir_revision()
                self.assertIn('Guarda la ruta del transportista', self.driver.find_element(By.ID, 'revision_nj_bloqueos').text)
                self.assertFalse(self.driver.find_element(By.ID, 'btn_revision_aprobar').is_enabled())
                self.sap_client.post_purchase_delivery_note.assert_not_called()

        import unittest
        class VisualRunner(DiscoverRunner):
            def build_suite(self, *args, **kwargs):
                if os.environ.get('TERRAVIEW_QA_REVISION_NJ') == '1':
                    nombres = (
                        'test_contenedor_precargado_retorno_y_envio_unico',
                        'test_con_calidad_bloquea_vacio_y_envia_con_contenedor_ingresado',
                        'test_sin_calidad_conserva_contenedor_opcional',
                        'test_ruta_pendiente_muestra_otro_requisito')
                    filtro = os.environ.get('TERRAVIEW_QA_REVISION_CASO')
                    return unittest.TestSuite(NavegadorRevision(nombre) for nombre in nombres if not filtro or nombre == filtro)
                return unittest.defaultTestLoader.loadTestsFromTestCase(Navegador)
        return bool(VisualRunner(verbosity=1, interactive=False).run_tests([]))


if __name__ == '__main__':
    raise SystemExit(main())
