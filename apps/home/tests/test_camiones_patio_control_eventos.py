import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, EMPRESA, OPERACION_PLANTA_LOG,
    PLANIFICACION, SECUENCIA, SYSLOGGER,
)


class ControlPatioEventosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('control_eventos')
        cls.empresas = {}
        cls.camiones = {}
        for empresa_id, nombre, secuencia in (
            (1, 'TERRAMAR CHILE', 'RECEPCION_TERRAMAR'),
            (2, 'ACEITES SBH', 'RECEPCION_ESTANQUE_SBH'),
        ):
            empresa = EMPRESA.objects.create(
                id=empresa_id, EP_CRAZONSOCIAL=nombre, EP_CRUT=str(empresa_id),
                EP_CBASEDATOS='test', EP_CUSUARIOSBD='test', EP_CPORT='0',
            )
            calendario = CALENDARIO.objects.create(
                EP_NID=empresa, CA_NDIA=27, CA_NMES=10, CA_NANO=2026,
                CA_NCANTIDADCUPOS=10,
            )
            plan = PLANIFICACION.objects.create(
                EP_NID=empresa, CAL_NID=calendario, PL_CTIPOCUPO='RECEPCION',
            )
            sec = SECUENCIA.objects.create(
                EP_NID=empresa, SE_CTIPO='RECEPCION', SE_CCODIGO=secuencia,
                SE_CNOMBRE=secuencia, SE_BHABILITADO=True,
            )
            citacion = CITACION.objects.create(
                EP_NID=empresa, PL_NID=plan, SC_NID=sec,
                CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO',
                CI_NCUPO=1,
                CI_FFECHACITACION=timezone.now(),
            )
            camion = CAMION_PATIO.objects.create(
                EP_NID=empresa, CI_NID=citacion, CPA_CPATENTE=f'PAT{empresa_id}11',
                CPA_CNOMBRE_CONDUCTOR='Conductor', CPA_CTIPO_DOCUMENTO='GD',
                CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
                US_GUARDIA_ID=cls.user,
                CPA_FFECHALLEGADA=timezone.now() - timedelta(minutes=30),
            )
            cls.empresas[empresa_id] = empresa
            cls.camiones[empresa_id] = camion

    def llamar(self, empresa_id):
        camion = self.camiones[empresa_id]
        return SYSLOGGER.objects.create(
            US_NID=self.user, EP_NID=self.empresas[empresa_id],
            LOG_COPERACION=('ENVIA_BOD_GUARDIA' if empresa_id == 1 else 'ENVIA_CD_NEXT'),
            LOG_CADD1=str(camion.CI_NID_id), LOG_FFECHAREGISTRO=timezone.now(),
        )

    def paso(self, empresa_id, nombre):
        camion = self.camiones[empresa_id]
        return OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.user, EP_NID=self.empresas[empresa_id],
            PL_NID=camion.CI_NID.PL_NID, CI_NID=camion.CI_NID,
            OPL_CPASO=nombre, OPL_CPERFIL_RESPONSABLE='ASISTENTE',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )

    def data(self, empresa_id):
        request = RequestFactory().get('/camiones-patio/control/data/')
        request.user = self.user
        with patch.object(views, 'Verificar_empresa', return_value=empresa_id), \
             patch.object(views, 'usuario_puede_ver_control_camion_patio_empresa', return_value=True):
            response = views.CAMIONES_PATIO_CONTROL_DATA(request)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_sin_eventos_estado_y_ocupacion_normales(self):
        data = self.data(2)
        self.assertEqual(data['camiones'][0]['estado_operacional'], '')
        self.assertEqual(data['salidas_autorizadas'], [])
        self.assertEqual(sum(z['ocupados'] for z in data['zonas']), 1)

    def test_sbh_llamado_muestra_usuario_fecha_citacion_y_ajax_actualiza(self):
        antes = self.data(2)
        self.assertEqual(antes['camiones'][0]['estado_operacional'], '')
        self.llamar(2)
        despues = self.data(2)
        camion = despues['camiones'][0]
        self.assertEqual(camion['estado_operacional_visible'], 'LLAMADO A PLANTA')
        self.assertEqual(camion['estado_operacional_usuario'], self.user.username)
        self.assertTrue(camion['estado_operacional_fecha'])
        self.assertEqual(camion['citacion_id'], self.camiones[2].CI_NID_id)
        self.assertEqual(antes['zonas'], despues['zonas'])

    def test_terramar_usa_evento_asistente_bodega(self):
        self.llamar(1)
        camion = self.data(1)['camiones'][0]
        self.assertEqual(camion['estado_operacional'], 'llamado_planta')

    def test_salida_prioriza_llamado_y_no_libera_antes_de_confirmar(self):
        self.llamar(2)
        self.paso(2, 'Autorizar Salida')
        data = self.data(2)
        self.assertEqual(data['camiones'][0]['estado_operacional'], 'salida_autorizada')
        self.assertEqual(data['camiones'][0]['estado_operacional_visible'], 'SALIDA AUTORIZADA')
        self.assertEqual(sum(z['ocupados'] for z in data['zonas']), 1)
        self.camiones[2].refresh_from_db()
        self.assertEqual(self.camiones[2].CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)

    def test_salida_en_planta_se_ve_sin_ocupar_patio_y_desaparece_al_cerrar(self):
        self.llamar(1)
        SYSLOGGER.objects.create(
            US_NID=self.user, EP_NID=self.empresas[1],
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(self.camiones[1].CI_NID_id),
            LOG_FFECHAREGISTRO=timezone.now(),
        )
        self.paso(1, 'Autorizar Salida')
        data = self.data(1)
        self.assertEqual(data['camiones'], [])
        self.assertEqual(sum(z['ocupados'] for z in data['zonas']), 0)
        salida = data['salidas_autorizadas'][0]
        self.assertEqual(salida['estado_operacional_visible'], 'SALIDA AUTORIZADA')
        self.assertEqual(salida['estado_operacional_usuario'], self.user.username)
        self.assertTrue(salida['estado_operacional_fecha'])
        self.assertEqual(salida['citacion_id'], self.camiones[1].CI_NID_id)
        self.paso(1, 'Confirmar Salida')
        self.assertEqual(self.data(1)['salidas_autorizadas'], [])

    def test_template_tiene_etiquetas_y_refresco_para_ambas_fuentes(self):
        from pathlib import Path
        template = (Path(views.__file__).resolve().parents[1] / 'templates' / 'home'
                    / 'CAMION_PATIO' / 'control.html').read_text(encoding='utf-8')
        self.assertIn('LLAMADO A PLANTA', template)
        self.assertIn('SALIDA AUTORIZADA', template)
        self.assertIn('Estado operacional', template)
        self.assertIn('salidasAutorizadas = data.salidas_autorizadas || []', template)
        self.assertIn('setInterval(fetchCamiones, 45000)', template)

    def test_get_inicial_incluye_estado_y_no_cuenta_salida_como_cupo(self):
        self.llamar(1)
        SYSLOGGER.objects.create(
            US_NID=self.user, EP_NID=self.empresas[1],
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(self.camiones[1].CI_NID_id),
            LOG_FFECHAREGISTRO=timezone.now(),
        )
        self.paso(1, 'Autorizar Salida')
        request = RequestFactory().get('/camiones-patio/control/')
        request.user = self.user
        request.session = {}
        with patch.object(views, 'Verificar_empresa', return_value=1), \
             patch.object(views, 'usuario_puede_ver_control_camion_patio_empresa', return_value=True), \
             patch.object(views, '_generar_base_control_patio', return_value=''):
            response = views.CAMIONES_PATIO_CONTROL(request)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('control-salidas-json', content)
        self.assertIn('SALIDA AUTORIZADA', content)
        self.assertIn('controlStatTotal">0', content)
