from contextlib import ExitStack
from unittest.mock import patch
from django.test import TestCase, RequestFactory
from django.template.loader import render_to_string
from apps.home import views
from apps.home.models import CITACION, RESULTADO_CALIDAD_OPERACION, OPERACION_PLANTA_LOG, DATO_OPERACION
from apps.home.tests import test_calidad_manual_estanque_sbh as fixtures


class ObservacionesCalidadPlantaTests(TestCase):
    setUpTestData = classmethod(fixtures.CalidadManualEstanqueSbhTests.setUpTestData.__func__)

    def setUp(self):
        fixtures.CalidadManualEstanqueSbhTests.setUp(self)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (
            ('Verificar_empresa', 2), ('usuario_es_operacion_planta', True),
            ('usuario_puede_acceder_operacion_planta_empresa', True),
            ('citacion_habilitada_operacion', True), ('usuario_puede_paso_operacion', True),
            ('_obtener_citacion_operacion_planta_ajax', (self.citacion, None)),
        ):
            self.stack.enter_context(patch.object(views, name, return_value=value))
        self.paso = views.PASO_ANALISIS_CALIDAD
        self.stack.enter_context(patch.object(views, 'obtener_paso_activo_operacion',
            side_effect=lambda *args: (self.paso, ['CALIDAD'], set())))
        self.stack.enter_context(patch('requests.sessions.Session.request', side_effect=AssertionError('SAP real prohibido')))
        self.sap = self.stack.enter_context(patch.object(views, 'crear_borrador_sap_recepcion_interno'))

    def guardar(self, texto):
        request = self.factory.post('/', {'observaciones_calidad': texto})
        request.user = self.user
        return views.ajax_operacion_planta_guardar_observacion(request, self.citacion.pk)

    def decidir(self, estado, texto=None, motivo=''):
        data = {'resultado_calidad': estado, 'comentario': motivo}
        if texto is not None:
            data['observaciones_calidad'] = texto
        request = self.factory.post('/', data)
        request.user = self.user
        return views.ajax_operacion_planta_registrar_resultado_calidad(request, self.citacion.pk)

    def texto_guardado(self):
        return views._leer_metadata_observacion_etapa(
            CITACION.objects.get(pk=self.citacion.pk), views.PASO_ANALISIS_CALIDAD)

    def test_guardado_independiente_conserva_texto_autor_y_fecha_sin_decidir(self):
        texto = '  Primera linea\nSegunda linea\n'
        estado = CITACION.objects.filter(pk=self.citacion.pk).values().get()
        respuesta = self.guardar(texto)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        dato = self.texto_guardado()
        self.assertEqual(dato['observacion'], texto)
        self.assertEqual(dato['usuario_id'], self.user.pk)
        self.assertTrue(dato['fecha_iso'])
        self.assertEqual(CITACION.objects.filter(pk=self.citacion.pk).values().get(), estado)
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
        total = DATO_OPERACION.objects.filter(CI_NID=self.citacion).count()
        self.assertEqual(self.guardar(texto).status_code, 200)
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.citacion).count(), total)
        self.sap.assert_not_called()

    def test_aprueba_con_observacion_directa_y_resultado_la_muestra(self):
        texto = 'Muestra conforme\nSin olor anormal'
        respuesta = self.decidir('APROBADO', texto)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self.texto_guardado()['observacion'], texto)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'APROBADO')
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_COBSERVACION, '')
        html = render_to_string('home/CITACION/_observaciones_calidad_estanque.html', {
            'observaciones_calidad_planta': {'aplica': True, **self.texto_guardado()},
            'solo_lectura': True, 'paso': {'orden': 4},
        })
        self.assertIn(texto, html)
        self.assertIn('white-space:pre-wrap', html)
        self.assertNotIn('<button', html)
        self.assertNotIn('<textarea', html)

    def test_aprueba_sin_observacion(self):
        respuesta = self.decidir('APROBADO')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIsNone(self.texto_guardado())

    def test_guardado_despues_de_aprobar_no_reabre_analisis(self):
        self.assertEqual(self.decidir('APROBADO').status_code, 200)
        self.paso = views.PASO_RESULTADO_CALIDAD
        previo = RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).values().get()
        logs = list(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values())
        self.assertEqual(self.guardar('Observacion posterior\nSegunda linea').status_code, 200)
        self.assertEqual(self.texto_guardado()['observacion'], 'Observacion posterior\nSegunda linea')
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).values().get(), previo)
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values()), logs)
        self.paso = views.PASO_CICLO_DESCARGA
        self.assertEqual(self.guardar('Fuera de plazo').status_code, 409)

    def test_rechazo_conserva_motivo_obligatorio_y_observacion_separada(self):
        self.assertEqual(self.decidir('RECHAZADO', 'Observacion libre').status_code, 400)
        self.assertIsNone(self.texto_guardado())
        respuesta = self.decidir('RECHAZADO', 'Observacion libre\nLinea dos', 'Fuera de especificacion')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_COBSERVACION, 'Fuera de especificacion')
        self.assertEqual(self.texto_guardado()['observacion'], 'Observacion libre\nLinea dos')

    def test_patio_otros_flujos_y_usuario_no_autorizado_rechazados(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.assertFalse(views._aplica_observacion_calidad_planta(self.citacion))
        self.assertEqual(self.guardar('No aplica').status_code, 409)
        html = render_to_string('home/CITACION/_observaciones_calidad_estanque.html', {'observaciones_calidad_planta': {'aplica': False}})
        self.assertNotIn('Guardar observaci', html)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.secuencia.SE_CCODIGO = 'RECEPCION_TRASVASIJE'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.assertEqual(self.guardar('Otro flujo').status_code, 409)
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        with patch.object(views, 'usuario_puede_paso_operacion', return_value=False):
            self.assertEqual(self.guardar('Sin permiso').status_code, 403)


    def test_comentario_aprobado_anterior_se_lee_sin_migrar_ni_confundir_rechazo(self):
        self.assertEqual(self.decidir('APROBADO', motivo='Comentario anterior\nSegunda linea').status_code, 200)
        antes = DATO_OPERACION.objects.filter(CI_NID=self.citacion).count()
        dato = views._leer_observacion_calidad_planta(self.citacion)
        self.assertEqual(dato['observacion'], 'Comentario anterior\nSegunda linea')
        self.assertTrue(dato['fecha_iso'])
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.citacion).count(), antes)
        self.paso = views.PASO_RESULTADO_CALIDAD
        self.assertEqual(self.guardar('').status_code, 200)
        self.assertEqual(views._leer_observacion_calidad_planta(self.citacion)['observacion'], '')

    def test_empresa_1_y_tipo_de_descarga_distinto_excluidos(self):
        with patch.object(views.ingreso_sbh, 'requiere_calidad_planta', return_value=False):
            self.assertFalse(views._aplica_observacion_calidad_planta(self.citacion))
            self.assertEqual(self.guardar('No corresponde').status_code, 409)
        with patch.object(views, '_leer_metadata_ciclo_descarga', return_value={'tipo_descarga': 'Trasvasije'}):
            self.assertEqual(self.guardar('No corresponde').status_code, 409)
