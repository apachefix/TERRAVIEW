"""Cierre #40146 con datos sintéticos, PDF local y SAP exclusivamente simulado."""
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from django.urls import reverse

from apps.home import views
from apps.home.models import INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, USERS_EMPRESA, SYSLOGGER
from apps.home.services import ingreso_sap_sbh as s, sbh_transporte
from apps.home.tests import test_sbh_cierre_sin_sui as fixtures
from apps.home.tests.test_ticket_pesaje_empresas import escribir_ticket


VALIDAR_TICKET = views._ticket_pesaje_obligatorio_guardado
PASO_ACTIVO = views.obtener_paso_activo_operacion
PERMISO_PASO = views.usuario_puede_paso_operacion
TRANSPORTE = 'TRANSPORTE LUIS RODRIGO'


class Cierre40146ConciliacionTests(TransactionTestCase):
    citacion_id = 40146
    borrador_id = 3593
    borrador_num = 13211
    guia = '60178'
    destino = 'TK01'
    muestreo_patio = False
    sui = ''
    peso_ticket_kg = 23210

    crear_citacion = fixtures.CierrePatioSinSuiTests.crear_citacion
    camion = fixtures.CierrePatioSinSuiTests.camion
    etapa = fixtures.CierrePatioSinSuiTests.etapa
    derivar = fixtures.CierrePatioSinSuiTests.derivar
    _parchear = fixtures.CierrePatioSinSuiTests._parchear
    _sin_confirmacion = fixtures.CierrePatioSinSuiTests._sin_confirmacion
    _convertir = fixtures.CierrePatioSinSuiTests._convertir
    _salidas = fixtures.CierrePatioSinSuiTests._salidas
    cerrar = fixtures.CierrePatioSinSuiTests.cerrar
    _confirmado = fixtures.CierrePatioSinSuiTests._confirmado

    def setUp(self):
        fixtures.CierrePatioSinSuiTests.setUp(self)
        self.detalle.CDO_CCODIGO_SAP = '800049'
        self.detalle.CDO_CPEDIDO_SAP = '8122'
        self.detalle.CDO_CSAP_OPOR_ID = '8122'
        self.detalle.save(update_fields=['CDO_CCODIGO_SAP', 'CDO_CPEDIDO_SAP', 'CDO_CSAP_OPOR_ID'])
        self.linea_pedido['ItemCode'] = '800049'
        self.truck.CPA_CPATENTE = 'BPGL45'
        self.nombre_historico = TRANSPORTE + ' ' + 'X' * (50 - len(TRANSPORTE))
        self.assertEqual(len(self.nombre_historico), 51)
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = self.nombre_historico
        self.truck.save(update_fields=['CPA_CPATENTE', 'CPA_CTRANSPORTISTA_DECLARADO'])
        views.guardar_dato_operacion_codigo(self.citacion, s.sap.CAMPO_PESO_INFORMADO_GUIA, '23260', self.actor)
        self.original.update(sbh_transporte.cabecera(self.citacion), CardCode='TEST', FolioPrefixString='GD', FolioNumber=60178)
        self.original['DocumentLines'][0].update(ItemCode='800049', BaseEntry=8122, Quantity=23.26)
        self.borrador = copy.deepcopy(self.original)
        INGRESO_SAP_SBH.objects.filter(pk=self.registro.pk).update(id=24)
        self.registro = INGRESO_SAP_SBH.objects.get(pk=24)
        self.registro.preparacion['borrador_payload'] = copy.deepcopy(self.original)
        self.registro.save(update_fields=['preparacion'])

        zona = ZoneInfo('America/Santiago')
        entrada = datetime(2026, 12, 21, 17, 57, tzinfo=zona)
        salida = datetime(2026, 12, 21, 23, 34, tzinfo=zona)
        cierre = salida + timedelta(minutes=1, seconds=41)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        carpeta = Path(temp.name) / 'citacion_40146'
        carpeta.mkdir()
        patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', temp.name).start()
        patch.object(views, '_ticket_pesaje_obligatorio_guardado', new=VALIDAR_TICKET).start()
        patch.object(views, '_permitir_tickets_historicos', return_value=False).start()
        patch.object(views, '_qa_sbh_tickets_sin_ventana', return_value=False).start()
        patch.object(views.timezone, 'now', return_value=salida + timedelta(hours=10)).start()
        for tipo, paso, fecha, peso in (('ENT', 'Pesaje Entrada', entrada, 41310),
                                       ('SAL', 'Pesaje Salida', salida, 23210)):
            archivo = escribir_ticket(carpeta, tipo, 'BPGL45', fecha, '356018', peso_neto='23.210')
            views.guardar_dato_operacion_codigo(self.citacion, views._codigo_campo_ticket_pesaje(tipo), json.dumps({
                'folio': '356018', 'tipo_ticket': tipo, 'paso_operacion': paso, 'citacion_id': self.citacion_id,
                'patente': 'BPGL45', 'patente_pdf': 'BPGL45', 'peso_neto': peso,
                'fecha_hora_ticket': fecha.replace(tzinfo=None).isoformat(), 'timestamp_origen': 'PDF',
                'ruta_real_pdf': str(archivo), 'nombre_archivo_pdf': archivo.name,
            }), self.actor)
        for paso, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if paso == views.PASO_AUTORIZAR_SALIDA:
                break
            OPERACION_PLANTA_LOG.objects.get_or_create(CI_NID=self.citacion, OPL_CPASO=paso, defaults={
                'EP_NID_id': 2, 'PL_NID': self.plan, 'US_NID': self.actor,
                'OPL_CESTADO': OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                'OPL_FFECHAREGISTRO': cierre,
            })
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Pesaje Salida').update(OPL_FFECHAREGISTRO=cierre)
        OPERACION_PLANTA_LOG.objects.get_or_create(CI_NID=self.citacion, OPL_CPASO='Habilitar Operacion Planta', defaults={
            'EP_NID_id': 2, 'PL_NID': self.plan, 'US_NID': self.actor,
            'OPL_CESTADO': OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        })
        SYSLOGGER.objects.get_or_create(EP_NID_id=2, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.citacion_id),
                                       defaults={'US_NID': self.actor})
        self.assertFalse(VALIDAR_TICKET(self.citacion, 'Pesaje Salida'))
        self.assertTrue(VALIDAR_TICKET(self.citacion, 'Pesaje Salida', validar_en_cierre=True))
        self.assertEqual(s.peso_efectivo_kg(self.citacion), 23210)

        # Reconstruimos el snapshot histórico del intento, antes de la correcci?n del viaje.
        historico = s.construir(self.citacion, final=True, requiere_apertura=False)
        historico.pop('Reference2', None)
        historico['Comments'] = f'TerraView SBH ingreso {self.registro.clave}'
        linea = historico['DocumentLines'][0]
        self.registro.preparacion['lote_automatico_cierre'] = {
            'identidad': s._identidad_lote_automatico(self.registro, linea),
            'batch_number': linea['BatchNumbers'][0]['BatchNumber'],
            'batch_numbers': copy.deepcopy(linea['BatchNumbers']), 'cantidad': str(linea['Quantity']),
        }
        self.evento_original = {'fase': 'conciliacion', 'resultado': 'INCIERTO', 'error': 'U_NXNombreTransporte',
                               'payload': copy.deepcopy(historico), 'borrador_docentry': 3593, 'uuid': str(self.registro.clave)}
        self.registro.preparacion.update(borrador_estado='INCIERTO', historial_cierre=[self.evento_original])
        self.registro.payload = historico
        self.registro.estado = 'INCIERTO'
        self.registro.error = 'Los datos de transporte difieren del borrador confirmado: U_NXNombreTransporte.'
        self.registro.save()
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = TRANSPORTE
        self.truck.save(update_fields=['CPA_CTRANSPORTISTA_DECLARADO'])
        self.borrador['U_NXNombreTransporte'] = TRANSPORTE
        self.assertEqual(sbh_transporte.cabecera(self.citacion)['U_NXNombreTransporte'], TRANSPORTE)
        self.admin = get_user_model().objects.create_superuser('qa_conciliacion_admin', 'qa@example.invalid', 'qa')
        USERS_EMPRESA.objects.create(US_NID=self.admin, EP_NID_id=2)
        self.client.force_login(self.actor)

    def _hana(self, sql, params, **kwargs):
        if '"POR1"' in sql:
            return [{'ItemCode': '800049', 'OpenQty': 50, 'unitMsr': 'MT'}]
        if '"OPDN"' in sql and self.documento is None:
            return []
        if '"DRF16"' in sql:
            return [dict(DistNumber=b['BatchNumber'], DocEntry=3593, DocStatus='O', BaseEntry=8122,
                         BaseLine=0, WhsCode=self.destino)
                    for b in self.borrador['DocumentLines'][0].get('BatchNumbers', [])]
        return fixtures.CierrePatioSinSuiTests._hana(self, sql, params, **kwargs)

    def _leer_sap(self, path, *args):
        if path == "Items('800049')":
            return {'ItemCode': '800049', 'ManageBatchNumbers': 'tYES', 'SRIAndBatchManageMethod': 'bomm_OnEveryTransaction'}
        if path == 'PurchaseOrders(8122)':
            return {'CardCode': 'TEST', 'DocCurrency': 'USD', 'DocumentLines': [copy.deepcopy(self.linea_pedido)]}
        if path == 'Drafts(3593)':
            return dict(DocEntry=3593, DocNum=self.borrador_num, DocumentStatus='bost_Open',
                        DocObjectCode='oPurchaseDeliveryNotes', **copy.deepcopy(self.borrador))
        return fixtures.CierrePatioSinSuiTests._leer_sap(self, path, *args)

    def _materializar(self):
        self.documento = copy.deepcopy(self.registro.payload)
        self.documento['DocEntry'] = 90001
        self.documento['DocNum'] = 90002
        self.documento['DocumentLines'][0]['LineTotal'] = 23.21
        self.visible = True

    def test_ingreso_existente_concilia_docentry_sin_patch_ni_conversion(self):
        # Simula la respuesta perdida tras un envio con el nombre del viaje ya corregido.
        self.registro.payload['U_NXNombreTransporte'] = TRANSPORTE
        self.registro.save(update_fields=['payload'])
        self._materializar()
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.assertIn("Comments eq 'TerraView SBH ingreso ", next(
            llamada.args[0] for llamada in self.client_sap.get_json.call_args_list
            if llamada.args[0].startswith('PurchaseDeliveryNotes?')))
        self.assertEqual(self.registro.pk, 24)
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 3593)
        self.assertEqual(self.registro.preparacion['historial_cierre'][0], self.evento_original)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_ingreso_existente_con_nombre_distinto_conserva_docentry_y_bloquea(self):
        self._materializar()
        self.documento['U_NXNombreTransporte'] = TRANSPORTE
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.docentry, 90001)
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.assertIn('U_NXNombreTransporte', self.registro.error)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_reintento_controlado_mismo_intento_y_borrador_con_declarante_vigente(self):
        self.assertEqual(self.cerrar().status_code, 409)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
        with self.assertRaises(PermissionError):
            s.habilitar_reintento_cierre_conciliado(self.citacion, self.actor, 'QA sin permiso')
        habilitado = s.habilitar_reintento_cierre_conciliado(self.citacion, self.admin, 'QA: borrador abierto, sin OPDN')
        self.assertEqual(habilitado, {'intento_id': 24, 'borrador_docentry': 3593, 'estado': 'ERROR'})
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.preparacion['historial_cierre'][0], self.evento_original)
        auditoria = self.registro.preparacion['historial_cierre'][-1]
        self.assertEqual(auditoria['usuario_id'], self.admin.pk)
        self.assertEqual(auditoria['resultado'], 'REINTENTO_HABILITADO')
        self.assertEqual(auditoria['evidencia']['transportista_verificado'], TRANSPORTE)
        self.assertEqual(auditoria['payload']['U_NXNombreTransporte'], self.nombre_historico)
        self.client_sap.post_json.assert_not_called()
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        self.assertIn("Comments eq 'TerraView SBH ingreso ", next(
            llamada.args[0] for llamada in self.client_sap.get_json.call_args_list
            if llamada.args[0].startswith('PurchaseDeliveryNotes?')))
        self.assertEqual(self.registro.pk, 24)
        self.assertEqual(self.registro.preparacion['borrador_estado'], 'CONFIRMADO')
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 3593)
        self.assertEqual(self.registro.preparacion['borrador_payload']['DocumentLines'][0]['Quantity'], 23.26)
        endpoint, payload = self.client_sap.patch_json.call_args.args[:2]
        self.assertEqual(endpoint, 'Drafts(3593)')
        self.assertEqual(payload['U_NXNombreTransporte'], TRANSPORTE)
        self.assertEqual(payload['DocumentLines'][0]['Quantity'], 23.21)
        self.assertEqual(payload['DocumentLines'][0]['BatchNumbers'][0]['Quantity'], 23.21)
        self.assertEqual(payload['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'],
                         self.evento_original['payload']['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'])
        self.assertEqual(payload['DocumentLines'][0]['BaseEntry'], 8122)
        self.assertEqual(payload['DocumentLines'][0]['WarehouseCode'], 'TK01')
        self.assertEqual(payload['FolioNumber'], 60178)
        self.assertNotIn('Comments', payload)
        self.assertEqual(payload['Reference2'], f'TV{self.citacion.pk}')
        self.assertIn('Comments', self.evento_original['payload'])
        self.assertEqual(self.registro.preparacion['historial_cierre'][0], self.evento_original)
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_draft.assert_not_called()
        self.assertEqual(self.cerrar().status_code, 200)
        self.client_sap.post_json.assert_called_once()
        # Verificar la etapa real y los permisos de Portería despu?s del cierre SAP.
        with patch.object(views, 'obtener_paso_activo_operacion', new=PASO_ACTIVO), \
             patch.object(views, 'usuario_puede_paso_operacion', new=PERMISO_PASO), \
             patch.object(views, '_estado_timbrado_documentos_terramar', return_value={
                 'completo': True, 'obligatorios_pendientes': [], 'documentos': [], 'metadata': {},
             }):
            self.citacion.refresh_from_db()
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CONFIRMAR_SALIDA)
            self.client.force_login(self.usuarios['GUARDIA_PORTERIA'])
            pantalla = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion_id]), {'_empresa_id': 2})
            self.assertEqual(pantalla.status_code, 200, pantalla.content)
            paso = next(p for p in pantalla.context['pasos'] if p['nombre'] == views.PASO_CONFIRMAR_SALIDA)
            self.assertTrue(paso['activo'])
            self.assertTrue(paso['puede_editar'])
            self.assertContains(pantalla, 'class="op-confirmar-salida-form"')

    def test_habilitacion_rechaza_borrador_cerrado_o_consulta_fallida(self):
        def leer_cerrado(path, *args):
            documento = self._leer_sap(path, *args)
            if path == 'Drafts(3593)':
                documento['DocumentStatus'] = 'bost_Close'
            return documento
        self.client_sap.get_json.side_effect = leer_cerrado
        with self.assertRaisesRegex(ValueError, 'no esta abierto'):
            s.habilitar_reintento_cierre_conciliado(self.citacion, self.admin, 'QA borrador cerrado')
        self.client_sap.get_json.side_effect = self._leer_sap
        with patch('apps.home.sap_di_api._rows', side_effect=RuntimeError('Consulta HANA no disponible')):
            with self.assertRaisesRegex(RuntimeError, 'Consulta HANA no disponible'):
                s.habilitar_reintento_cierre_conciliado(self.citacion, self.admin, 'QA consulta fallida')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.assertEqual(self.registro.preparacion['historial_cierre'], [self.evento_original])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_habilitacion_rechaza_ingreso_ya_encontrado(self):
        self._materializar()
        with self.assertRaisesRegex(ValueError, 'Existe un ingreso SAP'):
            s.habilitar_reintento_cierre_conciliado(self.citacion, self.admin, 'QA ingreso localizado')
        self.visible = False
        with self.assertRaisesRegex(ValueError, 'Existe un ingreso vinculado al borrador'):
            s.habilitar_reintento_cierre_conciliado(self.citacion, self.admin, 'QA ingreso por draftKey')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.estado, 'INCIERTO')
        self.assertEqual(self.registro.preparacion['historial_cierre'], [self.evento_original])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
