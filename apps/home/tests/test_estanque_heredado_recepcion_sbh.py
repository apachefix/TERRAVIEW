import json
from pathlib import Path
from unittest.mock import patch

from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase

from apps.home import views
from apps.home.models import CITACION, DATO_OPERACION, ESTANQUE_RESERVA, OPERACION_PLANTA_LOG, SYSLOGGER
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture
from apps.integrations.sap_b1.sap_recepcion import get_plant_destination_from_citation


class EstanqueHeredadoRecepcionSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__(cls)

    request = fixture.TransferenciaSbhPesoRevisionTests.request
    aprobar = fixture.TransferenciaSbhPesoRevisionTests.aprobar

    def setUp(self):
        maestro = patch('apps.home.sap_di_api.consultar_destinos_activos_sbh', return_value=[
            {'WhsCode': codigo, 'WhsName': 'Estanque QA', 'Inactive': 'N'}
            for codigo in ['TK03', 'TK08']
        ])
        maestro.start()
        self.addCleanup(maestro.stop)
        red = patch('requests.sessions.Session.request', side_effect=AssertionError('No se permiten llamadas SAP reales'))
        red.start()
        self.addCleanup(red.stop)
        self.assertEqual(self.aprobar().status_code, 200)

    def datos(self, estanque='TK08'):
        return {'estanque': estanque, 'almacen': 'SBH', 'documentos_revisados': '1'}

    def invocar(self, endpoint, datos=None):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return endpoint(self.request(self.cd, data=datos or self.datos()), self.citacion.pk)

    def test_get_reconoce_heredado_sin_escrituras_ni_reserva(self):
        antes = (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                 ESTANQUE_RESERVA.objects.count())
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, 'get'), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertEqual(payload['estanque_destino'], 'TK08')
        self.assertTrue(payload['estanque_persistido_valido'])
        self.assertEqual(antes, (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                                ESTANQUE_RESERVA.objects.count()))

    def test_guardar_mismo_valor_no_edita_ni_reserva(self):
        antes = (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                 SYSLOGGER.objects.count(), ESTANQUE_RESERVA.objects.count())
        response = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('No se realizaron cambios', json.loads(response.content)['message'])
        self.assertEqual(antes, (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                                SYSLOGGER.objects.count(), ESTANQUE_RESERVA.objects.count()))
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.US_NID_id, self.ar.pk)

    def test_draft_acepta_heredado_sin_eta3_y_usa_destino_del_builder(self):
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap',
                          return_value={'success': True}) as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR)
        self.assertEqual(response.status_code, 200, response.content)
        enviar.assert_called_once()
        self.assertEqual(get_plant_destination_from_citation(enviar.call_args.args[0]), 'TK08')
        self.assertFalse(ESTANQUE_RESERVA.objects.exists())
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))

    def test_avanza_con_heredado_y_draft_existente(self):
        with patch.object(views, 'estado_sap_recepcion_para_citacion',
                          return_value={'sent': True, 'docentry': 123}):
            response = self.invocar(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[3])

    def test_cambio_no_guardado_rechazado_en_ambos_endpoints(self):
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap') as enviar:
            for endpoint in (views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR,
                             views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA):
                with self.subTest(endpoint=endpoint.__name__):
                    response = self.invocar(endpoint, self.datos('TK03'))
                    self.assertEqual(response.status_code, 409, response.content)
                    self.assertIn('modificado', json.loads(response.content)['message'])
            enviar.assert_not_called()
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK08')
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])

    def test_cambio_guardado_permite_continuar(self):
        response = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE, self.datos('TK03'))
        self.assertEqual(response.status_code, 200, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK03')
        self.assertEqual(views.obtener_dato_estanque_operacional(self.citacion).DO_CVALOR, 'TK03')
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap',
                          return_value={'success': True}) as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR, self.datos('TK03'))
        self.assertEqual(response.status_code, 200, response.content)
        enviar.assert_called_once()

    def test_reserva_propia_se_reutiliza_sin_actualizar(self):
        reserva, _ = views.reservar_estanque_citacion(self.citacion, 'SBH', 'TK08', self.ar)
        fecha = reserva.ER_FFECHA_ASIGNACION
        with patch.object(views, 'estado_sap_recepcion_para_citacion',
                          return_value={'sent': True, 'docentry': 123}):
            response = self.invocar(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        reserva.refresh_from_db()
        self.assertEqual(ESTANQUE_RESERVA.objects.count(), 1)
        self.assertEqual(reserva.ER_FFECHA_ASIGNACION, fecha)
        self.assertEqual(reserva.US_NID_id, self.ar.pk)

    def reserva_ajena(self, estanque='TK08'):
        reserva, _ = views.reservar_estanque_citacion(self.citacion, 'SBH', estanque, self.ar)
        otra = CITACION.objects.get(pk=self.citacion.pk)
        otra.pk = None
        otra.CI_NCUPO = 2
        otra.save()
        ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).update(CI_NID=otra)
        reserva.refresh_from_db()
        return reserva, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get()

    def test_conflicto_reserva_informa_y_permite_draft_sin_robar_reserva(self):
        reserva, antes = self.reserva_ajena()
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap',
                          return_value={'success': True}) as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['advertencia_reserva_estanque']['citacion_id'], reserva.CI_NID_id)
        enviar.assert_called_once()
        self.assertEqual(get_plant_destination_from_citation(enviar.call_args.args[0]), 'TK08')
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_heredado_ocupado_visible_valido_y_seleccionable_sin_sincronizar_reservas(self):
        reserva, antes = self.reserva_ajena()
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'sincronizar_liberacion_estanques_pesaje_salida',
        ) as sincronizar:
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, 'get'), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        datos = json.loads(response.content)
        self.assertTrue(datos['estanque_persistido_valido'])
        self.assertEqual(datos['estanque_persistido_error'], '')
        self.assertIn('Puede continuar', datos['advertencia_reserva_estanque']['mensaje'])
        opcion = next(o for o in datos['opciones_estanque'] if o['valor'] == 'TK08')
        self.assertTrue(opcion['ocupado'])
        self.assertTrue(opcion['seleccionado'])
        self.assertTrue(opcion['disponible'])
        sincronizar.assert_not_called()
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_guardar_heredado_ocupado_es_noop_con_advertencia(self):
        reserva, antes = self.reserva_ajena()
        logs = OPERACION_PLANTA_LOG.objects.count()
        response = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['advertencia_reserva_estanque']['reserva_id'], reserva.pk)
        self.assertEqual(logs, OPERACION_PLANTA_LOG.objects.count())
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_avanzar_con_ocupacion_concurrente_no_bloquea_ni_sobrescribe(self):
        reserva, antes = self.reserva_ajena()
        with patch.object(views, 'estado_sap_recepcion_para_citacion',
                          return_value={'sent': True, 'docentry': 123}):
            response = self.invocar(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[3])
        self.assertEqual(json.loads(response.content)['advertencia_reserva_estanque']['reserva_id'], reserva.pk)
        self.assertEqual(ESTANQUE_RESERVA.objects.count(), 1)
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_cambiar_a_estanque_ocupado_persiste_y_audita_sin_tocar_reserva_ajena(self):
        reserva, antes = self.reserva_ajena('TK03')
        response = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE, self.datos('TK03'))
        self.assertEqual(response.status_code, 200, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK03')
        self.assertEqual(views.obtener_dato_estanque_operacional(self.citacion).DO_CVALOR, 'TK03')
        auditoria = OPERACION_PLANTA_LOG.objects.get(CI_NID=self.citacion, OPL_CPASO='EDITA_DATOS_RECEPCION')
        self.assertEqual(auditoria.US_NID_id, self.cd.pk)
        self.assertIsNotNone(auditoria.OPL_FFECHAREGISTRO)
        self.assertEqual(json.loads(auditoria.OPL_COBSERVACION)['advertencia_ocupacion']['reserva_id'], reserva.pk)
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap',
                          return_value={'success': True}) as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR, self.datos('TK03'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(get_plant_destination_from_citation(enviar.call_args.args[0]), 'TK03')
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_codigo_invalido_sigue_rechazado_aunque_haya_reserva(self):
        reserva, antes = self.reserva_ajena()
        response = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE, self.datos('TK99'))
        self.assertEqual(response.status_code, 400, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK08')
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_reserva_creada_concurrentemente_es_advertencia_no_integrity_error(self):
        reserva, antes = self.reserva_ajena()
        with patch.object(views, 'obtener_reserva_estanque_ocupada', side_effect=[None, reserva]), patch.object(
            ESTANQUE_RESERVA.objects, 'create', side_effect=IntegrityError('unique_estanque_ocupado_empresa_almacen'),
        ):
            propia, ocupada = views.reservar_estanque_citacion(self.citacion, 'SBH', 'TK08', self.cd)
        self.assertIsNone(propia)
        self.assertEqual(ocupada.pk, reserva.pk)
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())

    def test_otro_error_integridad_no_se_oculta_como_advertencia(self):
        with patch.object(ESTANQUE_RESERVA.objects, 'create', side_effect=IntegrityError('otra restricción')):
            with self.assertRaises(IntegrityError):
                views.reservar_estanque_citacion(self.citacion, 'SBH', 'TK08', self.cd)

    def test_sin_estanque_persistido_bloquea(self):
        self.detalle.CDO_CESTANQUE_DESTINO = ''
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap') as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR)
        self.assertEqual(response.status_code, 409, response.content)
        enviar.assert_not_called()

    def test_confirmacion_documental_sigue_siendo_necesaria(self):
        datos = self.datos()
        datos['documentos_revisados'] = ''
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap') as enviar:
            response = self.invocar(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR, datos)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('documentos', json.loads(response.content)['message'])
        enviar.assert_not_called()

    def test_estanque_sbh_heredado_sigue_confirmado_despues_de_enviar(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion.SC_NID.refresh_from_db()
        self.assertEqual(views._obtener_estanque_confirmado_recepcion_estanque_sbh(self.citacion), '')
        with patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6618, 'LineNum': 3, 'ItemCode': '800099', 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': '100', 'unitMsr': 'MT',
        }):
            respuesta = self.invocar(views.PLANIFICACION_CITACION_ESTANQUE)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertTrue(json.loads(respuesta.content)['estanque_confirmado'])
            self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))
            response = self.invocar(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(views._obtener_estanque_confirmado_recepcion_estanque_sbh(self.citacion), 'TK08')
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))


