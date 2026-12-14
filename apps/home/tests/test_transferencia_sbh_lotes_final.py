"""Traslado parcial con documento base y lotes: solo SQLite/PDF/SAP sintéticos."""
import base64
import copy
import json
import os
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from requests import HTTPError, Response

from apps.home import sap_transferencia_sbh as sap, transferencia_sbh as flujo
from apps.home import transferencia_sbh_views as http, views
from apps.home.models import OPERACION_PLANTA_LOG
from apps.home.tests import test_transferencia_sbh_pesos_qa as fixture


MENSAJE_LOTES = 'Cannot add row without complete selection of batch/serial numbers'


@override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True, SAP_RECEPCION_PREVIEW_ENABLED=True,
                   BODEGA_VIRTUAL_PROSESA='Z_DESCAR')
class LotesFinalTransferenciaTests(TestCase):
    setUpTestData = classmethod(fixture.PesosQaTransferenciaTests.setUpTestData.__func__)
    ticket = fixture.PesosQaTransferenciaTests.ticket
    huella_tickets = fixture.PesosQaTransferenciaTests.huella_tickets
    guardar = fixture.PesosQaTransferenciaTests.guardar
    panel = fixture.PesosQaTransferenciaTests.panel
    log = fixture.PesosQaTransferenciaTests.log

    def setUp(self):
        fixture.PesosQaTransferenciaTests.setUp(self)
        self.snapshot['lines'][0].update(item_code='950050',
            batches=[{'batch_number': 'LOTE-PT-950050-1-01', 'quantity': '25'}])
        self.citacion.detalles_transferencia.update(CTD_CCODIGO_SAP='950050')
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, self.snapshot)
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).delete()
        solicitud = sap.build_documento(self.citacion, 'solicitud')
        self.assertTrue(solicitud['ready_for_post'], solicitud)
        self.log('solicitud', payload=solicitud['payload'], docentry=469, docnum=17)
        self.saldo = {'stock': Decimal(25), 'committed': Decimal(0), 'available': Decimal(25)}
        self.stock = self.enterContext(patch.object(sap, 'consultar_stock_lote_transferencia',
                                                   side_effect=lambda *args: self.saldo))
        self.assertEqual(self.guardar(salida='19,39').status_code, 200)

    def enviar(self):
        with patch.object(sap, '_transaccion_abierta', return_value=False):
            return sap.enviar_documento(self.citacion, self.ar, 'final')

    def rechazo(self):
        response = Response()
        response.status_code = 400
        # Código simulado; no se atribuye al intento real 8092.
        response._content = json.dumps({'error': {'code': -10,
            'message': {'lang': 'en-us', 'value': MENSAJE_LOTES}}}).encode()
        self.client_sap.post_stock_transfer.side_effect = HTTPError('SAP HTTP 400', response=response)
        request = RequestFactory().post('/', {'_empresa_id': '2'})
        request.user = self.ar
        with patch.object(sap, '_transaccion_abierta', return_value=False):
            return http.documento(request, self.citacion.pk, 'final', 'crear')

    def test_parcial_1939_envia_lote_y_base_sin_alterar_ticket_ni_solicitud(self):
        preview = sap.build_documento(self.citacion, 'final')
        self.assertTrue(preview['ready_for_post'], preview)
        payload = preview['payload']
        self.assertEqual(payload['FromWarehouse'], 'Z_DESCAR')
        self.assertEqual(payload['ToWarehouse'], 'TK11')
        self.assertEqual(payload['StockTransferLines'], [{
            'ItemCode': '950050', 'Quantity': 19.39,
            'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK11',
            'BaseType': 'InventoryTransferRequest', 'BaseEntry': 469, 'BaseLine': 0,
            'BatchNumbers': [{'BatchNumber': 'LOTE-PT-950050-1-01', 'Quantity': 19.39}],
        }])
        self.stock.assert_called_with('TEST', '950050', 'Z_DESCAR', 'LOTE-PT-950050-1-01')
        self.client_sap.post_stock_transfer.return_value = {'status_code': 201,
            'data': {'DocEntry': 8001, 'DocNum': 801}}
        enviado = self.enviar()
        self.assertTrue(enviado['success'], enviado)
        self.assertTrue(self.enviar()['reused'])
        self.client_sap.post_stock_transfer.assert_called_once_with(payload)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['payload']['StockTransferLines'][0]['Quantity'], 25)
        self.assertEqual(self.huella_tickets(), self.originales)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Autorizar Salida').exists())
        fuente = sap.estado(self.citacion, 'final')['source']
        self.assertEqual(fuente['peso_utilizado_sap_kg'], '19390.00')
        self.assertEqual(fuente['stock_lotes'][0]['cantidad_mt'], '19.39')

    def test_saldo_insuficiente_no_reserva_intento_ni_envia(self):
        self.saldo.update(stock=Decimal(25), committed=Decimal('5.62'), available=Decimal('19.38'))
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        for texto in ('LOTE-PT-950050-1-01', 'Z_DESCAR', '19.38', '19.39'):
            self.assertIn(texto, resultado['message'])
        self.client_sap.post_stock_transfer.assert_not_called()
        self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'NO_CREADO')

    def test_lote_ausente_o_no_verificable_no_envia(self):
        for mensaje in ('El lote no existe en Z_DESCAR.', 'No fue posible verificar el lote en SAP.'):
            with self.subTest(mensaje=mensaje):
                self.stock.side_effect = ValueError(mensaje)
                resultado = self.enviar()
                self.assertFalse(resultado['success'])
                self.assertEqual(resultado['message'], mensaje)
        self.client_sap.post_stock_transfer.assert_not_called()

    def test_guia_sin_lotes_o_con_suma_distinta_no_inventa(self):
        for lotes in ([], [{'batch_number': 'LOTE-PT-950050-1-01', 'quantity': '24'}]):
            with self.subTest(lotes=lotes):
                self.snapshot['lines'][0]['batches'] = lotes
                flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, self.snapshot)
                resultado = self.enviar()
                self.assertFalse(resultado['success'])
                self.assertIn('lotes', resultado['message'])
        self.client_sap.post_stock_transfer.assert_not_called()

    def test_no_cambia_reparto_si_el_primer_lote_no_tiene_stock(self):
        self.snapshot['lines'][0]['batches'] = [
            {'batch_number': 'LOTE-A', 'quantity': '10'}, {'batch_number': 'LOTE-B', 'quantity': '15'}]
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, self.snapshot)
        self.saldo.update(stock=Decimal(0), available=Decimal(0))
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertIn('LOTE-A', resultado['message'])
        self.stock.assert_called_once_with('TEST', '950050', 'Z_DESCAR', 'LOTE-A')
        self.client_sap.post_stock_transfer.assert_not_called()

    def test_lote_repetido_en_varias_lineas_valida_consumo_acumulado(self):
        primera = self.snapshot['lines'][0]
        primera.update(quantity='12.5', batches=[{'batch_number': 'LOTE-COMUN', 'quantity': '12.5'}])
        segunda = copy.deepcopy(primera)
        segunda['line_num'] = 1
        self.snapshot['lines'] = [primera, segunda]
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, self.snapshot)
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).delete()
        self.log('solicitud', payload=sap.build_documento(self.citacion, 'solicitud')['payload'], docentry=469)
        self.assertEqual(self.guardar(salida='25').status_code, 200)
        self.saldo.update(stock=Decimal(20), available=Decimal(20))
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertIn('requerido acumulado: 25.0 MT', resultado['message'])
        self.client_sap.post_stock_transfer.assert_not_called()

    def test_rechazo_http400_conserva_mensaje_y_estado_sin_incertidumbre(self):
        response = self.rechazo()
        self.assertEqual(response.status_code, 409)
        result = json.loads(response.content)
        self.assertEqual(result['status']['estado'], 'RECHAZADO')
        self.assertEqual(result['status']['status_code'], 400)
        self.assertEqual(result['status']['sap_error_code'], '-10')
        self.assertIn(MENSAJE_LOTES, result['message'])
        self.assertNotIn('incierto', result['message'].lower())
        self.assertIsNone(result['status']['docentry'])
        self.assertIn('>RECHAZADO</span>', self.panel())
        self.assertIn(MENSAJE_LOTES, self.panel())
        self.assertEqual(self.huella_tickets(), self.originales)

    def test_sin_docentry_o_timeout_no_habilita_confirmacion_ni_segundo_post(self):
        self.client_sap.post_stock_transfer.return_value = {'status_code': 201, 'data': {}}
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['status']['estado'], 'INCIERTO')
        self.assertTrue(resultado['status']['blocked'])
        self.assertFalse(self.enviar()['success'])
        self.client_sap.post_stock_transfer.assert_called_once()

    @skipUnless(os.environ.get('TV_TRANSFERENCIA_PESOS_BROWSER') == '1' and os.environ.get('CHROMEDRIVER'),
                'Recorrido Chrome separado con red solo loopback')
    def test_chrome_rechazo_actualiza_estado_y_muestra_mensaje_real(self):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        # Capturar el HTML previo al POST: el estado visible comienza NO_CREADO.
        html = render_to_string('home/CITACION/_transferencia_sbh_sap.html', {
            'citacion': self.citacion, 'transferencia_sbh_v2': True,
            'transferencia_sbh_solicitud': sap.estado(self.citacion, 'solicitud'),
        }) + self.panel()
        respuesta = json.loads(self.rechazo().content)
        stub = '<script>window.confirm=()=>true;window.fetch=async()=>({ok:false,json:async()=>('
        stub += json.dumps(respuesta) + ')});</script>'
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', '--window-size=1300,1000', '--disable-gpu', '--no-sandbox',
                    '--disable-background-networking', '--no-first-run', '--proxy-server=http://127.0.0.1:9'):
            options.add_argument(arg)
        service = Service(os.environ['CHROMEDRIVER'], service_args=['--disable-build-check'])
        self.addCleanup(service.stop)
        driver = webdriver.Chrome(service=service, options=options)
        self.addCleanup(driver.quit)
        driver.get('data:text/html;base64,' + base64.b64encode(('<meta charset="utf-8">' + stub + html).encode()).decode())
        selector = '#transferencia-sbh-final [data-transferencia-sbh-estado]'
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, selector).text, 'NO_CREADO')
        driver.find_element(By.CSS_SELECTOR, '#transferencia-sbh-final [data-enviar]').click()
        WebDriverWait(driver, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, selector).text == 'RECHAZADO')
        self.assertIn(MENSAJE_LOTES, driver.find_element(By.CSS_SELECTOR,
            '#transferencia-sbh-final .transferencia-sbh-mensaje').text)
        self.assertEqual(self.huella_tickets(), self.originales)


