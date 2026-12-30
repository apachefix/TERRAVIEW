import copy
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, TransactionTestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import ETAPA_LOG, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, RESULTADO_CALIDAD_OPERACION
from apps.home.services import calidad_service as calidad, ingreso_sap_sbh as ingreso
from apps.home.tests import test_ingreso_sap_sbh as fixtures
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte

ESTADO_BORRADOR = ingreso.sap.get_goods_receipt_draft_guide_status


class BorradorCalidadPlantaTests(TransactionTestCase):
    crear_citacion = fixtures.IngresoSbhTests.crear_citacion
    camion = fixtures.IngresoSbhTests.camion
    etapa = fixtures.IngresoSbhTests.etapa
    derivar = fixtures.IngresoSbhTests.derivar

    def setUp(self):
        maestro = patch('apps.home.sap_di_api.consultar_destinos_activos_sbh', return_value=[
            {'WhsCode': codigo, 'WhsName': 'Estanque QA', 'Inactive': 'N'}
            for codigo in ['TK18']
        ])
        maestro.start()
        self.addCleanup(maestro.stop)
        fixtures.IngresoSbhTests.setUp(self)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        ETAPA_LOG.objects.filter(CI_NID=self.citacion, EL_FFECHAFIN__isnull=True).update(EL_FFECHAFIN=timezone.now())
        self.etapa(3)
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '20500', self.actor)
        self.client_sap.post_draft.return_value = {'data': {'DocEntry': 700, 'DocNum': 701}}
        self.client_sap.get_json.side_effect = self.leer_sap
        self.builder = patch.object(ingreso.sap, 'build_goods_receipt_draft_preview', side_effect=self.preview).start()
        patch.object(ingreso.apertura, 'requisito', return_value=False).start()
        patch.object(ingreso, 'preview_habilitado', return_value=False).start()

    def preview(self, citacion, **kwargs):
        self.assertEqual(kwargs['origen_cantidad'], ingreso.sap.ORIGEN_CANTIDAD_PESO_GUIA)
        self.assertNotIn('cantidad_informada', kwargs)
        payload = copy.deepcopy(self.payload)
        peso = views.obtener_peso_informado_guia(citacion)
        payload['DocumentLines'][0]['Quantity'] = float(Decimal(peso) / 1000)
        return {'payload': payload, 'errors': []}

    def leer_sap(self, path, *args):
        if path.startswith('Warehouses('):
            return {'WarehouseCode': 'TK18', 'Inactive': 'tNO'}
        if '?' in path:
            return {'value': []}
        payload = self.client_sap.post_draft.call_args.args[0]
        return dict(DocEntry=700, DocNum=701, **copy.deepcopy(payload))

    def confirmar(self):
        request = RequestFactory().post('/', {'estanque': 'TK18', 'documentos_revisados': '1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'requiere_ruta_transportista_revision', return_value=False,
        ):
            response = views.PLANIFICACION_CITACION_ESTANQUE(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(ingreso.presentacion(self.citacion)['confirmado_estanque'])

    def decidir(self, resultado='APROBADO'):
        request = RequestFactory().post('/', {'resultado_calidad': resultado, 'comentario': 'Decision de prueba'})
        request.user = self.calidad
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'citacion_habilitada_operacion', return_value=True,
        ), patch.object(views, 'obtener_paso_activo_operacion', return_value=('Analisis y calidad', [], set())):
            return views.ajax_operacion_planta_registrar_resultado_calidad(request, self.citacion.pk)

    def test_estanque_confirmado_pendiente_avanza_sin_crear_borrador(self):
        self.confirmar()
        request = RequestFactory().post('/', {'estanque': 'TK18', 'documentos_revisados': '1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'obtener_guardias_relacionados_citacion', return_value=[],
        ):
            response = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.client_sap.post_draft.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'Calidad debe aprobar'):
            ingreso.generar_borrador(self.citacion, self.cd, 'token-no-autorizado')
        self.assertNotIn('borrador_docentry', INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion)

    def test_inicio_de_analisis_y_toma_de_muestra_no_crean_borrador(self):
        self.confirmar()
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan,
            US_NID=self.calidad, OPL_CPASO='Toma de muestra', OPL_CESTADO='COMPLETADO')
        calidad.asegurar_calidad_iniciada(self.citacion, self.calidad)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'PENDIENTE')
        self.client_sap.post_draft.assert_not_called()
        self.assertTrue(ingreso.generar_borrador_por_calidad(self.citacion, self.calidad)['skipped'])

    def test_analisis_rechazado_no_crea_borrador(self):
        self.confirmar()
        response = self.decidir('RECHAZADO')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'RECHAZADO')
        self.client_sap.post_draft.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'Calidad debe aprobar'):
            ingreso.generar_borrador(self.citacion, self.cd, 'token')

    def test_aprobado_crea_un_borrador_con_peso_original_y_vinculo_de_cierre(self):
        self.confirmar()
        def post_tras_commit(payload):
            self.assertFalse(ingreso.connection.in_atomic_block)
            self.assertTrue(ingreso.confirmacion_documental_vigente(self.citacion))
            self.assertTrue(ingreso.calidad_planta_aprobada(self.citacion))
            return {'data': {'DocEntry': 700, 'DocNum': 701}}
        self.client_sap.post_draft.side_effect = post_tras_commit
        response = self.decidir()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'APROBADO')
        self.client_sap.post_draft.assert_called_once()
        payload = self.client_sap.post_draft.call_args.args[0]
        self.assertEqual(payload['DocumentLines'][0]['Quantity'], 20.5)
        self.assertNotIn('BatchNumbers', payload['DocumentLines'][0])
        r = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(r.preparacion['borrador_docentry'], 700)
        self.assertEqual(r.preparacion['borrador_payload'], payload)
        self.assertEqual(ESTADO_BORRADOR(self.citacion)['docentry'], 700)
        self.assertEqual(ingreso._payload_creacion_borrador(self.citacion, r), payload)
        self.assertIsNone(r.docentry)
        self.client_sap.post_json.assert_not_called()
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_nombre_no_guardado_post_calidad_impide_preparar_descarga(self):
        self.payload.update(U_NXRutTransporte='76000000-0', U_NXNombreTransporte='TRANSPORTES DEL SUR LIMITADA QA',
                            U_NXRutChofer='12345678-5', U_NXNombreChofer='Conductor QA',
                            U_NXTelefonoChofer='+56912345678', U_NXPatente='QA1234')
        self.confirmar()

        def leer_con_nombre_vacio(path, *args):
            documento = self.leer_sap(path, *args)
            if path == 'Drafts(700)':
                documento['U_NXNombreTransporte'] = ''
            return documento

        self.client_sap.get_json.side_effect = leer_con_nombre_vacio
        with patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40)):
            respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        mensaje = 'SAP no guardó el nombre del transportista en el borrador. Concilie antes de avanzar'
        self.assertEqual(json.loads(respuesta.content)['advertencia_borrador'], mensaje)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'APROBADO')
        estado = ESTADO_BORRADOR(self.citacion)
        self.assertFalse(estado['sent'])
        self.assertEqual(estado['docentry'], 700)
        self.assertEqual(estado['sap_error_message'], mensaje)
        request = RequestFactory().post('/', {'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'citacion_habilitada_operacion', return_value=True), \
             patch.object(views, '_leer_metadata_resultado_calidad', return_value={'resultado_calidad': 'APROBADO'}), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_RESULTADO_CALIDAD, ['ASISTENTE_C_D'], set())), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True):
            respuesta = views.ajax_operacion_planta_guardar_preparacion_descarga(request, self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['message'], mensaje)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_RESULTADO_CALIDAD).exists())
        self.client_sap.get_json.side_effect = self.leer_sap
        conciliado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(conciliado['success'], conciliado)
        self.assertTrue(ESTADO_BORRADOR(self.citacion)['sent'])
        self.client_sap.post_draft.assert_called_once()
        self.client_sap.post_json.assert_not_called()

    def test_nombre_largo_post_calidad_avisa_sin_bloquear(self):
        self.payload['U_NXNombreTransporte'] = 'T' * 51
        self.confirmar()
        with patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40)):
            respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        estado = ESTADO_BORRADOR(self.citacion)
        self.assertTrue(estado['sent'])
        self.assertEqual(estado['error_transporte'], '')
        self.assertIn('51 a 40 caracteres', estado['aviso_transporte'])
        self.assertEqual(json.loads(respuesta.content)['advertencia_borrador'], estado['aviso_transporte'])
        self.client_sap.post_draft.assert_called_once()
        self.assertEqual(self.client_sap.post_draft.call_args.args[0]['U_NXNombreTransporte'], 'T' * 40)

    def test_saldo_insuficiente_desde_la_guia_crea_un_borrador_por_todo_el_peso(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CSAP_OPOR_ID = '100'
        detalle.CDO_CPEDIDO_SAP = '100'
        detalle.CDO_CCODIGO_SAP = 'QA'
        detalle.save(update_fields=['CDO_CSAP_OPOR_ID', 'CDO_CPEDIDO_SAP', 'CDO_CCODIGO_SAP'])
        linea = dict(DocEntry=100, LineNum=0, ItemCode='QA', unitMsr='MT',
                     OpenQty=Decimal('19'), DocStatus='O', LineStatus='O')
        with patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value=linea):
            self.confirmar()
            self.assertEqual(self.decidir().status_code, 200)
            resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
            self.assertTrue(resultado['success'], resultado)
            self.client_sap.post_draft.assert_called_once()
            linea = self.client_sap.post_draft.call_args.args[0]['DocumentLines'][0]
            self.assertEqual(linea['Quantity'], 20.5)

    def test_aprobacion_repetida_y_reintento_reutilizan_borrador(self):
        self.confirmar()
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(self.decidir().status_code, 409)
        registro, cambiado = calidad.procesar_resultado_calidad(self.citacion, 'APROBADO',
            RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD, usuario=self.calidad,
            responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
        self.assertFalse(cambiado)
        resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(resultado['reused'], resultado)
        self.assertEqual(resultado['status']['docentry'], 700)
        self.client_sap.post_draft.assert_called_once()

    def test_borrador_incierto_historico_recupera_por_uuid(self):
        self.confirmar()
        self.client_sap.post_draft.side_effect = TimeoutError('Perdido')
        self.decidir()
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        payload = registro.preparacion['borrador_payload']
        payload.pop('Reference2')
        payload['Comments'] = f'TerraView SBH borrador {registro.clave}'
        registro.save(update_fields=['preparacion'])
        def leer(path, *args):
            if path.startswith('Drafts?'):
                self.assertIn(f"Comments eq '{payload['Comments']}'", path)
                return {'value': [{'DocEntry': 700}]}
            return dict(payload, DocEntry=700)
        self.client_sap.get_json.side_effect = leer
        resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(resultado['success'], resultado)
        self.assertEqual(resultado['status']['docentry'], 700)
        self.client_sap.post_draft.assert_called_once()

    def test_aprobacion_sin_estanque_no_envia_y_confirmacion_posterior_crea(self):
        self.assertEqual(self.decidir().status_code, 200)
        self.client_sap.post_draft.assert_not_called()
        self.confirmar()
        self.client_sap.post_draft.assert_called_once()

    def test_respuesta_incierta_se_concilia_sin_repetir_post(self):
        self.confirmar()
        self.client_sap.post_draft.side_effect = TimeoutError('Respuesta perdida')
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion['borrador_estado'], 'INCIERTO')
        self.client_sap.post_draft.side_effect = None
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'value': [{'DocEntry': 700, 'DocNum': 701}]} if path.startswith('Drafts?') else self.leer_sap(path, *args))
        resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(resultado['success'], resultado)
        self.client_sap.post_draft.assert_called_once()
        self.assertEqual(ESTADO_BORRADOR(self.citacion)['docentry'], 700)

    def test_calidad_manual_sin_borrador_bloquea_preparar_descarga(self):
        self.confirmar()
        self.builder.side_effect = ValueError('Pedido SAP temporalmente no disponible')
        respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('Pedido SAP temporalmente no disponible', json.loads(respuesta.content)['advertencia_borrador'])
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='CALIDAD_AVANCE_MANUAL').exists())
        self.assertFalse(ESTADO_BORRADOR(self.citacion)['sent'])
        request = RequestFactory().post('/', {'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'citacion_habilitada_operacion', return_value=True), \
             patch.object(views, '_leer_metadata_resultado_calidad', return_value={'resultado_calidad': 'APROBADO'}), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_RESULTADO_CALIDAD, ['ASISTENTE_C_D'], set())), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True), \
             patch.object(views, '_registrar_preparacion_descarga') as preparar_descarga:
            respuesta = views.ajax_operacion_planta_guardar_preparacion_descarga(request, self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        preparar_descarga.assert_not_called()
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_RESULTADO_CALIDAD).exists())
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_CICLO_DESCARGA, [], set())), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True):
            _, error = views._validar_accion_ciclo_descarga(request, self.citacion)
        self.assertEqual(error.status_code, 409)
        self.client_sap.post_draft.assert_not_called()

    def _reintentar_en_cierre(self):
        request = RequestFactory().post('/', {'_empresa_id': '2'})
        request.user = self.cd
        with patch.object(views, 'usuario_es_operacion_planta', return_value=True), \
             patch.object(views, '_obtener_citacion_operacion_planta_ajax', return_value=(self.citacion, None)), \
             patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True), \
             patch.object(views, 'usuario_puede_actualizar_borrador_sap_recepcion', return_value=True), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_AUTORIZAR_SALIDA, ['ASISTENTE RECEPCION'], set())), \
             patch('apps.home.services.saldo_peso_guia.validar', return_value=({}, None)):
            return views.ajax_operacion_planta_reintentar_draft_sap_recepcion(request, self.citacion.pk)

    def _preparar_caso_sin_borrador(self, guia, pedido, peso_salida):
        self.citacion.CI_CTIPODOCUMENTO = 'GD'
        self.citacion.CI_CNUMERODOCUMENTO = guia
        self.citacion.save(update_fields=['CI_CTIPODOCUMENTO', 'CI_CNUMERODOCUMENTO'])
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '22000', self.actor)
        views.guardar_dato_operacion_codigo(self.citacion, views._codigo_campo_ticket_pesaje('SAL'), json.dumps({
            'peso_neto': peso_salida, 'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
            'citacion_id': self.citacion.pk, 'patente': self.truck.CPA_CPATENTE, 'folio': 'QA-SAL',
        }), self.actor)
        self.payload.update(FolioPrefixString='GD', FolioNumber=int(guia))
        self.payload['DocumentLines'][0].update(BaseEntry=pedido, ItemCode='800104', UoMCode='MT')
        ingreso.apertura.requisito.return_value = True
        self.confirmar()
        self.builder.side_effect = ValueError('Fallo de lectura previo al POST')
        self.assertEqual(self.decidir().status_code, 200)
        self.builder.side_effect = self.preview
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.estado, 'NUEVO')
        self.assertIsNone(registro.preparacion.get('borrador_docentry'))
        return registro

    def test_recupera_40185_con_peso_guia_original_y_sin_duplicar(self):
        registro = self._preparar_caso_sin_borrador('60204', 7986, 22050)
        logs = set(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values_list('id', flat=True))
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['docentry'], 700)
        identidad = (registro.pk, registro.clave)
        registro.refresh_from_db()
        self.assertEqual((registro.pk, registro.clave), identidad)
        linea = registro.preparacion['borrador_payload']['DocumentLines'][0]
        self.assertEqual((linea['BaseEntry'], linea['Quantity']), (7986, 22.0))
        self.assertNotIn('BatchNumbers', linea)
        consultas = [c.args[0] for c in self.client_sap.get_json.call_args_list]
        self.assertTrue(any('Drafts?' in q and 'FolioNumber eq 60204' in q for q in consultas))
        self.assertTrue(any('PurchaseDeliveryNotes?' in q and 'FolioNumber eq 60204' in q for q in consultas))
        self.assertEqual(self._reintentar_en_cierre().status_code, 200)
        self.client_sap.post_draft.assert_called_once()
        self.client_sap.post_json.assert_not_called()
        self.assertEqual(set(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values_list('id', flat=True)), logs)
        self.assertEqual(INGRESO_SAP_SBH.objects.filter(CI_NID=self.citacion).count(), 1)
        with patch.object(views, 'usuario_es_asistente_recepcion', return_value=True), \
             patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_AUTORIZAR_SALIDA, [], set())):
            self.assertTrue(ingreso.apertura.puede_editar(self.cd, self.citacion))
            registro.payload = {'DocumentLines': []}
            registro.save(update_fields=['payload'])
            self.assertFalse(ingreso.apertura.puede_editar(self.cd, self.citacion))

    def test_recupera_40188_borrador_existente_por_referencia(self):
        registro = self._preparar_caso_sin_borrador('60201', 7975, 22100)
        esperado = self.preview(self.citacion, origen_cantidad=ingreso.sap.ORIGEN_CANTIDAD_PESO_GUIA)['payload']
        esperado['DocumentLines'][0].pop('BatchNumbers')
        esperado['Reference2'] = f'TV{self.citacion.pk}'
        def leer(path, *args):
            if path.startswith('Drafts?'):
                return {'value': [{'DocEntry': 702, 'DocNum': 703}]}
            if path == 'Drafts(702)':
                return dict(DocEntry=702, DocNum=703, **copy.deepcopy(esperado))
            return self.leer_sap(path, *args)
        self.client_sap.get_json.side_effect = leer
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        registro.refresh_from_db()
        self.assertEqual(registro.preparacion['borrador_docentry'], 702)
        self.assertEqual(registro.preparacion['borrador_payload']['DocumentLines'][0]['Quantity'], 22.0)
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_documento_de_otra_referencia_misma_guia_bloquea_recuperacion(self):
        registro = self._preparar_caso_sin_borrador('60201', 7975, 22100)
        def leer(path, *args):
            if 'FolioNumber eq 60201' in path:
                return {'value': [{'DocEntry': 999}]}
            return self.leer_sap(path, *args)
        self.client_sap.get_json.side_effect = leer
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('Concilie antes de crear otro borrador', json.loads(respuesta.content)['message'])
        registro.refresh_from_db()
        self.assertIsNone(registro.preparacion.get('borrador_docentry'))
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_ingreso_definitivo_de_misma_guia_bloquea_nuevo_borrador(self):
        registro = self._preparar_caso_sin_borrador('60201', 7975, 22100)
        def leer(path, *args):
            if path.startswith('PurchaseDeliveryNotes?'):
                return {'value': [{'DocEntry': 998}]}
            return self.leer_sap(path, *args)
        self.client_sap.get_json.side_effect = leer
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('Concilie antes de crear otro borrador', json.loads(respuesta.content)['message'])
        registro.refresh_from_db()
        self.assertIsNone(registro.preparacion.get('borrador_docentry'))
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_consulta_duplicados_fallida_no_envia_y_reintenta_misma_referencia(self):
        registro = self._preparar_caso_sin_borrador('60201', 7975, 22100)
        def leer(path, *args):
            if path.startswith('PurchaseDeliveryNotes?'):
                raise RuntimeError('Consulta de ingresos no disponible')
            return self.leer_sap(path, *args)
        self.client_sap.get_json.side_effect = leer
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        registro.refresh_from_db()
        self.assertEqual(registro.preparacion['borrador_estado'], 'NUEVO')
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.get_json.side_effect = self.leer_sap
        respuesta = self._reintentar_en_cierre()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        registro.refresh_from_db()
        self.assertNotIn('Comments', registro.preparacion['borrador_payload'])
        self.assertEqual(registro.preparacion['borrador_payload']['Reference2'], f'TV{self.citacion.pk}')
        self.client_sap.post_draft.assert_called_once()

    def test_nacional_conserva_analisis_y_envio_automatico_tras_aprobacion(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CTIPO_RECEPCION = 'NACIONAL'
        detalle.save(update_fields=['CDO_CTIPO_RECEPCION'])
        self.confirmar()
        self.assertTrue(ingreso.requiere_calidad_planta(self.citacion))
        self.assertFalse(ingreso.calidad_opcional(self.citacion))
        self.client_sap.post_draft.assert_not_called()
        respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.client_sap.post_draft.assert_called_once()

    def test_aplicacion_documental_importacion_no_genera_json_en_confirmacion(self):
        from apps.home.services import sbh_ruta_calidad as ruta
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CTIPO_RECEPCION = 'IMPORTACION'
        detalle.save(update_fields=['CDO_CTIPO_RECEPCION'])
        self.citacion.CI_CVARIANTE_SECUENCIA = ruta.IMPORTACION_CALIDAD_OPCIONAL
        self.citacion.save(update_fields=['CI_CVARIANTE_SECUENCIA'])
        self.assertTrue(ruta.calidad_opcional(self.citacion))
        self.confirmar()
        self.assertTrue(ingreso.presentacion(self.citacion)['borrador_manual_resultado'])
        request = RequestFactory().post('/', {'estanque': 'TK18', 'documentos_revisados': '1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'obtener_guardias_relacionados_citacion', return_value=[],
        ):
            avance = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request, self.citacion.pk)
        self.assertEqual(avance.status_code, 200, avance.content)
        self.builder.assert_not_called()
        self.client_sap.post_draft.assert_not_called()
        self.assertFalse(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion.get('payload'))

    def test_alcance_excluye_patio_empresa_uno_y_otras_secuencias(self):
        self.assertTrue(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.CI_BMUESTREO_PATIO = True
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.EP_NID_id = 1
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.EP_NID_id = 2
        self.citacion.SC_NID.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))


