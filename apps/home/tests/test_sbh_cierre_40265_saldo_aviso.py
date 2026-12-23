"""Cierre #40265 con SAL confirmado y SAP simulado, incluidas sus respuestas."""
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from requests import Response

from apps.home.services import ingreso_sap_sbh as s
from apps.home.tests.test_sbh_cierre_40262_romana import CierreRomanaFixture
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient


class Cierre40265SaldoAvisoTests(CierreRomanaFixture, TransactionTestCase):
    citacion_id = 40265
    guia = '60208'
    folio_sal = '356078'
    borrador_id = 3605

    def setUp(self):
        super().setUp()
        self.saldo = 22
        self.linea_pedido['OpenQuantity'] = 22
        self.declaracion = self.guardar_lotes('22.000')

    def _confirmar(self):
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        datos = respuesta.json()['preparacion']
        self.assertTrue(datos['preparacion_vigente'])
        self.assertFalse(datos['bloquea_autorizacion'])
        self.assertEqual(datos['lotes_preparados']['folio_sal'], self.folio_sal)
        return datos

    def _verificar_cantidad_borrador(self):
        endpoint, payload = self.client_sap.patch_json.call_args.args[:2]
        self.assertEqual(endpoint, 'Drafts(3605)')
        self.assertEqual(payload['FolioNumber'], 60208)
        linea = payload['DocumentLines'][0]
        self.assertEqual(Decimal(str(linea['Quantity'])), Decimal('22.050'))
        self.assertEqual([Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']], [Decimal('22.050')])
        self.assertEqual(linea['BatchNumbers'][0]['U_SUI'], self.sui)
        self.assertEqual(linea['BatchNumbers'][0]['U_ItemSerna'], '44971')
        self.assertEqual(s.apertura.cargar(self.citacion), self.declaracion)

    def test_40265_sap_acepta_22050_con_saldo_22000(self):
        datos = s.presentacion_cierre(self.citacion)
        self.assertTrue(datos['bloquea_autorizacion'])
        self.assertEqual(datos['ticket_folio'], '356078')
        self.assertIn('50 kg de saldo insuficiente', datos['aviso_saldo'])
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.patch_json.assert_not_called()
        datos = self._confirmar()
        self.assertIn('50 kg de saldo insuficiente', datos['aviso_saldo'])
        self.client_sap.patch_json.assert_not_called()
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['docentry'], 90001)
        self.assertIn('50 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._confirmado()
        self._verificar_cantidad_borrador()
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 3605)
        self.assertIn('50 kg de saldo insuficiente', self.registro.preparacion['aviso_saldo_cierre'])
        self.client_sap.post_json.assert_called_once()

    def test_saldo_disminuye_despues_de_confirmar(self):
        self.saldo = 23
        self.linea_pedido['OpenQuantity'] = 23
        self.assertFalse(self._confirmar()['aviso_saldo'])
        self.saldo = 22
        self.linea_pedido['OpenQuantity'] = 22
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('50 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._confirmado()
        self._verificar_cantidad_borrador()

    def _rechazo_sap(self, *args, **kwargs):
        http = Response()
        http.status_code = 400
        http._content = b'{"error":{"code":-5002,"message":{"value":"SAP QA: cantidad superior al saldo permitido"}}}'
        return SapServiceLayerClient._json_or_error(http, 'Cierre SBH simulado')

    def test_sap_rechaza_conversion_mantiene_borrador_para_revision(self):
        self._confirmar()
        self.client_sap.post_json.side_effect = self._rechazo_sap
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('SAP QA: cantidad superior al saldo permitido', respuesta.json()['message'])
        self.assertIn('50 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._sin_confirmacion()
        self._verificar_cantidad_borrador()
        self.assertEqual(self.registro.estado, 'ERROR')
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 3605)
        self.assertEqual(Decimal(str(self.borrador['DocumentLines'][0]['Quantity'])), Decimal('22.050'))
        historial = self.registro.preparacion['historial_cierre'][-1]
        self.assertEqual((historial['resultado'], historial['codigo_sap']), ('RECHAZADO', -5002))
        self.assertEqual(self.registro.preparacion['historial_confirmacion_peso'][-1]['folio_sal'], '356078')
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_sap_rechaza_patch_conserva_borrador_original(self):
        self._confirmar()
        self.client_sap.patch_json.side_effect = self._rechazo_sap
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('SAP QA: cantidad superior al saldo permitido', respuesta.json()['message'])
        self.assertIn('50 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'ERROR')
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 3605)
        self.assertEqual(self.borrador, self.original)
        self.client_sap.post_json.assert_not_called()
        self.client_sap.post_draft.assert_not_called()

    def test_respuesta_incierta_se_concilia_sin_repetir_conversion(self):
        self._confirmar()

        def respuesta_perdida(*args, **kwargs):
            self._convertir(*args, **kwargs)
            self.visible = False
            raise TimeoutError('Respuesta perdida SAP QA')

        self.client_sap.post_json.side_effect = respuesta_perdida
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertTrue(respuesta.json()['pending_reconciliation'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.assertEqual(self.cerrar().status_code, 409)
        self.visible = True
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self._verificar_cantidad_borrador()
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_called_once()

    def test_cambio_identidad_linea_despues_de_confirmar_sigue_bloqueando(self):
        self._confirmar()
        with patch('apps.home.sap_di_api._rows', return_value=[
                {'ItemCode': 'OTRO', 'OpenQty': 22, 'unitMsr': 'MT'}]):
            datos = s.presentacion_cierre(self.citacion)
            self.assertTrue(datos['bloquea_autorizacion'])
            self.assertTrue(datos['ajuste']['pendiente'])
            respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('ya no coincide', respuesta.json()['message'])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
