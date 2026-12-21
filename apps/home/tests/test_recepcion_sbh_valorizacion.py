"""Valorización parcial con SQLite desechable y SAP simulado."""
import json
import copy
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.home.models import INGRESO_SAP_SBH
from apps.home.services import ingreso_sap_sbh as servicio
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as preview_fixtures
from apps.home.tests import test_sbh_cierre_sin_sui as cierre_fixtures
from apps.home.tests import test_ingreso_sap_sbh as ingreso_fixtures
from apps.integrations.sap_b1 import recepcion_valorizacion as valor


class PayloadValorizacionTests(SimpleTestCase):
    def setUp(self):
        self.fixture = preview_fixtures.DraftRecepcionEstanqueSbhUdfTests()
        self.fixture.setUp()

    def construir(self, cantidad, precio, descuento=0, total_pedido='1643040'):
        f = self.fixture
        f.linea.update(UnitPrice=precio, DiscountPercent=descuento,
                       Price=Decimal(str(precio)) * (1 - Decimal(str(descuento)) / 100),
                       LineTotal=Decimal(total_pedido), Quantity=200000, OpenQuantity=200000)
        with f._mocks(), patch.object(f.client, 'post_draft') as post:
            resultado = servicio.sap.build_goods_receipt_draft_preview(
                f.citacion, origen_cantidad=servicio.sap.ORIGEN_CANTIDAD_PESO_GUIA,
                cantidad_informada=Decimal(cantidad) * 1000, lotes_locales=True)
            post.assert_not_called()
        self.assertEqual(resultado['errors'], [])
        return resultado

    def test_casos_confirmados_creacion_y_patch_no_copian_total_pedido(self):
        for cantidad, precio, total, esperado in (
            ('29.65', '1630', '1643040.00', '48329.50'),
            ('25.76', '1', '11886.578', '25.76'),
        ):
            with self.subTest(cantidad=cantidad):
                preview = self.construir(cantidad, precio, total_pedido=total)
                linea = preview['payload']['DocumentLines'][0]
                self.assertNotIn('LineTotal', linea)
                self.assertNotIn('RowTotalFC', linea)
                self.assertEqual(preview['source_data']['valorizacion']['neto'], esperado)
                f = self.fixture
                with f._mocks(), patch.object(servicio.sap, 'get_goods_receipt_draft_guide_status', return_value={
                    'sent': True, 'docentry': 700, 'request_json': preview['payload'],
                }), patch.object(servicio.sap, 'get_goods_receipt_draft_update_status', return_value={}):
                    actualizado = servicio.sap.build_goods_receipt_draft_update_with_salida_lote(
                        f.citacion, Decimal(cantidad) * 1000, enviar_lote=False)
                self.assertEqual(actualizado['errors'], [])
                patch_linea = actualizado['payload']['DocumentLines'][0]
                self.assertNotIn('LineTotal', patch_linea)
                self.assertNotIn('RowTotalFC', patch_linea)
                self.assertEqual(patch_linea['UnitPrice'], float(precio))
                self.assertEqual(patch_linea['Quantity'], float(cantidad))
                for campo in ('BaseType', 'BaseEntry', 'BaseLine'):
                    self.assertEqual(patch_linea[campo], linea[campo])

    def test_descuento_autorizado_se_aplica_una_vez(self):
        preview = self.construir('2.5', '1000', descuento=10)
        linea = preview['payload']['DocumentLines'][0]
        self.assertEqual(linea['UnitPrice'], 1000)
        self.assertEqual(linea['DiscountPercent'], 10)
        self.assertNotIn('Price', linea)
        self.assertEqual(preview['source_data']['valorizacion']['neto'], '2250.00')

    def test_redondeo_de_moneda_y_factor_de_unidad(self):
        preview = self.construir('25.755', '1')
        self.assertEqual(preview['source_data']['valorizacion']['neto'], '25.76')
        self.fixture.linea['UnitsOfMeasurment'] = 1000
        preview = self.construir('25.76', '1')
        self.assertEqual(preview['source_data']['valorizacion']['neto'], '25.76')
        self.assertEqual(preview['payload']['DocumentLines'][0]['UnitsOfMeasurment'], 1000)

    def test_moneda_extranjera_verifica_row_total_fc(self):
        f = self.fixture
        with patch.object(valor, 'configuracion_moneda', return_value={'moneda_local': 'CLP', 'decimales': 2}):
            esperado = valor.condiciones({'DocCurrency': 'USD'}, f.linea, '25.76')
        recibido = dict(DocCurrency='USD', DiscountPercent=0, DocumentLines=[dict(
            Quantity=25.76, UnitPrice=100, DiscountPercent=0, Currency='USD',
            UoMCode='MT', UoMEntry=2, UnitsOfMeasurment=1,
            RowTotalFC=2576, LineTotal=999999)])
        self.assertEqual(esperado['campo_neto'], 'RowTotalFC')
        self.assertEqual(valor.diferencias(recibido, esperado), [])
        recibido['DocumentLines'][0]['RowTotalFC'] = 999999
        self.assertTrue(valor.diferencias(recibido, esperado))

    def test_precio_o_precision_desconocidos_bloquean_payload(self):
        f = self.fixture
        f.linea['UnitPrice'] = None
        with f._mocks():
            preview = servicio.sap.build_goods_receipt_draft_preview(
                f.citacion, origen_cantidad=servicio.sap.ORIGEN_CANTIDAD_PESO_GUIA,
                cantidad_informada=25760, lotes_locales=True)
        self.assertFalse(preview['payload'])
        self.assertIn('UnitPrice', ' '.join(preview['errors']))

    def test_diferencias_de_cantidad_precio_descuento_moneda_y_unidad(self):
        preview = self.construir('2.5', '1000', descuento=10)
        esperado = preview['source_data']['valorizacion']
        original = preview['payload']
        original['DocumentLines'][0]['LineTotal'] = 2250
        self.assertEqual(valor.diferencias(original, esperado), [])
        for campo, cambio in [('Quantity', 3), ('UnitPrice', 900), ('DiscountPercent', 20),
                              ('Currency', 'EUR'), ('UoMCode', 'KG'), ('UnitsOfMeasurment', 1000)]:
            with self.subTest(campo=campo):
                documento = copy.deepcopy(original)
                documento['DocumentLines'][0][campo] = cambio
                self.assertTrue(valor.diferencias(documento, esperado))

    def test_descuento_cabecera_se_conserva_sin_duplicarlo_en_linea(self):
        f = self.fixture
        pedido = {'DocCurrency': 'USD', 'DiscountPercent': 5}
        f.linea.update(UnitPrice=1000, DiscountPercent=10)
        with patch.object(valor, 'configuracion_moneda', return_value={'moneda_local': 'USD', 'decimales': 2}):
            esperado = valor.condiciones(pedido, f.linea, '2.5')
        self.assertEqual(esperado['neto'], '2250.00')
        self.assertEqual(esperado['descuento_documento'], '5')


