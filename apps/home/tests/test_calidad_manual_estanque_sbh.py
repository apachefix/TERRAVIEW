import json
from datetime import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CITACION, EMPRESA, ETAPA, ETAPA_LOG,
    OPERACION_PLANTA_LOG, PLANIFICACION, RESULTADO_CALIDAD_OPERACION, SECUENCIA,
)
from apps.home.services.calidad_service import (
    PASO_ANALISIS_CALIDAD, asegurar_calidad_iniciada, procesar_resultado_calidad,
    requiere_calidad_manual,
)
from apps.home.services.calidad_integracion_service import procesar_evento_integracion_calidad


class CalidadManualEstanqueSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('calidad_manual_sbh', password='test')
        cls.empresa = EMPRESA.objects.create(
            pk=2, EP_CRAZONSOCIAL='Aceites SBH', EP_CRUT='99-9',
            EP_CBASEDATOS='TEST', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        cls.calendario = CALENDARIO.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, CA_CNOMBRE='Calidad',
            CA_FHORA_APERTURA=time(8), CA_FHORA_CIERRE=time(18),
            CA_NDIA=1, CA_NMES=1, CA_NANO=2026, CA_NCANTIDADCUPOS=20,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_ESTANQUE_SBH', SE_CNOMBRE='RECEPCION ESTANQUE SBH',
            SE_BHABILITADO=True,
        )
        cls.planificacion = PLANIFICACION.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, CAL_NID=cls.calendario,
            PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=20,
        )
        cls.etapa = ETAPA.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, ET_CTIPO='OPERACION',
            ET_CCODIGO='ANALISIS_Y_CALIDAD', ET_CNOMBRE='Analisis y calidad',
            ET_NCANTIDADMAXIMA=20, ET_BHABILITADO=True,
        )

    def setUp(self):
        self.citacion = CITACION.objects.create(
            US_NID=self.user, EP_NID=self.empresa, PL_NID=self.planificacion,
            SC_NID=self.secuencia, CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO='RECEPCION', CI_CESTADO='PENDIENTE',
            CI_CNUMERODOCUMENTO='GUIA-MANUAL',
        )
        ETAPA_LOG.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, SC_NID=self.secuencia,
            ET_NID=self.etapa, US_INICIO_ID=self.user,
            EL_FFECHAINICIO=timezone.now(),
        )
        self.factory = RequestFactory()

    def decidir(self, resultado, comentario='', calidad_permitida=True):
        request = self.factory.post('/calidad/', {
            'resultado_calidad': resultado, 'comentario': comentario,
        })
        request.user = self.user
        with (
            patch.object(views, 'Verificar_empresa', return_value=2),
            patch.object(views, 'usuario_es_operacion_planta', return_value=True),
            patch.object(views, 'citacion_habilitada_operacion', return_value=True),
            patch.object(views, 'obtener_pasos_operacion_citacion', return_value=(
                'RECEPCION_ESTANQUE_SBH', [(PASO_ANALISIS_CALIDAD, ['CALIDAD'])],
            )),
            patch.object(views, 'obtener_paso_activo_operacion', return_value=(
                PASO_ANALISIS_CALIDAD, ['CALIDAD'], set(),
            )),
            patch.object(views, 'usuario_puede_paso_operacion', return_value=calidad_permitida),
        ):
            return views.ajax_operacion_planta_registrar_resultado_calidad(
                request, self.citacion.pk,
            )

    def assert_pendiente(self):
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(
            CI_NID=self.citacion, RCO_CESTADO='APROBADO',
        ).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=PASO_ANALISIS_CALIDAD,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())

    def test_trasvasije_aprueba_manualmente_sin_draft_sap(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_TRASVASIJE'
        self.secuencia.SE_CNOMBRE = 'RECEPCION TRASVASIJE'
        self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])
        with patch.object(views, 'crear_borrador_sap_recepcion_interno') as enviar:
            respuesta = self.decidir('APROBADO', 'Muestra conforme')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        enviar.assert_not_called()
        registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.RCO_CESTADO, 'APROBADO')
        self.assertEqual(registro.RCO_CORIGEN, 'MANUAL_CALIDAD')
        self.assertEqual(registro.RCO_COBSERVACION, 'Muestra conforme')

    def test_todos_los_flujos_con_etapa_analisis_requieren_calidad_manual(self):
        for nombre in (
            'RECEPCION ESTANQUE SBH', 'RECEPCION TRASVASIJE',
            'RECEPCION PATIO LF CON CALIDAD',
            'RECEPCION CONTENEDOR DE PISO A ESTANQUE',
            'RECEPCION ESTANQUES SBH ALMACENAJE',
        ):
            with self.subTest(flujo=nombre):
                self.secuencia.SE_CCODIGO = nombre.replace(' ', '_')
                self.secuencia.SE_CNOMBRE = nombre
                self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])
                self.assertTrue(requiere_calidad_manual(self.citacion))

    def test_cada_flujo_con_analisis_permite_decision_manual_sin_sap(self):
        otros_flujos = (
            'RECEPCION TRASVASIJE',
            'RECEPCION PATIO LF CON CALIDAD',
            'RECEPCION CONTENEDOR DE PISO A ESTANQUE',
            'RECEPCION ESTANQUES SBH ALMACENAJE',
        )
        for indice, nombre in enumerate(otros_flujos):
            with self.subTest(flujo=nombre):
                self.secuencia.SE_CCODIGO = nombre.replace(' ', '_')
                self.secuencia.SE_CNOMBRE = nombre
                self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])
                if indice:
                    self.citacion = CITACION.objects.create(
                        US_NID=self.user, EP_NID=self.empresa,
                        PL_NID=self.planificacion, SC_NID=self.secuencia,
                        CI_FFECHAREGISTRO=timezone.now(), CI_FFECHACITACION=timezone.now(),
                        CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='PENDIENTE',
                        CI_CNUMERODOCUMENTO=f'GUIA-{indice}',
                    )
                    ETAPA_LOG.objects.create(
                        CI_NID=self.citacion, EP_NID=self.empresa, SC_NID=self.secuencia,
                        ET_NID=self.etapa, US_INICIO_ID=self.user,
                        EL_FFECHAINICIO=timezone.now(),
                    )
                with patch.object(views, 'crear_borrador_sap_recepcion_interno') as enviar:
                    respuesta = self.decidir('APROBADO', 'Conforme')
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                enviar.assert_not_called()
                registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
                self.assertEqual(registro.RCO_CORIGEN, 'MANUAL_CALIDAD')
                self.assertEqual(registro.RCO_CESTADO, 'APROBADO')

    def test_bodega_externa_paralela_exige_inicio_y_motivo(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.SE_CNOMBRE = 'RECEPCION BODEGA EXTERNA'
        self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])
        self.assertEqual(self.decidir('APROBADO').status_code, 409)
        asegurar_calidad_iniciada(self.citacion, self.user)
        self.assertEqual(self.decidir('RECHAZADO').status_code, 400)
        with patch.object(views, 'crear_borrador_sap_recepcion_interno') as enviar:
            respuesta = self.decidir('RECHAZADO', 'Fuera de especificacion')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        enviar.assert_not_called()
        registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.RCO_CESTADO, 'RECHAZADO')
        self.assertEqual(registro.RCO_CORIGEN, 'MANUAL_CALIDAD')

    @patch.object(views, 'get_goods_receipt_draft_guide_status', return_value={
        'sent': False, 'docentry': None,
    })
    @patch.object(views, 'crear_borrador_sap_recepcion_interno', return_value={
        'success': False, 'validation_error': True,
        'message': 'No se puede aprobar: falta SUI del ingreso de camion en patio.',
    })
    def test_validacion_documental_muestra_error_funcional_y_no_aprueba(self, enviar, _estado):
        respuesta = self.decidir('APROBADO')
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('falta SUI', json.loads(respuesta.content)['message'])
        self.assert_pendiente()
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='CALIDAD_INTENTO_APROBACION',
        ).exists())
        enviar.assert_called_once()

    @patch.object(views, 'get_goods_receipt_draft_guide_status', return_value={
        'sent': True, 'docentry': 9001, 'docnum': 9002,
    })
    @patch.object(views, 'crear_borrador_sap_recepcion_interno', return_value={'success': True})
    def test_aprobar_envia_sap_antes_de_cerrar_y_no_duplica(self, enviar, estado):
        respuesta = self.decidir('APROBADO', 'Analisis conforme')
        self.assertEqual(respuesta.status_code, 200)
        payload = json.loads(respuesta.content)
        self.assertEqual(payload['message'], 'Calidad aprobada correctamente.')
        self.assertNotIn('draft_sap', payload)
        registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.RCO_CESTADO, 'APROBADO')
        self.assertEqual(registro.RCO_CORIGEN, RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD)
        self.assertEqual(registro.RCO_CRESPONSABLE_SISTEMA, 'MANUAL_CALIDAD')
        self.assertFalse(registro.RCO_BCIERRE_AUTOMATICO)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=PASO_ANALISIS_CALIDAD,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).count(), 1)
        with patch.object(views, 'obtener_boton_operacional_desde_etapa_tecnica', return_value=''):
            siguiente = views.resolver_estado_operacional_visible(
                self.citacion,
                [(PASO_ANALISIS_CALIDAD, ['CALIDAD']), (views.PASO_RESULTADO_CALIDAD, ['CALIDAD'])],
                {PASO_ANALISIS_CALIDAD},
            )
        self.assertEqual(siguiente, views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(self.decidir('APROBADO').status_code, 409)
        enviar.assert_called_once()
        estado.assert_called_once()

    @patch.object(views, 'get_goods_receipt_draft_guide_status', return_value={
        'sent': False, 'docentry': None,
    })
    @patch.object(views, 'crear_borrador_sap_recepcion_interno', return_value={
        'success': False,
        'message': 'SAP no disponible https://sap.interna.local/b1s/v1',
        'sap_error': {'token': 'SECRETO', 'error': 'Service Layer rechazo payload'},
        'preview': {'payload': {'CardCode': 'P1', 'api_key': 'SECRETO'}},
        'status_code': 503,
    })
    def test_sap_fallido_no_aprueba_ni_avanza(self, enviar, _estado):
        respuesta = self.decidir('APROBADO')
        self.assertEqual(respuesta.status_code, 502)
        payload = json.loads(respuesta.content)
        self.assertIn('Contacte a TI e indique el código: SAP-CAL-', payload['message'])
        self.assertIn('La etapa continúa pendiente.', payload['message'])
        self.assertNotIn('Service Layer', payload['message'])
        self.assertNotIn('sap.interna.local', payload['message'])
        self.assertNotIn('SECRETO', respuesta.content.decode())
        self.assert_pendiente()
        intento = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO='CALIDAD_INTENTO_APROBACION',
        )
        auditoria = json.loads(intento.OPL_COBSERVACION)
        self.assertEqual(intento.OPL_CESTADO, OPERACION_PLANTA_LOG.ESTADO_PENDIENTE)
        self.assertEqual(auditoria['resultado'], 'ERROR_SAP')
        self.assertEqual(auditoria['accion'], 'APROBAR')
        self.assertEqual(auditoria['status_sap'], 503)
        self.assertEqual(auditoria['referencia'], payload['reference_code'])
        self.assertNotIn('SECRETO', intento.OPL_COBSERVACION)
        self.assertIn('[DATO_REDACTADO]', intento.OPL_COBSERVACION)
        enviar.assert_called_once()

    @patch.object(views, 'get_goods_receipt_draft_guide_status', return_value={
        'sent': True, 'docentry': 9001,
    })
    def test_fallo_local_despues_de_sap_conserva_auditoria_para_reintento(self, _estado):
        def enviar_y_auditar(_citacion, _usuario, correlation_id=''):
            OPERACION_PLANTA_LOG.objects.create(
                CI_NID=self.citacion, EP_NID=self.empresa,
                PL_NID=self.planificacion, US_NID=self.user,
                OPL_CPASO='SAP_AUDIT_TEST',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
            return {'success': True}

        with (
            patch.object(views, 'crear_borrador_sap_recepcion_interno', side_effect=enviar_y_auditar),
            patch.object(views, 'procesar_resultado_calidad', side_effect=ValueError('cierre local fallido')),
        ):
            respuesta = self.decidir('APROBADO')
        self.assertEqual(respuesta.status_code, 500)
        self.assert_pendiente()
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='SAP_AUDIT_TEST',
        ).exists())
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='CALIDAD_INTENTO_APROBACION',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
        ).exists())

    def test_reintento_tras_error_reutiliza_draft_sin_segundo_envio_sap(self):
        sin_draft = {'sent': False, 'docentry': None, 'docnum': None}
        con_draft = {'sent': True, 'docentry': 9100, 'docnum': 9200}
        with patch.object(
            views,
            'get_goods_receipt_draft_guide_status',
            side_effect=[sin_draft, sin_draft, sin_draft, con_draft, con_draft],
        ), patch.object(
            views,
            'send_goods_receipt_draft_from_peso_guia_to_sap',
            return_value={'success': False, 'message': 'Fallo temporal'},
        ) as enviar_sap:
            primera = self.decidir('APROBADO')
            segunda = self.decidir('APROBADO')

        self.assertEqual(primera.status_code, 502)
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(
            RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO,
            'APROBADO',
        )
        enviar_sap.assert_called_once()

    @patch.object(views, 'crear_borrador_sap_recepcion_interno')
    def test_rechazo_exige_motivo_y_no_envia_sap(self, enviar):
        self.assertEqual(self.decidir('RECHAZADO').status_code, 400)
        self.assert_pendiente()
        respuesta = self.decidir('RECHAZADO', 'Fuera de especificacion')
        self.assertEqual(respuesta.status_code, 200)
        registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.RCO_CESTADO, 'RECHAZADO')
        self.assertEqual(registro.RCO_COBSERVACION, 'Fuera de especificacion')
        enviar.assert_not_called()

    def test_bot_no_puede_decidir_ni_cambiar_estado(self):
        for origen in (
            RESULTADO_CALIDAD_OPERACION.Origen.EXCEL_CALIDAD,
            RESULTADO_CALIDAD_OPERACION.Origen.CORREO_CLIENTE,
        ):
            with self.assertRaisesMessage(ValueError, 'se decide manualmente'):
                procesar_resultado_calidad(
                    self.citacion, 'APROBADO', origen, usuario=self.user,
                )
        self.assert_pendiente()

    @patch.object(views, 'get_goods_receipt_draft_guide_status', return_value={
        'sent': True, 'docentry': 9001,
    })
    @patch.object(views, 'crear_borrador_sap_recepcion_interno', return_value={'success': True})
    def test_estado_historico_pendiente_revision_se_resuelve_por_ruta_segura(self, enviar, _estado):
        asegurar_calidad_iniciada(self.citacion, self.user)
        RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).update(
            RCO_CESTADO=RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION,
        )
        respuesta = self.decidir('APROBADO', 'Revision conforme')
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO,
            'APROBADO',
        )
        enviar.assert_called_once()

    @patch.object(views, 'crear_borrador_sap_recepcion_interno')
    def test_otro_perfil_no_puede_aprobar_con_post_manipulado(self, enviar):
        self.assertEqual(self.decidir('APROBADO', calidad_permitida=False).status_code, 403)
        self.assert_pendiente()
        enviar.assert_not_called()

    def test_callback_bot_posterior_queda_auditado_sin_pisar_decision(self):
        procesar_resultado_calidad(
            self.citacion, 'APROBADO',
            RESULTADO_CALIDAD_OPERACION.Origen.OPERACION_PLANTA,
            usuario=self.user, responsable_sistema='MANUAL_CALIDAD',
            enviar_draft_post_commit=False,
        )
        registro = RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion)
        datos = {
            'id_evento': 'bot-tardio-estanque-sbh', 'empresa_id': 2,
            'citacion_id': self.citacion.pk, 'numero_guia': 'GUIA-MANUAL',
            'estado': 'RECHAZADO',
            'origen': RESULTADO_CALIDAD_OPERACION.Origen.EXCEL_CALIDAD,
            'fecha_resultado': timezone.now(), 'observacion': 'Bot tardio',
        }
        with patch(
            'apps.home.services.calidad_integracion_service.buscar_resultado_calidad_correlacionado',
            return_value=(registro, {}),
        ):
            respuesta = procesar_evento_integracion_calidad(datos)
        self.assertEqual(respuesta.status_http, 409)
        self.assertEqual(respuesta.payload['codigo'], 'CALIDAD_MANUAL_REQUERIDA')
        registro.refresh_from_db()
        self.assertEqual(registro.RCO_CESTADO, 'APROBADO')

    def test_vieja_revision_manual_no_puede_aprobar_sin_sap(self):
        request = self.factory.post('/revision/', {
            'decision': 'APROBADO', 'comentario': 'Conforme',
        })
        request.user = self.user
        request._dont_enforce_csrf_checks = True
        with (
            patch.object(views, 'Verificar_empresa', return_value=2),
            patch.object(views, 'usuario_puede_paso_operacion', return_value=True),
            patch.object(views, 'crear_borrador_sap_recepcion_interno') as enviar,
        ):
            respuesta = views.ajax_operacion_planta_resolver_revision_calidad(
                request, self.citacion.pk,
            )
        self.assertEqual(respuesta.status_code, 409)
        self.assert_pendiente()
        enviar.assert_not_called()


class CalidadManualEstanqueSbhTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.html = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/CITACION/operacion_planta.html'
        ).read_text(encoding='utf-8')

    def test_acciones_solo_si_calidad_puede_decidir(self):
        inicio = self.html.index('{% if paso.puede_decidir_calidad %}')
        fin = self.html.index('{% endif %}', inicio) + len('{% endif %}')
        bloque = Template(self.html[inicio:fin])
        for puede, esperado in ((True, True), (False, False)):
            resultado = bloque.render(Context({'paso': {
                'puede_decidir_calidad': puede, 'orden': 1,
                'es_calidad_manual_sbh': True,
                'resultado_calidad': {'estado': 'PENDIENTE'},
            }}))
            self.assertEqual('>APROBAR</button>' in resultado, esperado)
            self.assertEqual('data-resultado="RECHAZADO"' in resultado, esperado)
            self.assertNotIn('enviar Draft SAP', resultado)

    def test_preview_visible_solo_con_flag_y_solo_lectura(self):
        inicio = self.html.index('{% if paso.es_calidad_manual_sbh and sap_recepcion_preview_enabled %}', self.html.index('datos-para-calidad'))
        fin = self.html.index('{% endif %}', self.html.index('{% endif %}', inicio) + 1) + len('{% endif %}')
        bloque = Template(self.html[inicio:fin])
        for flag, esperado in ((True, True), (False, False)):
            resultado = bloque.render(Context({
                'sap_recepcion_preview_enabled': flag,
                'paso': {'activo': True, 'puede_editar': True, 'es_calidad_manual_sbh': True},
            }))
            self.assertEqual('Previsualizar Borrador SAP' in resultado, esperado)
            if esperado:
                self.assertIn('Solo lectura', resultado)

    def test_datos_rapidos_y_copia_tabulada(self):
        inicio = self.html.index('{% if datos_para_calidad %}', self.html.index('operacion-calidad-box{% if'))
        fin = self.html.index('{% if paso.es_calidad_manual_sbh and sap_recepcion_preview_enabled %}', inicio)
        resultado = Template(self.html[inicio:fin]).render(Context({
            'datos_para_calidad': {
                'insumo': 'ACEITE DE CANOLA', 'guia': '78334',
                'estanque': 'TK03', 'cliente': 'Aceites SBH Spa.',
                'sui': 'SUI-9081', 'proveedor': 'PROVEEDOR SAP LTDA.',
                'bl': 'BL-7788',
            },
        }))
        for valor in (
            'ACEITE DE CANOLA', '78334', 'TK03', 'Aceites SBH Spa.',
            'SUI-9081', 'PROVEEDOR SAP LTDA.', 'BL-7788',
        ):
            self.assertIn(valor, resultado)
        self.assertIn('btn-copiar-datos-calidad', resultado)
        self.assertEqual(resultado.count('btn-copiar-campo-calidad'), 7)
        self.assertIn('data-campo="proveedor"', resultado)
        self.assertIn('data-campo="bl"', resultado)
        self.assertIn("panel.find('[data-calidad-campo]').map", self.html)
        self.assertIn(".join('\\t')", self.html)

    def test_sui_historico_sin_valor_muestra_fallback(self):
        inicio = self.html.index('{% if datos_para_calidad %}', self.html.index('operacion-calidad-box{% if'))
        fin = self.html.index('{% if paso.es_calidad_manual_sbh and sap_recepcion_preview_enabled %}', inicio)
        resultado = Template(self.html[inicio:fin]).render(Context({
            'datos_para_calidad': {'sui': ''},
        }))
        self.assertIn('data-calidad-campo="sui"', resultado)
        self.assertIn('Sin informaci&oacute;n', resultado)

    def test_historico_sin_proveedor_ni_bl_muestra_sin_informacion(self):
        inicio = self.html.index('{% if datos_para_calidad %}', self.html.index('operacion-calidad-box{% if'))
        fin = self.html.index('{% if paso.es_calidad_manual_sbh and sap_recepcion_preview_enabled %}', inicio)
        resultado = Template(self.html[inicio:fin]).render(Context({
            'datos_para_calidad': {'proveedor': '', 'bl': ''},
        }))
        self.assertIn('data-calidad-campo="proveedor" data-copy-value="Sin informaci&oacute;n"', resultado)
        self.assertIn('data-calidad-campo="bl" data-copy-value="Sin informaci&oacute;n"', resultado)

    def test_proveedor_reutiliza_snapshot_y_bl_resolver_documental(self):
        citacion = SimpleNamespace(
            id=38832, EP_NID_id=2, CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
        )
        snapshot = {'Proveedor SAP': 'EWOS CHILE ALIMENTOS LTDA'}
        with patch.object(
            views, 'resolver_datos_documentales_estanque_sbh',
            return_value={
                'bl': 'BL-REAL',
                'fuentes': {'bl': 'CAMION_PATIO.CPA_CBL'},
            },
        ) as resolver, patch.object(
            views, 'obtener_detalle_operacional_citacion', return_value='detalle',
        ):
            datos = views.datos_adicionales_calidad_recepcion_sbh(
                citacion, {'proveedor_sap': 'OTRO'}, {}, snapshot,
            )
        self.assertEqual(datos['proveedor'], snapshot['Proveedor SAP'])
        self.assertEqual(datos['bl'], 'BL-REAL')
        self.assertEqual(datos['fuentes']['bl'], 'CAMION_PATIO.CPA_CBL')
        resolver.assert_called_once_with(citacion, 'detalle')

    def test_empresa_1_no_recibe_datos_adicionales_calidad_sbh(self):
        citacion = SimpleNamespace(
            EP_NID_id=1, CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
        )
        with patch.object(views, 'resolver_datos_documentales_estanque_sbh') as resolver:
            datos = views.datos_adicionales_calidad_recepcion_sbh(citacion, {}, {})
        self.assertEqual(datos, {})
        resolver.assert_not_called()

    def test_sui_calidad_proviene_del_camion_patio_asociado(self):
        citacion = SimpleNamespace(id=123)
        camion = SimpleNamespace(CPA_CSUI='  SUI-ORIGEN-1  ')
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=camion) as resolver:
            self.assertEqual(
                views._sui_camion_patio_asociado_citacion(citacion),
                'SUI-ORIGEN-1',
            )
        resolver.assert_called_once_with(citacion)

    def test_flag_preview_usa_env_si_setting_local_no_existe(self):
        with patch.object(views, 'settings', SimpleNamespace()), patch.dict(
            'os.environ', {'SAP_RECEPCION_PREVIEW_ENABLED': 'True'},
        ):
            self.assertTrue(views.preview_recepcion_estanque_sbh_habilitado())
        with patch.object(
            views, 'settings', SimpleNamespace(SAP_RECEPCION_PREVIEW_ENABLED=False),
        ), patch.dict('os.environ', {'SAP_RECEPCION_PREVIEW_ENABLED': 'True'}):
            self.assertFalse(views.preview_recepcion_estanque_sbh_habilitado())
