from datetime import time, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home.models import (
    CALENDARIO,
    CITACION,
    DATO_OPERACION,
    DETALLE_SECUENCIA,
    EMPRESA,
    ETAPA,
    OPERACION_PLANTA_LOG,
    PLANIFICACION,
    SECUENCIA,
    SYSLOGGER,
    USERS_EMPRESA,
)
from apps.home.views import (
    CAMPO_TOMA_MUESTRA_ACCION,
    CAMPO_TOMA_MUESTRA_TIEMPO_VAPOR,
    EVENTO_VAPOR_FINALIZADO,
    EVENTO_VAPOR_INICIADO,
    PASO_ANALISIS_CALIDAD,
    PASO_TOMA_MUESTRA,
    _payload_tiempo_vapor,
    obtener_paso_activo_operacion,
    permite_vapor_toma_muestra,
)


class VaporYTomaMuestraSbhTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.usuario = User.objects.create_user('Asistente_C_D', password='test')
        cls.empresa = EMPRESA.objects.create(
            id=2,
            EP_CRAZONSOCIAL='ACEITES SBH',
            EP_CRUT='99-9',
            EP_CBASEDATOS='TEST',
            EP_CUSUARIOSBD='test',
            EP_CPORT='0',
        )
        USERS_EMPRESA.objects.create(US_NID=cls.usuario, EP_NID=cls.empresa)
        cls.calendario = CALENDARIO.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            CA_CNOMBRE='Vapor muestra SBH',
            CA_FHORA_APERTURA=time(8),
            CA_FHORA_CIERRE=time(18),
            CA_NDIA=19,
            CA_NMES=10,
            CA_NANO=2026,
            CA_NCANTIDADCUPOS=10,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_ESTANQUE_SBH',
            SE_CNOMBRE='Estanque SBH',
            SE_BHABILITADO=True,
        )
        cls.etapa = ETAPA.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='ETAPA_TEST_VAPOR',
            ET_CNOMBRE='Etapa test Vapor',
            ET_NCANTIDADMAXIMA=10,
            ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            SC_NID=cls.secuencia,
            ET_NID=cls.etapa,
            SE_NPASO=1,
            SE_BHABILITADO=True,
            SE_BOBLIGATORIO=True,
        )
        cls.planificacion = PLANIFICACION.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            CAL_NID=cls.calendario,
            PL_CTIPOCUPO='RECEPCION',
            PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=10,
        )
        cls.citacion = CITACION.objects.create(
            US_NID=cls.usuario,
            EP_NID=cls.empresa,
            PL_NID=cls.planificacion,
            SC_NID=cls.secuencia,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=1,
            CI_CTIPO='RECEPCION',
            CI_CESTADO='EN PROCESO',
        )

    def setUp(self):
        SYSLOGGER.objects.create(
            US_NID=self.usuario,
            EP_NID=self.empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Habilitada para Operacion Planta',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(self.citacion.id),
        )
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.usuario,
            EP_NID=self.empresa,
            PL_NID=self.planificacion,
            CI_NID=self.citacion,
            OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.client.force_login(self.usuario)

    def url(self, nombre):
        return '{}?_empresa_id={}'.format(
            reverse(nombre, args=[self.citacion.id]),
            self.empresa.id,
        )

    def test_aplicabilidad_depende_del_flujo_recepcion_sbh_configurado(self):
        self.assertTrue(permite_vapor_toma_muestra(self.citacion))
        empresa_1 = SimpleNamespace(EP_NID_id=1, CI_CTIPO='RECEPCION')
        despacho = SimpleNamespace(EP_NID_id=2, CI_CTIPO='DESPACHO')
        self.assertFalse(permite_vapor_toma_muestra(empresa_1))
        self.assertFalse(permite_vapor_toma_muestra(despacho))

        otra_secuencia = SimpleNamespace(
            EP_NID_id=2,
            CI_CTIPO='RECEPCION',
            PL_NID=None,
            PL_NID_id=None,
            SC_NID=SimpleNamespace(
                SE_CCODIGO='RECEPCION_BODEGA_EXTERNA',
                SE_CNOMBRE='Bodega Externa',
            ),
        )
        self.assertFalse(permite_vapor_toma_muestra(otra_secuencia))

    def test_muestra_directa_no_crea_ningun_registro_de_vapor(self):
        response = self.client.post(
            self.url('operacion_planta_guardar_paso'),
            {'paso': PASO_TOMA_MUESTRA, 'observacion': 'Muestra directa'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO__in=[
                CAMPO_TOMA_MUESTRA_ACCION,
                CAMPO_TOMA_MUESTRA_TIEMPO_VAPOR,
            ],
        ).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion,
            OPL_CPASO__in=[EVENTO_VAPOR_INICIADO, EVENTO_VAPOR_FINALIZADO],
        ).exists())
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion,
            OPL_CPASO=PASO_TOMA_MUESTRA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())
        self.assertEqual(obtener_paso_activo_operacion(self.citacion)[0], PASO_ANALISIS_CALIDAD)

    def test_vapor_tiene_ciclo_independiente_y_no_completa_la_muestra(self):
        inicio = timezone.now() - timedelta(seconds=75)
        fin = inicio + timedelta(seconds=75)
        with patch('apps.home.views.timezone.now', return_value=inicio):
            response = self.client.post(self.url('ajax_operacion_planta_enviar_vapor'))

        self.assertEqual(response.status_code, 200)
        vapor_activo = _payload_tiempo_vapor(self.citacion)
        self.assertTrue(vapor_activo['en_proceso'])
        self.assertEqual(vapor_activo['estado'], EVENTO_VAPOR_INICIADO)
        self.assertEqual(vapor_activo['citacion_id'], self.citacion.id)
        self.assertEqual(vapor_activo['empresa_id'], self.empresa.id)
        self.assertEqual(vapor_activo['etapa_origen'], PASO_TOMA_MUESTRA)
        log_inicio = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion,
            OPL_CPASO=EVENTO_VAPOR_INICIADO,
        )
        self.assertEqual(log_inicio.US_NID, self.usuario)
        self.assertEqual(log_inicio.OPL_CPERFIL_RESPONSABLE, 'ASISTENTE C D')
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion,
            OPL_CPASO=PASO_TOMA_MUESTRA,
        ).exists())
        self.assertEqual(obtener_paso_activo_operacion(self.citacion)[0], PASO_TOMA_MUESTRA)

        bloqueada = self.client.post(
            self.url('operacion_planta_guardar_paso'),
            {'paso': PASO_TOMA_MUESTRA},
        )
        self.assertEqual(bloqueada.status_code, 400)

        with patch('apps.home.views.timezone.now', return_value=fin):
            finalizada = self.client.post(
                self.url('ajax_operacion_planta_finalizar_vapor'),
                {'observacion': 'Proceso normal'},
            )

        self.assertEqual(finalizada.status_code, 200)
        vapor_finalizado = _payload_tiempo_vapor(self.citacion)
        self.assertTrue(vapor_finalizado['finalizada'])
        self.assertFalse(vapor_finalizado['en_proceso'])
        self.assertEqual(vapor_finalizado['estado'], EVENTO_VAPOR_FINALIZADO)
        self.assertEqual(vapor_finalizado['duracion_segundos'], 75)
        self.assertEqual(vapor_finalizado['observacion'], 'Proceso normal')
        log_fin = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion,
            OPL_CPASO=EVENTO_VAPOR_FINALIZADO,
        )
        self.assertEqual(log_fin.US_NID, self.usuario)
        self.assertIn('Proceso normal', log_fin.OPL_COBSERVACION)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion,
            OPL_CPASO=PASO_TOMA_MUESTRA,
        ).exists())
        self.assertEqual(obtener_paso_activo_operacion(self.citacion)[0], PASO_TOMA_MUESTRA)

        historial = self.client.get(self.url('operacion_planta_citacion'))
        self.assertEqual(historial.status_code, 200)
        html_historial = historial.content.decode()
        self.assertIn('Proceso normal', html_historial)
        self.assertIn('Finalizo', html_historial)
        self.assertNotIn('data-vapor-start=', html_historial)

        muestra = self.client.post(
            self.url('operacion_planta_guardar_paso'),
            {'paso': PASO_TOMA_MUESTRA, 'observacion': 'Muestra posterior a Vapor'},
        )
        self.assertEqual(muestra.status_code, 200)
        self.assertEqual(obtener_paso_activo_operacion(self.citacion)[0], PASO_ANALISIS_CALIDAD)

    def test_ui_sin_vapor_no_muestra_cronometro_y_ofrece_dos_caminos(self):
        response = self.client.get(self.url('operacion_planta_citacion'))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('PROCESO VAPOR', html)
        self.assertIn('PROCESO TOMA DE MUESTRA', html)
        self.assertIn('Enviar a vapor', html)
        self.assertIn('Registrar toma de muestra', html)
        self.assertNotIn('data-vapor-start=', html)

    def test_endpoint_vapor_rechaza_flujo_sbh_no_configurado(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.SE_CNOMBRE = 'Bodega Externa'
        self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])

        response = self.client.post(self.url('ajax_operacion_planta_enviar_vapor'))

        self.assertEqual(response.status_code, 409)
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=CAMPO_TOMA_MUESTRA_TIEMPO_VAPOR,
        ).exists())