class EstanqueHeredadoRecepcionSbhTemplateTests(SimpleTestCase):
    def test_ocupacion_muestra_alerta_amarilla_sin_afectar_elegibilidad(self):
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        self.assertIn('id="estanque_advertencia_ocupacion" class="alert alert-warning', source)
        self.assertIn('Puede continuar bajo responsabilidad operacional.', source)
        self.assertIn('if (ocupado && !estanqueCamionPersistido)', source)
        comparacion = source.split('function coincideEstanqueRecepcionPersistido()', 1)[1].split('function ', 1)[0]
        self.assertNotIn('ocupado', comparacion)

    def test_compara_valores_y_recalcula_al_revertir_un_cambio(self):
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        comparacion = source.split('function coincideEstanqueRecepcionPersistido()', 1)[1].split('function ', 1)[0]
        self.assertIn("$('#estanque_operacional').val()) === estanqueCamionPersistido.estanque", comparacion)
        self.assertIn('almacen === estanqueCamionPersistido.almacen', comparacion)
        handler = source.split(".on('input.recepcion-peso change.recepcion-estanque'", 1)[1].split('    $(document)', 1)[0]
        self.assertIn('actualizarContinuacionEstanqueRecepcion();', handler)
        self.assertIn('Estanque confirmado desde planificación.', source)

    def test_post_continuacion_envia_destino_y_confirmacion_sin_guardarlo(self):
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        for nombre in ('crearBorradorSapRecepcion', 'enviarEstanqueSiguienteEtapa'):
            bloque = source.split(f'function {nombre}()', 1)[1].split('\n    function ', 1)[0]
            self.assertIn('!coincideEstanqueRecepcionPersistido()', bloque)
            self.assertIn("estanque: $('#estanque_operacional').val()", bloque)
            self.assertIn('documentos_revisados:', bloque)