class CierreValorizacionTests(cierre_fixtures.CierrePatioSinSuiTests):
    def escenario(self, cantidad, precio, total_pedido):
        self.linea_pedido.update(UnitPrice=precio, Quantity=200000, OpenQuantity=200000, LineTotal=total_pedido)
        self.borrador['DocumentLines'][0].update(UnitPrice=precio, LineTotal=total_pedido)
        datos = json.loads(self.ticket.DO_CVALOR)
        datos['peso_neto'] = float(Decimal(cantidad) * 1000)
        self.ticket.DO_CVALOR = json.dumps(datos)
        self.ticket.save(update_fields=['DO_CVALOR'])

    def comprobar_exito(self, cantidad, precio, total, neto):
        self.escenario(cantidad, precio, total)
        respuesta = servicio.registrar(self.citacion, self.cd, cierre=True)
        self.assertTrue(respuesta['success'], respuesta)
        self.assertEqual(Decimal(str(self.documento['DocumentLines'][0]['LineTotal'])), Decimal(neto))
        self.client_sap.post_json.assert_called_once()
        llamadas = self.client_sap.mock_calls
        patch_indice = next(i for i, c in enumerate(llamadas) if c[0] == 'patch_json')
        conversion_indice = next(i for i, c in enumerate(llamadas) if c[0] == 'post_json')
        self.assertTrue(any(c[0] == 'get_json' and c.args[0] == f'Drafts({self.borrador_id})'
                            for c in llamadas[patch_indice + 1:conversion_indice]))
        self.registro.refresh_from_db()
        self.assertTrue(self.registro.preparacion['verificacion_valorizacion']['verificada'])

    def comprobar_bloqueo(self, cantidad, precio, total, neto):
        self.escenario(cantidad, precio, total)
        def parche_incorrecto(*args, **kwargs):
            respuesta = self._parchear(*args, **kwargs)
            self.borrador['DocumentLines'][0]['LineTotal'] = total
            return respuesta
        self.client_sap.patch_json.side_effect = parche_incorrecto
        respuesta = servicio.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(respuesta['success'])
        self.assertIn(neto, respuesta['message'])
        self.assertIn(str(total), respuesta['message'])
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_not_called()
        self.registro.refresh_from_db()
        self.assertIsNone(self.registro.docentry)
        self.assertEqual(self.registro.estado, 'INCIERTO')

    def test_40149_valoriza_2965_mt(self):
        self.comprobar_exito('29.65', 1630, 1643040, '48329.50')

    def test_40144_valoriza_2576_mt(self):
        self.comprobar_exito('25.76', 1, 11886.578, '25.76')

    def test_40149_importe_incorrecto_bloquea_conversion(self):
        self.comprobar_bloqueo('29.65', 1630, 1643040, '48329.50')

    def test_40144_importe_incorrecto_bloquea_conversion(self):
        self.comprobar_bloqueo('25.76', 1, 11886.578, '25.76')

    def test_condicion_comercial_distinta_bloquea_antes_patch(self):
        def construir_alterado(*args, **kwargs):
            payload = ingreso_fixtures.CONSTRUIR(*args, **kwargs)
            payload['DocumentLines'][0]['DiscountPercent'] = 50
            return payload
        with patch.object(servicio, 'construir', side_effect=construir_alterado):
            respuesta = servicio.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(respuesta['success'])
        self.assertIn('DiscountPercent', respuesta['message'])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_ingreso_incorrecto_conserva_docentry_y_reintento_no_duplica(self):
        self.escenario('29.65', 1630, 1643040)
        def convertir_incorrecto(*args, **kwargs):
            respuesta = self._convertir(*args, **kwargs)
            self.documento['DocumentLines'][0]['LineTotal'] = 1643040
            return respuesta
        self.client_sap.post_json.side_effect = convertir_incorrecto
        primera = servicio.registrar(self.citacion, self.cd, cierre=True)
        segunda = servicio.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(primera['success'])
        self.assertFalse(segunda['success'])
        self.assertEqual(primera['docentry'], 90001)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.docentry, 90001)
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.assertIn('48329.50', self.registro.error)
        self.assertIn('1643040', self.registro.error)
        self.assertFalse(self.registro.preparacion['verificacion_valorizacion']['verificada'])
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_called_once()
        self.assertEqual(INGRESO_SAP_SBH.objects.filter(CI_NID=self.citacion).count(), 1)

    def test_conciliacion_conserva_id_si_falla_otra_lectura(self):
        self.comprobar_exito('25.76', 1, 11886.578, '25.76')
        self.registro.refresh_from_db()
        self.registro.estado, self.registro.docentry = 'ERROR', None
        self.registro.save()
        consultas = []
        def leer_con_fallo(path, *args):
            if path.startswith('PurchaseDeliveryNotes?'):
                consultas.append(path)
                if len(consultas) == 2:
                    raise TimeoutError('Lectura de conciliación sin respuesta')
            return self._leer_sap(path, *args)
        self.client_sap.get_json.side_effect = leer_con_fallo
        resultado = servicio.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['docentry'], 90001)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.docentry, 90001)
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_called_once()