class StockLoteTransferenciaTests(SimpleTestCase):
    def test_consulta_lote_exacto_descontando_compromisos(self):
        with patch.object(sap, '_rows', return_value=[{'stock': '25', 'committed': '5.62'}]) as rows:
            stock = sap.consultar_stock_lote_transferencia('TEST', '950050', 'Z_DESCAR', 'LOTE-X')
        self.assertEqual(stock['available'], Decimal('19.38'))
        sql, params = rows.call_args.args
        self.assertIn('"OBTN"', sql)
        self.assertIn('"OBTQ"', sql)
        self.assertIn('"CommitQty"', sql)
        self.assertEqual(params, ['950050', 'Z_DESCAR', 'LOTE-X'])
        self.assertEqual(rows.call_args.kwargs, {'empresa_id': 2})

    def test_ausencia_y_error_de_lectura_bloquean_sin_fabricar_saldo(self):
        with patch.object(sap, '_rows', return_value=[]), self.assertRaisesMessage(ValueError, 'registro verificable'):
            sap.consultar_stock_lote_transferencia('TEST', '950050', 'Z_DESCAR', 'LOTE-X')
        with patch.object(sap, '_rows', side_effect=RuntimeError('Lectura simulada fallida')), self.assertRaisesMessage(ValueError, 'No fue posible verificar'):
            sap.consultar_stock_lote_transferencia('TEST', '950050', 'Z_DESCAR', 'LOTE-X')