class BorradorPlantaModalTests(SimpleTestCase):
    def test_modal_permite_avance_confirmado_sin_ofrecer_creacion_anticipada(self):
        import os
        import re
        import subprocess
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        source = Path(os.environ.get('SBH_BORRADOR_TEMPLATE', root / 'apps/templates/home/PLANIFICACION/pla_listone.html')).read_text(encoding='utf-8')
        nombres = ('validarSaldoPesoGuiaCampo', 'validarSaldoGuiaEstanque', 'renderIngresoPatio')
        funcion = '\n'.join(re.search(rf'    function {nombre}\(.*?\n    \}}', source, re.S).group() for nombre in nombres)
        checks = r"""
function escapeHtml(v){let d=document.createElement('div');d.textContent=String(v??'');return d.innerHTML;}
var estanqueCamionPuedeEditar=true, estanqueCamionPuedeRenovarDocumental=false, ingresoPatioOcupado=false;
var ingresoPatio={aplica:true,borrador_tras_calidad:true,confirmado_estanque:false,confirmacion_documental_vigente:false,preview_enabled:true,estado:'NUEVO'};
let passed=[];
function check(v,m){if(!v)throw Error(m);passed.push(m);}
renderIngresoPatio();
check($('#btn_enviar_estanque').prop('disabled'),'Confirmar es obligatorio');
check(getComputedStyle(document.getElementById('btn_patio_ingreso')).display==='none','No se ofrece generar antes de Calidad');
check(getComputedStyle(document.getElementById('btn_patio_preview')).display==='none','No exige preview para avanzar');
ingresoPatio.confirmado_estanque=true; ingresoPatio.confirmacion_documental_vigente=true;renderIngresoPatio();
check(!$('#btn_enviar_estanque').prop('disabled'),'Confirmado permite avanzar a planta sin borrador');
check($('#ingreso_patio_panel').text().includes('Calidad'),'Explica que espera aprobacion de Calidad');
ingresoPatio.borrador_tras_calidad=false;renderIngresoPatio();
check($('#btn_enviar_estanque').prop('disabled'),'Patio conserva exigencia de borrador');
check(getComputedStyle(document.getElementById('btn_patio_ingreso')).display!=='none','Patio conserva generacion manual');
ingresoPatio.request_json={U_NXNombreTransporte:'T'.repeat(51)};
ingresoPatio.error='No se pudo verificar el límite del nombre del transportista en SAP.';
renderIngresoPatio();
check($('#ingreso_patio_panel').text().includes('JSON del borrador pendiente de envío'),'Metadatos ausentes muestran JSON pendiente');
check(!$('#ingreso_patio_panel').text().includes('Respuesta del Borrador SAP'),'Sin POST no se presenta respuesta SAP');
check($('#btn_enviar_estanque').prop('disabled'),'Sin límite verificado sigue el bloqueo');
ingresoPatio.error='';ingresoPatio.estado='CONFIRMADO';ingresoPatio.docentry=700;
ingresoPatio.aviso_transporte='Para SAP se recortó el nombre del transportista de 51 a 40 caracteres.';
ingresoPatio.request_json.U_NXNombreTransporte='T'.repeat(40);renderIngresoPatio();
check($('#ingreso_patio_panel [role=status]').text().includes('51 a 40 caracteres'),'Recorte visible');
check(!$('#btn_enviar_estanque').prop('disabled'),'Patio con borrador permite avanzar');
document.getElementById('result').textContent=JSON.stringify(passed);
"""
        with tempfile.TemporaryDirectory(prefix='sbh_borrador_calidad_') as directory:
            page = Path(directory) / 'modal.html'
            vendor = (root / 'apps/static/assets/js/vendor-all.min.js').as_uri()
            ids = ['btn_patio_preview', 'btn_patio_ingreso', 'btn_guardar_estanque', 'btn_enviar_estanque']
            page.write_text('<meta charset="utf-8"><div id="ingreso_patio_panel"></div><pre id="result">PENDING</pre>'
                + '<input type="checkbox" checked id="recepcion_documentos_revisados"><select id="estanque_operacional"><option>TK18</option></select>'
                + ''.join('<button id="'+i+'"></button>' for i in ids) + '<script src="'+vendor+'"></script><script>'
                + funcion + '\ntry {' + checks + '}catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}</script>', encoding='utf-8')
            chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
            result = subprocess.run([str(chrome), '--headless=new', '--disable-gpu', '--no-sandbox',
                '--disable-background-networking', '--no-first-run', '--no-default-browser-check',
                '--allow-file-access-from-files', '--user-data-dir='+str(Path(directory)/'profile'),
                '--dump-dom', page.as_uri()], capture_output=True, text=True, encoding='utf-8', timeout=45)
            match = re.search(r'<pre id="result">(.*?)</pre>', result.stdout, re.S)
            self.assertIsNotNone(match, result.stderr)
            self.assertTrue(match.group(1).startswith('['), match.group(1))
            self.assertEqual(len(json.loads(match.group(1))), 12)
