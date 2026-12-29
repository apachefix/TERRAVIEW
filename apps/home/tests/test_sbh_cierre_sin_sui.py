"""Reproducción de #39821 exclusivamente con SQLite y SAP simulado.

Ejecutar con apps.home.tests.run_sap_empresa_aislamiento.
"""
import copy
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase
from django.urls import reverse
from requests import HTTPError, Response

from apps.home import views
from apps.home.models import (
    CITACION, CITACION_DETALLE_OPERACIONAL, DETALLE_SECUENCIA, INGRESO_SAP_SBH,
    OPERACION_PLANTA_LOG, RESULTADO_CALIDAD_OPERACION, SECUENCIA,
)
from apps.home.services import ingreso_sap_sbh as s, muestreo_patio as mp, sbh_transporte
from apps.home.tests import test_ingreso_sap_sbh as fixtures
from apps.integrations.sap_b1.sap_config import get_sap_company_db, sap_destination

ESTADO_BORRADOR = s.sap.get_goods_receipt_draft_guide_status


class CierrePatioSinSuiTests(TransactionTestCase):
    citacion_id = 39821
    borrador_id = 3565
    borrador_num = 13211
    guia = '99435'
    destino = 'TK05'
    muestreo_patio = True
    sui = ''
    peso_ticket_kg = 27410

    camion = fixtures.IngresoSbhTests.camion
    etapa = fixtures.IngresoSbhTests.etapa
    derivar = fixtures.IngresoSbhTests.derivar

    def crear_citacion(self):
        secuencia_fixture = self.secuencia
        self.secuencia, _ = SECUENCIA.objects.get_or_create(id=56, defaults={
            'US_NID': self.actor, 'EP_NID': self.empresas[2], 'SE_CTIPO': 'RECEPCION',
            'SE_CCODIGO': 'RECEPCION_ESTANQUE_SBH', 'SE_CNOMBRE': 'Estanque SBH', 'SE_BHABILITADO': True,
        })
        DETALLE_SECUENCIA.objects.filter(SC_NID=secuencia_fixture).update(SC_NID=self.secuencia)
        citacion = CITACION.objects.create(
            id=self.citacion_id, US_NID=self.actor, EP_NID=self.empresas[2], PL_NID=self.plan,
            SC_NID=self.secuencia, CI_FFECHACITACION=views.timezone.now(), CI_NCUPO=1,
            CI_CTIPO='RECEPCION', CI_CESTADO='Insumo Programado', CI_BMUESTREO_PATIO=self.muestreo_patio,
            CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO=self.guia,
        )
        self.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=citacion, EP_NID=citacion.EP_NID, CDO_CORIGEN='planificacion',
            CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO=self.destino,
            CDO_CINSUMO='Producto QA', CDO_CCODIGO_SAP='980047', CDO_CPEDIDO_SAP='100',
            CDO_CSAP_OPOR_ID='100', CDO_CPROVEEDOR_CODIGO='TEST',
            CDO_CTIPO_RECEPCION='IMPORTACION', CDO_CSUI=self.sui,
            CDO_CFECHA_VENCIMIENTO='01012027', CDO_BREQUIERE_APERTURA_LOTE=False,
        )
        return citacion

    def setUp(self):
        fixtures.IngresoSbhTests.setUp(self)
        self.truck.CPA_CTIPO_RECEPCION = 'IMPORTACION'
        self.truck.CPA_CSUI = self.sui
        self.truck.CPA_CFECHAVENCIMIENTOPRODUCTO = '01012027'
        self.truck.CPA_CRUT_TRANSPORTISTA = '76000000-0'
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = 'Transporte QA'
        self.truck.CPA_CRUT_CONDUCTOR = '12345678-5'
        self.truck.CPA_CTELEFONO_CONDUCTOR = '912345678'
        self.truck.CPA_CCODIGO_PAIS_TELEFONO = '+56'
        self.truck.save()
        if self.muestreo_patio:
            for accion in ('iniciar', 'finalizar', 'aprobar'):
                mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, accion, 'Calidad QA')
        else:
            RESULTADO_CALIDAD_OPERACION.objects.create(
                CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan, US_NID=self.calidad,
                RCO_CESTADO='APROBADO', RCO_FINICIO=views.timezone.now(),
            )
        views.guardar_dato_operacion_codigo(
            self.citacion, s.sap.CAMPO_PESO_INFORMADO_GUIA, '25000', self.actor)
        self.peso_ticket = self.peso_ticket_kg
        self.ticket = views.guardar_dato_operacion_codigo(
            self.citacion, s.sap.CAMPO_TICKET_PESAJE_SAL, json.dumps({
                'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
                'citacion_id': self.citacion_id, 'patente': self.truck.CPA_CPATENTE,
                'peso_neto': self.peso_ticket, 'folio': 'QA-39821',
            }), self.actor,
        )
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan, US_NID=self.actor,
            OPL_CPASO='Pesaje Salida', OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.original = dict(sbh_transporte.cabecera(self.citacion), DocCurrency='USD', DiscountPercent=0, DocumentLines=[{
            'ItemCode': '980047', 'WarehouseCode': self.destino, 'BaseEntry': 100,
            'BaseType': 22, 'BaseLine': 0, 'Quantity': 25, 'UoMCode': 'MT', 'UoMEntry': 2,
            'UnitPrice': 1, 'DiscountPercent': 0, 'Currency': 'USD', 'UnitsOfMeasurment': 1,
        }])
        self.registro = INGRESO_SAP_SBH.objects.create(
            CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={
                'destino_sap': sap_destination(2), 'borrador_docentry': self.borrador_id,
                'borrador_docnum': self.borrador_num, 'borrador_estado': 'CONFIRMADO',
                'borrador_payload': copy.deepcopy(self.original),
            },
        )
        self.saldo_pedido = 50
        self.documento = None
        self.visible = False
        self.reservas = set()
        self.materializados = set()
        self.contador = 119
        self.borrador = copy.deepcopy(self.original)
        self.linea_pedido = dict(ItemCode='980047', LineNum=0, Quantity=50,
                                 OpenQuantity=50, UoMCode='MT', LineStatus='bost_Open',
                                 UoMEntry=2, UnitPrice=1, DiscountPercent=0, Currency='USD', UnitsOfMeasurment=1)
        config = SimpleNamespace(company_db=get_sap_company_db(2), username='QA')
        for objeto, nombre, valor in (
            (s, 'construir', fixtures.CONSTRUIR),
            (s, 'load_config', lambda *a, **kw: config),
            (s.sap, 'load_config', lambda *a, **kw: config),
            (s.sap, 'SapServiceLayerClient', lambda *a, **kw: self.client_sap),
        ):
            patch.object(objeto, nombre, new=valor).start()
        # Restaura la lectura local del borrador; el fixture general la simula vacía.
        patch.object(s.sap, 'get_goods_receipt_draft_guide_status', new=ESTADO_BORRADOR).start()
        patch.object(s, 'qa_peso_manual_habilitado', return_value=False).start()
        patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True).start()
        patch.object(views, 'usuario_es_operacion_planta', return_value=True).start()
        patch.object(views, '_obtener_citacion_operacion_planta_ajax',
                     return_value=(self.citacion, None)).start()
        patch.object(views, 'obtener_paso_activo_operacion', return_value=(
            views.PASO_AUTORIZAR_SALIDA, ['ASISTENTE RECEPCION'], set())).start()
        patch.object(views, 'usuario_puede_paso_operacion', return_value=True).start()
        patch.object(views, '_leer_revision_conformidad_sbh',
                     return_value={'recepcion_conforme': 'SI'}).start()
        patch.object(views, '_estado_timbrado_documentos_terramar', return_value={'completo': True}).start()
        patch.object(views, 'validar_estanque_recepcion_persistido', return_value=(self.destino, '')).start()
        autorizar = views._registrar_autorizar_salida

        def autorizar_con_ingreso_confirmado(*args, **kwargs):
            self.registro.refresh_from_db()
            self.assertEqual((self.registro.estado, self.registro.docentry), ('CONFIRMADO', 90001))
            return autorizar(*args, **kwargs)

        patch.object(views, '_registrar_autorizar_salida', side_effect=autorizar_con_ingreso_confirmado).start()
        self.lecturas_hana = patch('apps.home.sap_di_api._rows', side_effect=self._hana).start()
        self.client_sap.get_json.side_effect = self._leer_sap
        self.client_sap.patch_json.side_effect = self._parchear
        self.client_sap.post_json.side_effect = self._convertir
        self.client.force_login(self.cd)

    def _hana(self, sql, params, **kwargs):
        if 'FROM OADM' in sql:
            return [{'moneda_local': 'USD', 'decimales': 2}]
        if '"POR1"' in sql:
            return [{'ItemCode': '980047', 'OpenQty': self.saldo_pedido, 'unitMsr': 'MT'}]
        if '"OPDN"' in sql:
            return [dict(DocEntry=90001, draftKey=self.borrador_id, CANCELED='N', DocStatus='C',
                         Comments=self.documento.get('Comments'), Ref2=self.documento.get('Reference2'))]
        if '"Add conteo de entradas para lote"' in sql:
            return [{'CUENTA': self.contador}]
        if '"DRF16"' in sql:
            return [dict(DistNumber=b['BatchNumber'], DocEntry=self.borrador_id, DocStatus='O',
                         BaseEntry=100, BaseLine=0, WhsCode=self.destino)
                    for b in self.borrador['DocumentLines'][0].get('BatchNumbers', [])]
        if '"ODBN"' in sql:
            return [{'DistNumber': codigo} for codigo in self.reservas]
        if '"OBTN"' in sql:
            return [{'DistNumber': codigo} for codigo in self.materializados]
        raise AssertionError('Consulta HANA inesperada: ' + sql)

    def _leer_sap(self, path, *args):
        if path == "Items('980047')":
            return {'ItemCode': '980047', 'ManageBatchNumbers': 'tYES',
                    'SRIAndBatchManageMethod': 'bomm_OnEveryTransaction'}
        if path == f"Warehouses('{self.destino}')":
            return {'WarehouseCode': self.destino, 'Inactive': 'tNO'}
        if path == 'PurchaseOrders(100)':
            return {'CardCode': 'TEST', 'DocCurrency': 'USD', 'DocumentLines': [copy.deepcopy(self.linea_pedido)]}
        if path == f'Drafts({self.borrador_id})':
            return dict(DocumentStatus='bost_Open', **copy.deepcopy(self.borrador))
        if path.startswith('PurchaseDeliveryNotes?'):
            return {'value': [{'DocEntry': 90001}] if self.visible else []}
        if path == 'PurchaseDeliveryNotes(90001)':
            return copy.deepcopy(self.documento)
        raise AssertionError('Lectura SAP inesperada: ' + path)

    def _parchear(self, endpoint, payload, *args, **kwargs):
        self._sin_confirmacion()
        self.assertEqual(endpoint, f'Drafts({self.borrador_id})')
        self.borrador = copy.deepcopy(payload)
        linea = self.borrador['DocumentLines'][0]
        linea['LineTotal'] = float((Decimal(str(linea['Quantity'])) * Decimal(str(linea['UnitPrice']))
            * (1 - Decimal(str(linea['DiscountPercent'])) / 100)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
        self.reservas.update(b['BatchNumber'] for b in payload['DocumentLines'][0].get('BatchNumbers', []))
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.preparacion['lote_automatico_cierre']['batch_numbers'],
                         payload['DocumentLines'][0]['BatchNumbers'])
        return {'status_code': 204}

    def _sin_confirmacion(self, docentry=None):
        self.registro.refresh_from_db()
        self.assertNotEqual(self.registro.estado, 'CONFIRMADO')
        self.assertEqual(self.registro.docentry, docentry)
        self.assertFalse(self._salidas().exists())

    def _convertir(self, endpoint, payload, **kwargs):
        self._sin_confirmacion()
        self.assertEqual(endpoint, 'DraftsService_SaveDraftToDocument')
        self.assertEqual(payload, {'Document': {'DocEntry': self.borrador_id}})
        self.documento = dict(DocEntry=90001, DocNum=90002,
                              **copy.deepcopy(self.borrador))
        self.visible = True
        return {'status_code': 204, 'data': {}}

    def _salidas(self):
        return OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
                                                   OPL_CPASO=views.PASO_AUTORIZAR_SALIDA)

    def cerrar(self):
        return self.client.post(reverse('ajax_operacion_planta_autorizar_salida', args=[self.citacion_id]))

    def _confirmado(self):
        self.registro.refresh_from_db()
        self.assertEqual((self.registro.estado, self.registro.docentry), ('CONFIRMADO', 90001))
        self.assertEqual(self.registro.respuesta['DocEntry'], 90001)
        self.assertEqual(self._salidas().count(), 1)
        self.assertEqual(INGRESO_SAP_SBH.objects.filter(CI_NID=self.citacion).count(), 1)
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_caso_39821_convierte_mismo_borrador_con_peso_ticket_y_reintento_unico(self):
        # Una variación del ticket demuestra que no se fija el peso de la guía ni del caso.
        for peso in (27410, 23120):
            with self.subTest(peso=peso):
                self.ticket.DO_CVALOR = json.dumps({
                    'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida', 'peso_neto': peso, 'folio': '00039821',
                })
                self.ticket.save(update_fields=['DO_CVALOR'])
                if peso != 27410:
                    self._salidas().delete()
                    self.registro.estado, self.registro.docentry = 'NUEVO', None
                    self.registro.save()
                    self.visible = False
                    self.borrador = copy.deepcopy(self.original)
                    self.reservas.clear()
                    self.client_sap.reset_mock()
                respuesta = self.cerrar()
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                self.assertEqual(self.documento['DocumentLines'][0]['U_NXTicket'], '00039821')
                self._confirmado()
                self.assertEqual(self.cerrar().status_code, 200)
                ruta, enviado = self.client_sap.patch_json.call_args.args[:2]
                self.assertEqual(ruta, 'Drafts(3565)')
                self.assertEqual(enviado['DocumentLines'][0]['Quantity'], peso / 1000)
                self.assertNotIn('U_SUI', enviado['DocumentLines'][0])
                lotes = enviado['DocumentLines'][0]['BatchNumbers']
                self.assertEqual(len(lotes), 1)
                self.assertEqual(lotes[0]['Quantity'], peso / 1000)
                self.assertEqual(lotes[0]['BatchNumber'], 'LOTE-MP-980047-120-01-01')
                self.assertNotIn('U_SUI', lotes[0])
                self.assertNotIn('U_ItemSerna', lotes[0])
                self.assertNotIn('ManufacturingDate', lotes[0])
                self.assertEqual(lotes[0]['ExpiryDate'], '2027-01-01')
                self.assertEqual(self.original['DocumentLines'][0]['Quantity'], 25)
                self.client_sap.post_json.assert_called_once()
                self.assertTrue(any('"OPDN"' in c.args[0] for c in self.lecturas_hana.call_args_list))

    def test_sin_apertura_supera_saldo_y_sap_recibe_todo_el_sal(self):
        self.saldo_pedido = self.linea_pedido['OpenQuantity'] = '21.73'
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('5680 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._confirmado()
        linea = self.documento['DocumentLines'][0]
        self.assertEqual(linea['Quantity'], 27.41)
        self.assertEqual(linea['BatchNumbers'][0]['Quantity'], 27.41)
        self.assertEqual(self.cerrar().status_code, 200)
        self.client_sap.post_json.assert_called_once()

    def test_saldo_invalido_impide_escribir_sap(self):
        for saldo in (None, 'NaN', '-1', 'desconocido'):
            with self.subTest(saldo=saldo):
                self.saldo_pedido = saldo
                respuesta = self.cerrar()
                self.assertEqual(respuesta.status_code, 409)
                self.assertIn('Saldo SAP no verificable', respuesta.json()['message'])
        self._sin_confirmacion()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_nombre_transportista_vacio_bloquea_cierre_y_reintenta_mismo_borrador(self):
        self.borrador['U_NXNombreTransporte'] = ''
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('SAP no guardó el nombre del transportista', respuesta.json()['message'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'ERROR')
        self.assertEqual(self.registro.preparacion['borrador_docentry'], self.borrador_id)
        self.assertEqual(self.registro.preparacion['borrador_estado'], 'INCIERTO')
        self.assertEqual(self.registro.preparacion['borrador_respuesta']['U_NXNombreTransporte'], '')
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
        self.borrador['U_NXNombreTransporte'] = self.original['U_NXNombreTransporte']
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.assertEqual(self.registro.preparacion['borrador_estado'], 'CONFIRMADO')
        self.assertNotIn('borrador_diferencias_transporte', self.registro.preparacion)
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_draft.assert_not_called()

    def test_nombre_transportista_reducido_bloquea_cierre_y_conserva_borrador(self):
        nombre = 'Transportes QA ' + 'X' * 36
        self.assertEqual(len(nombre), 51)
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = nombre
        self.truck.save(update_fields=['CPA_CTRANSPORTISTA_DECLARADO'])
        self.assertEqual(sbh_transporte.cabecera(self.citacion)['U_NXNombreTransporte'], nombre)
        self.original['U_NXNombreTransporte'] = nombre
        self.registro.preparacion['borrador_payload'] = copy.deepcopy(self.original)
        self.registro.save(update_fields=['preparacion'])
        self.borrador['U_NXNombreTransporte'] = nombre[:40]

        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('Concilie antes de avanzar', respuesta.json()['message'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'ERROR')
        self.assertEqual(self.registro.preparacion['borrador_docentry'], self.borrador_id)
        self.assertEqual(self.registro.preparacion['borrador_respuesta']['U_NXNombreTransporte'], nombre[:40])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
        self.client_sap.post_draft.assert_not_called()

        self.borrador['U_NXNombreTransporte'] = nombre
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_draft.assert_not_called()

    def test_nombre_se_pierde_en_patch_bloquea_antes_de_convertir(self):
        def parche_con_perdida(*args, **kwargs):
            respuesta = self._parchear(*args, **kwargs)
            self.borrador['U_NXNombreTransporte'] = None
            return respuesta
        self.client_sap.patch_json.side_effect = parche_con_perdida
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('SAP no guardó el nombre del transportista', respuesta.json()['message'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'ERROR')
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_not_called()

    def test_con_apertura_sin_sui_bloquea_antes_de_contabilizar(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save(update_fields=['CDO_BREQUIERE_APERTURA_LOTE'])
        self.citacion._state.fields_cache.pop('detalle_operacional', None)
        # Aun con preparación vigente, el constructor exige confirmar la SUI.
        self.registro.preparacion['lotes_cierre'] = {
            'fuentes': s._fuentes_cierre(self.citacion), 'batch_numbers': [],
        }
        self.registro.save()
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(respuesta.json()['message'], s.apertura.SUI_SIN_CONFIRMAR)
        self._sin_confirmacion()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_rechazo_sap_no_autoriza_y_reintento_concilia_antes_de_convertir(self):
        self.saldo_pedido = self.linea_pedido['OpenQuantity'] = 19
        http = Response()
        http.status_code = 400
        http._content = b'{"error":{"code":-5002,"message":{"value":"Rechazo QA"}}}'
        self.client_sap.post_json.side_effect = HTTPError('Rechazo QA', response=http)
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('Rechazo QA', respuesta.json()['message'])
        self.assertIn('saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'ERROR')
        codigo = self.registro.preparacion['lote_automatico_cierre']['batch_number']
        self.contador = 999
        self.ticket.DO_CVALOR = json.dumps({
            'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida', 'peso_neto': 28345, 'folio': '00039822',
        })
        self.ticket.save(update_fields=['DO_CVALOR'])
        self.client_sap.post_json.side_effect = self._convertir
        self.client_sap.reset_mock()
        self.assertEqual(self.cerrar().status_code, 200)
        self._confirmado()
        self.assertEqual(self.registro.payload['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'], codigo)
        self.assertEqual(self.registro.payload['DocumentLines'][0]['BatchNumbers'][0]['Quantity'], 28.345)
        llamadas = self.client_sap.method_calls
        conciliacion = next(i for i, c in enumerate(llamadas)
                            if c[0] == 'get_json' and c.args[0].startswith('PurchaseDeliveryNotes?'))
        conversion = next(i for i, c in enumerate(llamadas) if c[0] == 'post_json')
        self.assertLess(conciliacion, conversion)
        self.client_sap.post_json.assert_called_once()

    def test_respuesta_perdida_concilia_en_sap_sin_repetir_conversion(self):
        self.saldo_pedido = self.linea_pedido['OpenQuantity'] = 19

        def respuesta_perdida(*args, **kwargs):
            self._convertir(*args, **kwargs)
            self.visible = False
            raise TimeoutError('Respuesta perdida QA')
        self.client_sap.post_json.side_effect = respuesta_perdida
        self.assertEqual(self.cerrar().status_code, 409)
        self.assertNotIn('Comments', self.borrador)
        self.assertEqual(self.documento['Reference2'], f'TV{self.citacion.pk}')
        self.documento['Comments'] = 'Producto comercial del pedido. Based On Purchase Orders 10001085.'
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'INCIERTO')
        pendiente = self.cerrar()
        self.assertEqual(pendiente.status_code, 409)
        self.assertIn('saldo insuficiente', pendiente.json()['aviso_saldo'])
        self.visible = True
        self.assertEqual(self.cerrar().status_code, 200)
        self._confirmado()
        self.client_sap.post_json.assert_called_once()
        self.client_sap.patch_json.assert_called_once()

    def test_referencia_ambigua_o_distinta_no_autoriza_ni_repite(self):
        def respuesta_perdida(*args, **kwargs):
            self._convertir(*args, **kwargs)
            raise TimeoutError('Conversion aceptada sin respuesta')
        self.client_sap.post_json.side_effect = respuesta_perdida
        self.assertEqual(self.cerrar().status_code, 409)
        def ambiguo(path, *args):
            if path.startswith('PurchaseDeliveryNotes?'):
                return {'value': [{'DocEntry': 90001}, {'DocEntry': 90002}]}
            return self._leer_sap(path, *args)
        self.client_sap.get_json.side_effect = ambiguo
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.get_json.side_effect = self._leer_sap
        self.documento['Reference2'] = 'TV90002'
        self.assertEqual(self.cerrar().status_code, 409)
        self._sin_confirmacion(90001)
        self.client_sap.post_json.assert_called_once()

    def test_204_sin_docentry_definitivo_no_autoriza_ni_repite(self):
        def sin_documento(*args, **kwargs):
            resultado = self._convertir(*args, **kwargs)
            self.visible = False
            return resultado
        self.client_sap.post_json.side_effect = sin_documento
        self.assertEqual(self.cerrar().status_code, 409)
        self.assertEqual(self.cerrar().status_code, 409)
        self._sin_confirmacion()
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.client_sap.post_json.assert_called_once()

    def test_ticket_distinto_en_ingreso_bloquea_sin_reconvertir(self):
        convertir = self._convertir

        def otro_sal(*args, **kwargs):
            respuesta = convertir(*args, **kwargs)
            self.documento['DocumentLines'][0]['U_NXTicket'] = 'otro-sal'
            return respuesta

        self.client_sap.post_json.side_effect = otro_sal
        for _ in range(2):
            respuesta = self.cerrar()
            self.assertEqual(respuesta.status_code, 409)
            self.assertIn('U_NXTicket', respuesta.json()['message'])
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.docentry, 90001)
        self.client_sap.post_json.assert_called_once()

    def test_ingreso_existente_se_verifica_sin_patch_ni_conversion(self):
        self.documento = s.construir(self.citacion, final=True, requiere_apertura=False)
        linea = self.documento['DocumentLines'][0]
        linea['U_NXTicket'] = s.borrador_sbh.sal_confirmado(self.citacion)['folio']
        linea['LineTotal'] = float((Decimal(str(linea['Quantity'])) * Decimal(str(linea['UnitPrice']))
            * (1 - Decimal(str(linea['DiscountPercent'])) / 100)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
        self.documento.update(DocEntry=90001, Reference2=f'TV{self.citacion.pk}', Comments='Nombre comercial de QA')
        self.visible = True
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_error_anterior_con_ingreso_materializado_concilia_antes_de_reservar(self):
        self.assertEqual(self.cerrar().status_code, 200)
        self._salidas().delete()
        self.registro.estado, self.registro.docentry = 'ERROR', None
        self.registro.save()
        self.materializados = {self.registro.preparacion['lote_automatico_cierre']['batch_number']}
        self.client_sap.reset_mock()
        with patch.object(s, '_codigos_lotes', side_effect=AssertionError('No reservar otra vez')):
            respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_reserva_evade_codigos_en_inventario_y_borradores_ajenos(self):
        self.materializados = {'LOTE-MP-980047-120-01-01'}
        self.reservas = {'LOTE-MP-980047-121-01-01'}
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.assertEqual(self.registro.preparacion['lote_automatico_cierre']['batch_number'],
                         'LOTE-MP-980047-122-01-01')

    def test_sap_exige_campo_sin_fuente_informa_faltante_sin_inventarlo(self):
        http = Response()
        http.status_code = 400
        http._content = b'{"error":{"code":-5002,"message":{"value":"U_ItemSerna obligatorio"}}}'
        self.client_sap.post_json.side_effect = HTTPError('Rechazo SAP', response=http)
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('Falta una fuente definida para U_ItemSerna', respuesta.json()['message'])
        self._sin_confirmacion()
        self.assertNotIn('U_ItemSerna', self.registro.payload['DocumentLines'][0]['BatchNumbers'][0])

    def test_antes_del_cierre_no_abre_lote_ni_reserva_codigo(self):
        with patch.object(s, '_codigos_lotes', side_effect=AssertionError('Reserva anticipada')):
            payload = s.construir_borrador(self.citacion)
        self.assertNotIn('BatchNumbers', payload['DocumentLines'][0])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_lote_grabado_con_cantidad_incorrecta_no_autoriza_ni_reconvierte(self):
        def cantidad_incorrecta(*args, **kwargs):
            respuesta = self._convertir(*args, **kwargs)
            self.documento['DocumentLines'][0]['BatchNumbers'][0]['Quantity'] = 25
            return respuesta
        self.client_sap.post_json.side_effect = cantidad_incorrecta
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('Quantity', respuesta.json()['message'])
        self._sin_confirmacion(docentry=90001)
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.post_json.assert_called_once()

    def test_error_no_permite_cambiar_la_variante_del_lote_reservado(self):
        http = Response()
        http.status_code = 400
        http._content = b'{"error":{"code":-5002}}'
        self.client_sap.post_json.side_effect = HTTPError('Rechazo', response=http)
        self.assertEqual(self.cerrar().status_code, 409)
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save(update_fields=['CDO_BREQUIERE_APERTURA_LOTE'])
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('variante', respuesta.json()['message'])
        self._sin_confirmacion()
        self.client_sap.post_json.assert_called_once()
