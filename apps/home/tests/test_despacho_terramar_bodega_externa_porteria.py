from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import OPERACION_PLANTA_LOG, SYSLOGGER


class DespachoTerramarBodegaExternaPorteriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.home.tests.test_operacion_planta_despacho_terramar_render import (
            OperacionPlantaDespachoTerramarRenderTests,
        )
        OperacionPlantaDespachoTerramarRenderTests.setUpTestData.__func__(cls)

    def _registrar_paso(self, citacion, paso, usuario):
        return OPERACION_PLANTA_LOG.objects.create(
            CI_NID=citacion, EP_NID=self.empresa, PL_NID=citacion.PL_NID,
            US_NID=usuario, OPL_CPASO=paso,
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )

    def test_secuencia_y_barra_para_ambas_variantes(self):
        for citacion, carga in (
            (self.citacion_externa, ['Ciclo Carga']),
            (self.citacion_relleno, ['Carga Bodega Externa', 'Carga Planta']),
        ):
            with self.subTest(citacion=citacion.pk):
                _, pasos = views.obtener_pasos_operacion_citacion(citacion)
                nombres = [nombre for nombre, _ in pasos]
                self.assertEqual(nombres[:2], ['Pesaje Entrada', 'Salida a Bodega Externa'])
                self.assertEqual(nombres[-3:], ['Pesaje Salida', 'Documentación', 'Confirmar Salida'])
                self.assertLess(nombres.index('Salida a Bodega Externa'), nombres.index(carga[0]))
                self.assertLess(nombres.index(carga[0]), nombres.index('Retorno a Planta'))
                self.assertNotIn('Autorizar Salida', nombres)
                self.client.force_login(self.guardia)
                respuesta = self.client.get(
                    reverse('operacion_planta_citacion', args=[citacion.pk]), {'_empresa_id': 1},
                )
                self.assertEqual(respuesta.status_code, 200)
                self.assertNotIn('Autorizar Salida', [paso['nombre'] for paso in respuesta.context['pasos']])
        self.assertNotIn('Autorizar Salida', [
            nombre for nombre, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]
        ])

    def test_salida_retorno_reloj_y_bloqueos_para_ambas_variantes(self):
        for citacion, paso_carga, patente in (
            (self.citacion_externa, 'Ciclo Carga', 'GHDS3332'),
            (self.citacion_relleno, 'Carga Bodega Externa', 'RLLN123'),
        ):
            with self.subTest(citacion=citacion.pk):
                self._registrar_paso(citacion, 'Pesaje Entrada', self.romana)
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Salida a Bodega Externa')
                self.assertEqual(
                    views._estado_camion_payload(citacion)['proxima_accion'],
                    'Autorizar salida hacia Bodega Externa',
                )
                self.client.force_login(self.bodega)
                bloqueado = self.client.post(
                    reverse('ajax_operacion_planta_ciclo_carga_terramar_completar', args=[citacion.pk]),
                    {'_empresa_id': 1},
                )
                self.assertEqual(bloqueado.status_code, 409)
                ruta_salida = reverse('ajax_operacion_planta_relleno_salida_bodega_externa', args=[citacion.pk])
                self.assertEqual(self.client.post(ruta_salida, {'_empresa_id': 1}).status_code, 403)

                self.client.force_login(self.guardia)
                inicio = timezone.now() - timedelta(minutes=10)
                with patch.object(views.timezone, 'now', return_value=inicio):
                    salida = self.client.post(ruta_salida, {'_empresa_id': 1})
                self.assertEqual(salida.status_code, 200, salida.content)
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], paso_carga)
                self.assertEqual(self.client.post(ruta_salida, {'_empresa_id': 1}).status_code, 409)
                reloj = views._payload_trayecto_relleno(citacion)
                self.assertTrue(reloj['en_proceso'])
                self.assertEqual(reloj['usuario_salida'], self.guardia.username)
                self.assertEqual(reloj['inicio_iso'], inicio.isoformat())
                self.assertTrue(SYSLOGGER.objects.filter(
                    LOG_CADD1=str(citacion.pk), LOG_COPERACION=views.SYSLOG_DESP_TERR_BEXT_SALIDA,
                ).exists())

                self.client.force_login(self.bodega)
                with patch.object(views, 'obtener_documentos_ciclo_carga_terramar', return_value={'faltantes': []}):
                    carga = self.client.post(
                        reverse('ajax_operacion_planta_ciclo_carga_terramar_completar', args=[citacion.pk]),
                        {'_empresa_id': 1},
                    )
                self.assertEqual(carga.status_code, 200, carga.content)
                self.assertTrue(SYSLOGGER.objects.filter(
                    LOG_CADD1=str(citacion.pk), LOG_COPERACION=views.SYSLOG_DESP_TERR_BEXT_CARGA,
                ).exists())
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Retorno a Planta')
                self.assertEqual(views._estado_camion_payload(citacion)['proxima_accion'], 'Confirmar retorno a planta')
                self.client.force_login(self.romana)
                anticipado = self.client.post(
                    reverse('operacion_planta_guardar_paso', args=[citacion.pk]),
                    {'_empresa_id': 1, 'paso': 'Pesaje Salida'},
                )
                self.assertNotEqual(anticipado.status_code, 200)

                self.client.force_login(self.guardia)
                ruta_retorno = reverse('ajax_operacion_planta_relleno_retorno_planta', args=[citacion.pk])
                retorno = self.client.post(ruta_retorno, {'_empresa_id': 1, 'patente': patente})
                self.assertEqual(retorno.status_code, 200, retorno.content)
                reloj = views._payload_trayecto_relleno(citacion)
                self.assertTrue(reloj['retorno_registrado'])
                self.assertFalse(reloj['en_proceso'])
                self.assertGreaterEqual(reloj['duracion_segundos'], 600)
                self.assertEqual(reloj['usuario_retorno'], self.guardia.username)
                self.assertTrue(SYSLOGGER.objects.filter(
                    LOG_CADD1=str(citacion.pk), LOG_COPERACION=views.SYSLOG_DESP_TERR_BEXT_RETORNO,
                ).exists())
                self.assertEqual(self.client.post(ruta_retorno, {'_empresa_id': 1, 'patente': patente}).status_code, 409)
                if citacion == self.citacion_relleno:
                    self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Carga Planta')
                    self._registrar_paso(citacion, 'Carga Planta', self.bodega)
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Pesaje Salida')
                estado_final = views._estado_camion_payload(citacion)
                self.assertEqual(estado_final['estado_actual'], 'Pesaje Salida')
                self.assertFalse(estado_final['timer_activo'])

    def test_documentacion_avanza_directo_a_confirmar_salida(self):
        for citacion in (self.citacion_externa, self.citacion_relleno):
            with self.subTest(citacion=citacion.pk):
                _, pasos = views.obtener_pasos_operacion_citacion(citacion)
                for nombre, _ in pasos:
                    if nombre == 'Documentación':
                        break
                    self._registrar_paso(citacion, nombre, self.romana)
                self._registrar_paso(citacion, 'Documentación', self.despacho)
                views._guardar_revision_conformidad_sbh(
                    citacion, self.despacho, 'SI', paso_operacion='Documentación',
                )
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Confirmar Salida')
                self.client.force_login(self.guardia)
                cierre = self.client.post(
                    reverse('operacion_planta_guardar_paso', args=[citacion.pk]),
                    {'_empresa_id': 1, 'paso': 'Confirmar Salida'},
                )
                self.assertEqual(cierre.status_code, 200, cierre.content)
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                    CI_NID=citacion, OPL_CPASO='Autorizar Salida',
                ).exists())

    def test_historico_sin_relleno_no_retrocede_a_salida_temporal(self):
        citacion = self.citacion_externa
        self._registrar_paso(citacion, 'Pesaje Entrada', self.romana)
        self._registrar_paso(citacion, 'Ciclo Carga', self.bodega)
        self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Pesaje Salida')
        nombres = [nombre for nombre, _ in views.obtener_pasos_operacion_citacion(citacion)[1]]
        self.assertNotIn('Salida a Bodega Externa', nombres)
        self.assertNotIn('Autorizar Salida', nombres)
