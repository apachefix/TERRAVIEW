"""Recepción #40262 con datos sintéticos y SAP simulado."""
import copy
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch

from django.test import TransactionTestCase
from django.urls import reverse

from apps.home import views
from apps.home.services import ingreso_sap_sbh as s
from apps.home.tests import test_sbh_cierre_sin_sui as fixtures


class CierreRomanaFixture:
    citacion_id = 40262
    borrador_id = 3600
    borrador_num = 13220
    guia = '60203'
    folio_sal = '356076'
    destino = 'TK05'
    muestreo_patio = False
    sui = '123456'
    peso_ticket_kg = 22050

    crear_citacion = fixtures.CierrePatioSinSuiTests.crear_citacion
    camion = fixtures.CierrePatioSinSuiTests.camion
    etapa = fixtures.CierrePatioSinSuiTests.etapa
    derivar = fixtures.CierrePatioSinSuiTests.derivar
    _leer_sap = fixtures.CierrePatioSinSuiTests._leer_sap
    _sin_confirmacion = fixtures.CierrePatioSinSuiTests._sin_confirmacion
    _convertir = fixtures.CierrePatioSinSuiTests._convertir
    _salidas = fixtures.CierrePatioSinSuiTests._salidas
    cerrar = fixtures.CierrePatioSinSuiTests.cerrar
    _confirmado = fixtures.CierrePatioSinSuiTests._confirmado

    def setUp(self):
        fixtures.CierrePatioSinSuiTests.setUp(self)
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save(update_fields=['CDO_BREQUIERE_APERTURA_LOTE'])
        views.guardar_dato_operacion_codigo(self.citacion, s.sap.CAMPO_PESO_INFORMADO_GUIA, '22000', self.actor)
        self.original['DocumentLines'][0]['Quantity'] = 22
        self.borrador = copy.deepcopy(self.original)
        self.registro.preparacion['borrador_payload'] = copy.deepcopy(self.original)
        self.registro.save(update_fields=['preparacion'])
        ticket = json.loads(self.ticket.DO_CVALOR)
        ticket['folio'] = self.folio_sal
        self.ticket.DO_CVALOR = json.dumps(ticket)
        self.ticket.save(update_fields=['DO_CVALOR'])
        with patch.object(s.apertura, 'puede_editar', return_value=True):
            s.apertura.confirmar_sui(self.citacion, self.actor, self.sui)
        self.saldo = 50
        self.guardar_lotes('22.050')
        self.confirmar_url = reverse('ingreso_sbh_preparar_cierre', args=[self.citacion_id, 'lotes'])

    def guardar_lotes(self, *cantidades):
        detalle = dict(numero_guia=self.guia, unidad='MT', version=1, grupos=[
            dict(id=str(uuid.uuid4()), referencia=s.apertura.referencia(i), filas=[
                dict(id=str(uuid.uuid4()), cantidad=cantidad, sui_reporte=self.sui,
                     sernapesca=str(44970 + i), elaboracion='2026-12-01', vencimiento='2027-12-01')])
            for i, cantidad in enumerate(cantidades, 1)])
        views.guardar_dato_operacion_codigo(self.citacion, s.apertura.CAMPO_APERTURA,
                                           json.dumps(detalle), self.actor)
        return detalle

    def _hana(self, sql, params, **kwargs):
        if '"POR1"' in sql:
            return [{'ItemCode': '980047', 'OpenQty': self.saldo, 'unitMsr': 'MT'}]
        return fixtures.CierrePatioSinSuiTests._hana(self, sql, params, **kwargs)

    def _parchear(self, endpoint, payload, *args, **kwargs):
        self._sin_confirmacion()
        self.assertEqual(endpoint, f'Drafts({self.borrador_id})')
        self.borrador = copy.deepcopy(payload)
        linea = self.borrador['DocumentLines'][0]
        linea['LineTotal'] = float(Decimal(str(linea['Quantity'])).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.preparacion['lotes_cierre']['batch_numbers'], linea['BatchNumbers'])
        return {'status_code': 204}

    def confirmar_peso(self, token=None):
        if token is None:
            token = s.presentacion_cierre(self.citacion)['token_confirmacion']
        return self.client.post(self.confirmar_url, {'token_confirmacion': token, '_empresa_id': 2})


