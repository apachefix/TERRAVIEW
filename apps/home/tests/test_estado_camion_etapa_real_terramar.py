from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import CAMION_PATIO, ETAPA, ETAPA_LOG, SYSLOGGER


class EstadoCamionEtapaRealTerramarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.home.tests.test_operacion_planta_despacho_terramar_render import (
            OperacionPlantaDespachoTerramarRenderTests,
        )
        OperacionPlantaDespachoTerramarRenderTests.setUpTestData.__func__(cls)

    def _preparar_preoperacion(self):
        citacion = self.citacion_relleno
        SYSLOGGER.objects.filter(
            LOG_CADD1=str(citacion.pk), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        ).delete()
        etapa_anterior = ETAPA.objects.create(
            US_NID=self.propietario, EP_NID=self.empresa,
            ET_CTIPO='OPERACION', ET_CCODIGO='AUTORIZACION_INGRESO',
            ET_CNOMBRE='Autorización Ingreso', ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        etapa_actual = ETAPA.objects.create(
            US_NID=self.propietario, EP_NID=self.empresa,
            ET_CTIPO='OPERACION', ET_CCODIGO='ENVIAR_A_ROMANA_INICIO_CICLO',
            ET_CNOMBRE='Enviar a Romana Inicio Ciclo', ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        fecha = timezone.now()
        ETAPA_LOG.objects.create(
            CI_NID=citacion, EP_NID=self.empresa, SC_NID=citacion.SC_NID,
            ET_NID=etapa_anterior, US_FIN_ID=self.propietario,
            EL_FFECHAINICIO=fecha, EL_FFECHAFIN=fecha,
            EL_CACCION='ENVIA_BODEGA_GUARDIA',
        )
        ETAPA_LOG.objects.create(
            CI_NID=citacion, EP_NID=self.empresa, SC_NID=citacion.SC_NID,
            ET_NID=etapa_actual, US_INICIO_ID=self.propietario,
            EL_FFECHAINICIO=fecha, EL_CACCION='ENVIA_BODEGA_GUARDIA',
        )
        return citacion

    def test_etapa_avanzada_sin_log_planta_muestra_estado_y_accion_reales(self):
        citacion = self._preparar_preoperacion()

        payload = views._estado_camion_payload(citacion)

        self.assertEqual(payload['estado_actual'], 'Enviar a Romana Inicio Ciclo')
        self.assertEqual(payload['estado_actual_codigo'], 'ENVIAR_A_ROMANA_INICIO_CICLO')
        self.assertEqual(payload['ultima_etapa'], 'Autorización Ingreso')
        self.assertEqual(payload['ultima_accion'], 'ENVIA_BODEGA_GUARDIA')
        self.assertNotEqual(payload['ultima_actualizacion'], 'Sin registro')
        self.assertEqual(payload['responsable_actual'], 'GUARDIA')
        self.assertEqual(payload['proxima_accion'], 'Enviar a Guardia Portería')
        self.assertIn(f'/pla_listone/{citacion.PL_NID_id}', payload['accion_url'])
        self.assertIn(f'citacion={citacion.pk}', payload['accion_url'])
        self.assertNotIn('operacion_planta', payload['accion_url'])

    def test_endpoint_patente_usa_payload_de_etapa_real(self):
        citacion = self._preparar_preoperacion()
        CAMION_PATIO.objects.create(
            EP_NID=self.empresa, CI_NID=citacion,
            CPA_CPATENTE='GVBL22',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            US_GUARDIA_ID=self.guardia, US_ASOCIA_ID=self.propietario,
            CPA_FFECHAASOCIACION=timezone.now(),
        )
        self.client.force_login(self.guardia)
        with patch('apps.home.views.Verificar_empresa', return_value=1):
            respuesta = self.client.get(reverse('estado_camion_ajax'), {'patente': 'GVBL22'})

        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()['data']
        self.assertEqual(datos['citacion_id'], citacion.pk)
        self.assertEqual(datos['estado_actual'], 'Enviar a Romana Inicio Ciclo')
        self.assertEqual(datos['proxima_accion'], 'Enviar a Guardia Portería')

    def test_sin_etapa_log_conserva_fallback_de_ultima_accion(self):
        citacion = self.citacion_relleno
        SYSLOGGER.objects.filter(
            LOG_CADD1=str(citacion.pk), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        ).delete()

        payload = views._estado_camion_payload(citacion)

        self.assertEqual(payload['ultima_etapa'], 'Sin registro')
        self.assertEqual(payload['ultima_accion'], 'Sin registro')
        self.assertNotEqual(payload['estado_actual'], 'Pesaje Entrada')

    def test_sin_etapa_log_usa_evento_relevante_de_syslogger(self):
        citacion = self.citacion_relleno
        SYSLOGGER.objects.filter(
            LOG_CADD1=str(citacion.pk), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        ).delete()
        fecha = timezone.now()
        SYSLOGGER.objects.create(
            US_NID=self.propietario, EP_NID=self.empresa,
            LOG_FFECHAREGISTRO=fecha, LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Envío a Guardia',
            LOG_COPERACION=views.SYSLOGGER_OP_ENVIA_BODEGA_GUARDIA,
            LOG_CADD1=str(citacion.pk),
        )

        payload = views._estado_camion_payload(citacion)

        self.assertEqual(payload['ultima_etapa'], citacion.ETAPA_ACTUAL.ET_CNOMBRE)
        self.assertEqual(payload['ultima_accion'], views.SYSLOGGER_OP_ENVIA_BODEGA_GUARDIA)
        self.assertEqual(payload['ultima_actualizacion'], views._fecha_operacion_legible(fecha))

    def test_despacho_terramar_principal_usa_etapa_actual_preoperacional(self):
        SYSLOGGER.objects.filter(
            LOG_CADD1=str(self.citacion.pk), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        ).delete()

        payload = views._estado_camion_payload(self.citacion)

        self.assertEqual(payload['estado_actual'], self.citacion.ETAPA_ACTUAL.ET_CNOMBRE)
        self.assertNotEqual(payload['estado_actual'], 'Pesaje Entrada')
        self.assertIn(f'citacion={self.citacion.pk}', payload['accion_url'])

    def test_operacion_habilitada_conserva_paso_de_planta(self):
        payload = views._estado_camion_payload(self.citacion_relleno)
        self.assertEqual(payload['estado_actual'], 'Pesaje Entrada')

    def test_terminada_no_ofrece_accion_pendiente(self):
        citacion = self.citacion_relleno
        citacion.CI_CESTADO = 'TERMINADO'
        payload = views._estado_camion_payload(citacion)
        self.assertEqual(payload['proxima_accion'], 'Sin acción pendiente')
        self.assertEqual(payload['accion_url'], '')

    def test_empresa_dos_y_recepcion_no_usan_estado_preoperacional_terramar(self):
        for empresa, tipo in ((2, 'DESPACHO'), (1, 'RECEPCION')):
            with self.subTest(empresa=empresa, tipo=tipo):
                citacion = SimpleNamespace(
                    EP_NID_id=empresa, CI_CTIPO=tipo,
                    SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
                )
                self.assertIsNone(views._estado_preoperacional_camion_terramar(citacion))
