import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, EMPRESA, MUESTREO_PATIO, OPERACION_PLANTA_LOG,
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

    def test_sbh_muestreo_solo_en_camion_vigente_y_durante_toma(self):
        camion = self.camiones[2]
        camion.US_ASOCIA_ID = self.user
        camion.CPA_FFECHAASOCIACION = timezone.now() - timedelta(minutes=5)
        camion.save(update_fields=['US_ASOCIA_ID', 'CPA_FFECHAASOCIACION'])
        otro = CAMION_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=camion.CI_NID,
            CPA_CPATENTE='PAT222', CPA_CNOMBRE_CONDUCTOR='Otro conductor',
            CPA_CTIPO_DOCUMENTO='GD', CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            US_GUARDIA_ID=self.user, US_ASOCIA_ID=self.user,
            CPA_FFECHAASOCIACION=timezone.now(),
        )
        toma_anterior = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=camion.CI_NID, CPA_NID=camion,
            patente='PAT211', inicio=timezone.now() - timedelta(minutes=3),
        )
        toma_actual = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=camion.CI_NID, CPA_NID=otro,
            patente='PAT222',
        )
        pendiente = self.data(2)
        pendientes = {c['id']: c for c in pendiente['camiones']}
        self.assertFalse(pendientes[camion.pk]['muestreo_en_curso'])
        self.assertFalse(pendientes[otro.pk]['muestreo_en_curso'])

        toma_actual.inicio = timezone.now() - timedelta(seconds=80)
        toma_actual.save(update_fields=['inicio'])
        self.llamar(2)
        activa = self.data(2)
        activos = {c['id']: c for c in activa['camiones']}
        self.assertFalse(activos[camion.pk]['muestreo_en_curso'])
        self.assertTrue(activos[otro.pk]['muestreo_en_curso'])
        self.assertEqual(activos[otro.pk]['estado_operacional'], 'llamado_planta')
        self.assertEqual(activos[otro.pk]['x'], pendientes[otro.pk]['x'])
        self.assertEqual(activos[otro.pk]['y'], pendientes[otro.pk]['y'])
        self.assertEqual(activa['zonas'], pendiente['zonas'])

        toma_actual.termino = timezone.now()
        toma_actual.save(update_fields=['termino'])
        finalizada = self.data(2)
        self.assertFalse(any(c['muestreo_en_curso'] for c in finalizada['camiones']))
        self.assertEqual(finalizada['zonas'], pendiente['zonas'])
        self.assertTrue(MUESTREO_PATIO.objects.filter(pk=toma_anterior.pk).exists())
        self.assertFalse(self.data(1)['camiones'][0]['muestreo_en_curso'])

    def test_finalizar_toma_no_infiere_resultado_de_calidad(self):
        camion = self.camiones[2]
        camion.US_ASOCIA_ID = self.user
        camion.CPA_FFECHAASOCIACION = timezone.now() - timedelta(minutes=4)
        camion.save(update_fields=['US_ASOCIA_ID', 'CPA_FFECHAASOCIACION'])
        camion.CI_NID.CI_BMUESTREO_PATIO = True
        camion.CI_NID.save(update_fields=['CI_BMUESTREO_PATIO'])
        toma = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=camion.CI_NID, CPA_NID=camion,
            patente=camion.CPA_CPATENTE, comentario='Todo ok', inicio=timezone.now() - timedelta(minutes=2),
            usuario_inicio=self.user, termino=timezone.now(), usuario_termino=self.user,
        )
        fila = self.data(2)['camiones'][0]
        self.assertEqual(fila['estado_muestreo'], 'En espera de aprobación')
        self.assertEqual(fila['decision_calidad'], '')
        esperados = ['Toma finalizada', 'En espera de aprobación']
        self.assertEqual([e['evento'] for e in fila['historial'][-2:]], esperados)
        self.assertEqual(fila['historial'][-1]['fecha'], fila['historial'][-2]['fecha'])
        self.assertEqual(fila['historial'][-1]['usuario'], self.user.username)
        self.assertEqual(self.data(2)['camiones'][0]['historial'], fila['historial'])
        for resultado, etiqueta in [('APROBADO', 'Calidad aprobada'), ('RECHAZADO', 'Calidad rechazada')]:
            with self.subTest(resultado=resultado):
                toma.resultado = resultado
                toma.usuario_resultado = self.user
                toma.fecha_resultado = timezone.now()
                toma.save(update_fields=['resultado', 'usuario_resultado', 'fecha_resultado'])
                fila = self.data(2)['camiones'][0]
                self.assertEqual(fila['estado_muestreo'], etiqueta)
                self.assertEqual([e['evento'] for e in fila['historial'][-3:]], esperados + [etiqueta])
                self.assertEqual(self.data(2)['camiones'][0]['historial'], fila['historial'])
                self.assertEqual(fila['decision_calidad'], etiqueta)
                self.assertEqual(fila['historial'][-1]['evento'], etiqueta)
                self.assertEqual(fila['historial'][-1]['usuario'], self.user.username)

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