class Cierre40262RomanaTests(CierreRomanaFixture, TransactionTestCase):
    def test_40262_lote_a_ya_suma_sal(self):
        original = s.apertura.cargar(self.citacion)
        datos = s.presentacion_cierre(self.citacion)
        self.assertEqual(datos['ticket_folio'], '356076')
        self.assertEqual(Decimal(datos['ajuste']['diferencia']), Decimal('0'))
        self.assertEqual(Decimal(datos['ajuste']['diferencia_borrador']), Decimal('.050'))
        self.assertEqual(Decimal(datos['propuesta'][0]['ajustada']), Decimal('22.050'))
        self.assertTrue(datos['bloquea_autorizacion'])
        self.assertEqual(self.confirmar_peso('').status_code, 409)
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.patch_json.assert_not_called()
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        confirmado = respuesta.json()['preparacion']['lotes_preparados']
        self.assertEqual(confirmado['folio_sal'], '356076')
        self.assertEqual(confirmado['usuario_id'], self.cd.pk)
        self.assertTrue(confirmado['fecha_iso'])
        self.assertEqual(Decimal(confirmado['peso_ticket_kg']), Decimal(22050))
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        linea = self.documento['DocumentLines'][0]
        self.assertEqual(linea['U_NXTicket'], self.folio_sal)
        self.assertEqual(self.borrador['DocumentLines'][0]['U_NXTicket'], self.folio_sal)
        self.assertNotIn('U_NXTicket', linea['BatchNumbers'][0])
        self.assertNotEqual(self.documento['FolioNumber'], self.folio_sal)
        self.assertEqual(Decimal(str(linea['Quantity'])), Decimal('22.050'))
        self.assertEqual([Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']], [Decimal('22.050')])
        self.assertEqual(s.apertura.cargar(self.citacion), original)
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '22000')
        self.assertEqual(self.registro.preparacion['borrador_payload']['DocumentLines'][0]['Quantity'], 22)

    def test_apertura_ignora_peso_manual_qa_y_usa_sal(self):
        self.registro.preparacion['peso_prueba_sap'] = {
            'kg': '22000', 'ticket_dato_id': self.ticket.pk,
            'ticket_huella': s.huella(json.loads(self.ticket.DO_CVALOR)),
        }
        self.registro.save(update_fields=['preparacion'])
        with patch.object(s, 'qa_peso_manual_habilitado', return_value=True):
            self.assertEqual(s.peso_efectivo_kg(self.citacion), Decimal(22050))
            self.assertFalse(s.presentacion_cierre(self.citacion)['qa_manual'])
            with self.assertRaisesRegex(ValueError, 'SAL confirmado'):
                s.guardar_peso_prueba(self.citacion, self.cd, '22000')

    def test_varios_lotes_y_cambio_posterior_requiere_confirmar(self):
        self.guardar_lotes('10', '7', '5')
        datos = s.presentacion_cierre(self.citacion)
        self.assertEqual([Decimal(f['ajustada']) for f in datos['propuesta']],
                         [Decimal(10), Decimal(7), Decimal('5.05')])
        respuesta = self.confirmar_peso(datos['token_confirmacion'])
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.guardar_lotes('12', '10')
        self.assertEqual(self.confirmar_peso(datos['token_confirmacion']).status_code, 409)
        self.assertEqual(self.cerrar().status_code, 409)
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        ticket = json.loads(self.ticket.DO_CVALOR)
        ticket.update(folio='356077', peso_neto=21950)
        self.ticket.DO_CVALOR = json.dumps(ticket)
        self.ticket.save(update_fields=['DO_CVALOR'])
        self.assertFalse(s.presentacion_cierre(self.citacion)['preparacion_vigente'])
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.patch_json.assert_not_called()
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        lotes = self.documento['DocumentLines'][0]['BatchNumbers']
        self.assertEqual([Decimal(str(b['Quantity'])) for b in lotes], [Decimal(12), Decimal('9.95')])
        self.assertEqual([(b['U_SUI'], b['U_ItemSerna'], b['ManufacturingDate'], b['ExpiryDate']) for b in lotes],
                         [(self.sui, '44971', '2026-12-01', '2027-12-01'),
                          (self.sui, '44972', '2026-12-01', '2027-12-01')])
        self.registro.refresh_from_db()
        self.assertEqual(len(self.registro.preparacion['historial_confirmacion_peso']), 3)

    def test_excedente_enviado_solo_al_ultimo_lote(self):
        original = self.guardar_lotes('10', '7', '5')
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        linea = self.documento['DocumentLines'][0]
        self.assertEqual([Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']],
                         [Decimal(10), Decimal(7), Decimal('5.05')])
        self.assertEqual(sum(Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']),
                         Decimal(str(linea['Quantity'])))
        self.assertEqual(s.apertura.cargar(self.citacion), original)

    def test_descuento_500_kg_desde_declaracion_independiente_del_borrador(self):
        original = self.guardar_lotes('10', '7', '5.550')
        datos = s.presentacion_cierre(self.citacion)
        self.assertEqual(Decimal(datos['ajuste']['total_original']), Decimal('22.550'))
        self.assertEqual(Decimal(datos['ajuste']['diferencia']), Decimal('0.500'))
        self.assertEqual([Decimal(f['ajustada']) for f in datos['propuesta']],
                         [Decimal(10), Decimal(7), Decimal('5.050')])
        self.assertEqual(self.cerrar().status_code, 409)
        respuesta = self.confirmar_peso(datos['token_confirmacion'])
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        linea = self.documento['DocumentLines'][0]
        self.assertEqual(Decimal(str(linea['Quantity'])), Decimal('22.050'))
        self.assertEqual([Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']],
                         [Decimal(10), Decimal(7), Decimal('5.050')])
        self.assertEqual(s.apertura.cargar(self.citacion), original)

    def test_descuento_bloqueado_si_ultimo_lote_insuficiente(self):
        for cantidades in (('22.050', '0.500'), ('22.200', '0.350')):
            with self.subTest(cantidades=cantidades):
                original = self.guardar_lotes(*cantidades)
                datos = s.presentacion_cierre(self.citacion)
                self.assertTrue(datos['ajuste']['pendiente'])
                self.assertIn('cero o negativo', ' '.join(datos['ajuste']['motivos']))
                self.assertTrue(datos['bloquea_autorizacion'])
                self.assertEqual(self.confirmar_peso(datos['token_confirmacion']).status_code, 409)
                self.assertEqual(self.cerrar().status_code, 409)
                self.assertEqual(s.apertura.cargar(self.citacion), original)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_saldo_insuficiente_conserva_confirmacion_y_avisa(self):
        self.saldo = 22
        self.linea_pedido['OpenQuantity'] = 22
        respuesta = self.confirmar_peso()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        datos = respuesta.json()['preparacion']
        self.assertTrue(datos['preparacion_vigente'])
        self.assertFalse(datos['bloquea_autorizacion'])
        self.assertIn('50 kg de saldo insuficiente', datos['aviso_saldo'])
        self.assertTrue(s.presentacion_cierre(self.citacion)['preparacion_vigente'])
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('50 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._confirmado()
