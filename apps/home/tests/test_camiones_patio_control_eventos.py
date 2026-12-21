import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, DETALLE_SECUENCIA, EMPRESA, ETAPA, ETAPA_LOG, MUESTREO_PATIO, OPERACION_PLANTA_LOG,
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

    def test_salida_confirmada_libera_plaza_y_conserva_historial(self):
        for empresa_id in (1, 2):
            with self.subTest(empresa=empresa_id):
                activo = self.camiones[empresa_id]
                inicial = self.data(empresa_id)
                citacion = CITACION.objects.create(
                    EP_NID=activo.EP_NID, PL_NID=activo.CI_NID.PL_NID,
                    SC_NID=activo.CI_NID.SC_NID, CI_CTIPO='RECEPCION',
                    CI_CESTADO='EN PROCESO', CI_NCUPO=2,
                    CI_FFECHACITACION=timezone.now(),
                )
                camion = CAMION_PATIO.objects.create(
                    EP_NID=activo.EP_NID, CI_NID=citacion,
                    CPA_CPATENTE=f'CIERRE{empresa_id}',
                    CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
                    US_GUARDIA_ID=self.user,
                )
                antes = self.data(empresa_id)
                self.assertEqual(antes['total'], inicial['total'] + 1)
                self.assertIn(camion.pk, [fila['id'] for fila in antes['camiones']])

                OPERACION_PLANTA_LOG.objects.create(
                    US_NID=self.user, EP_NID=activo.EP_NID,
                    PL_NID=citacion.PL_NID, CI_NID=citacion,
                    OPL_CPASO='Confirmar Salida', OPL_CPERFIL_RESPONSABLE='GUARDIA PORTERIA',
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                )
                camion.CPA_CESTADO = CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA
                camion.save(update_fields=['CPA_CESTADO'])
                citacion.CI_CESTADO = 'TERMINADO'
                citacion.save(update_fields=['CI_CESTADO'])

                despues = self.data(empresa_id)
                self.assertEqual([fila['id'] for fila in despues['camiones']], [activo.pk])
                self.assertEqual(despues['total'], 1)
                self.assertEqual(despues['zonas'], inicial['zonas'])
                self.assertEqual(sum(zona['ocupados'] for zona in despues['zonas']), 1)
                self.assertEqual(despues['salidas_autorizadas'], [])

                request = RequestFactory().get('/camiones-patio/control/')
                request.user = self.user
                request.session = {}
                with patch.object(views, 'Verificar_empresa', return_value=empresa_id), \
                     patch.object(views, 'usuario_puede_ver_control_camion_patio_empresa', return_value=True), \
                     patch.object(views, '_generar_base_control_patio', return_value=''), \
                     patch.object(views, 'render', wraps=views.render) as render:
                    response = views.CAMIONES_PATIO_CONTROL(request)
                self.assertEqual(response.status_code, 200)
                contexto = render.call_args.args[2]
                self.assertEqual(contexto['total_camiones_control'], 1)
                self.assertEqual(contexto['zonas_control'], despues['zonas'])
                self.assertEqual([fila['id'] for fila in contexto['camiones_control']], [activo.pk])

                historial = RequestFactory().get('/camiones-patio/', {'estado': CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA})
                self.assertTrue(views._camiones_patio_queryset(empresa_id, historial).filter(pk=camion.pk).exists())

    def test_salida_temporal_con_ingreso_conserva_exclusion_del_patio(self):
        camion = self.camiones[2]
        SYSLOGGER.objects.create(
            US_NID=self.user, EP_NID=camion.EP_NID,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(camion.CI_NID_id), LOG_FFECHAREGISTRO=timezone.now(),
        )
        antes = self.data(2)
        camion.CPA_CESTADO = CAMION_PATIO.ESTADO_FUERA_TEMPORAL
        camion.save(update_fields=['CPA_CESTADO'])
        despues = self.data(2)
        self.assertEqual(despues['camiones'], antes['camiones'])
        self.assertEqual(despues['total'], 0)
        self.assertEqual(despues['zonas'], antes['zonas'])
        self.assertIn(camion.CPA_CESTADO, CAMION_PATIO.ESTADOS_ACTIVOS)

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

    def preparar_guardia(self, camion):
        citacion = camion.CI_NID
        etapas = []
        for paso, nombre in enumerate(('Guardia', 'Guardia Portería'), 1):
            etapa = ETAPA.objects.create(EP_NID=camion.EP_NID, US_NID=self.user,
                ET_CTIPO='OPERACION', ET_CCODIGO=f'QA_{camion.EP_NID_id}_{paso}',
                ET_CNOMBRE=nombre, ET_BHABILITADO=True, ET_NCANTIDADMAXIMA=10)
            DETALLE_SECUENCIA.objects.create(EP_NID=camion.EP_NID, US_NID=self.user,
                SC_NID=citacion.SC_NID, ET_NID=etapa, SE_NPASO=paso, SE_BHABILITADO=True)
            etapas.append(etapa)
        ETAPA_LOG.objects.create(CI_NID=citacion, EP_NID=camion.EP_NID,
            SC_NID=citacion.SC_NID, ET_NID=etapas[0], US_INICIO_ID=self.user,
            EL_FFECHAINICIO=timezone.now())

    def enviar_guardia(self, camion, usuario, porteria=False):
        request = RequestFactory().post(f'/pla-citacion-enviar-guardia-porteria/{camion.CI_NID_id}/')
        request.user = usuario
        with patch.object(views, 'Verificar_empresa', return_value=camion.EP_NID_id), \
             patch.object(views, 'usuario_es_guardia', return_value=True), \
             patch.object(views, 'usuario_es_guardia_porteria', return_value=porteria), \
             patch.object(views, 'obtener_valores_ingreso_camion', return_value={'patente': camion.CPA_CPATENTE}), \
             patch.object(views, 'obtener_usuarios_guardia_porteria', return_value=[usuario]):
            return views.ENVIAR_GUARDIA_PORTERIA(request, camion.CI_NID_id)

    def test_guardia_mueve_a_entrada_salida_y_solo_porteria_autoriza_ambas_empresas(self):
        guardia = get_user_model().objects.create_user('control_guardia')
        porteria = get_user_model().objects.create_user('control_porteria')
        for empresa in (1, 2):
            with self.subTest(empresa=empresa):
                camion = self.camiones[empresa]
                self.preparar_guardia(camion)
                self.llamar(empresa)
                antes = self.data(empresa)
                self.assertEqual(antes['camiones'][0]['estado_operacional'], 'llamado_planta')
                self.assertNotEqual(antes['camiones'][0]['zona'], 'entrada_salida')
                self.assertFalse(views.citacion_habilitada_operacion(camion.CI_NID))
                response = self.enviar_guardia(camion, guardia)
                self.assertEqual(response.status_code, 200, response.content)
                despues = self.data(empresa)
                fila = despues['camiones'][0]
                self.assertEqual(fila['estado_operacional_visible'], 'Salida hacia planta')
                self.assertEqual(fila['zona'], 'entrada_salida')
                self.assertEqual(fila['estado_operacional_usuario'], guardia.username)
                self.assertTrue(fila['estado_operacional_fecha'])
                self.assertEqual([e['evento'] for e in fila['historial'][-2:]], ['LLAMADO A PLANTA', 'Salida hacia planta'])
                self.assertEqual(despues['total'], antes['total'])
                self.assertEqual(sum(z['ocupados'] for z in despues['zonas']), despues['total'])
                self.assertFalse(views.citacion_habilitada_operacion(camion.CI_NID))
                self.assertEqual(self.enviar_guardia(camion, guardia).status_code, 409)
                self.assertEqual(SYSLOGGER.objects.filter(EP_NID_id=empresa, LOG_CADD1=str(camion.CI_NID_id),
                    LOG_COPERACION='ENVIA_GUARDIA_PORTERIA').count(), 1)
                self.assertEqual(self.data(empresa)['camiones'][0]['historial'], fila['historial'])
                response = self.enviar_guardia(camion, porteria, porteria=True)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(self.data(empresa)['camiones'], [])
                self.assertTrue(views.citacion_habilitada_operacion(camion.CI_NID))

    def test_entrada_salida_varios_camiones_sin_duplicar_conteos(self):
        for empresa in (1, 2):
            modelo = self.camiones[empresa]
            for indice in range(1, 9):
                citacion = CITACION.objects.create(EP_NID=modelo.EP_NID, PL_NID=modelo.CI_NID.PL_NID,
                    SC_NID=modelo.CI_NID.SC_NID, CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO',
                    CI_NCUPO=indice+1, CI_FFECHACITACION=timezone.now())
                CAMION_PATIO.objects.create(EP_NID=modelo.EP_NID, CI_NID=citacion, CPA_CPATENTE=f'QA{empresa}{indice:03}',
                    CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION, US_GUARDIA_ID=self.user)
                SYSLOGGER.objects.create(EP_NID=modelo.EP_NID, US_NID=self.user,
                    LOG_COPERACION='ENVIA_GUARDIA_PORTERIA', LOG_CADD1=str(citacion.pk), LOG_FFECHAREGISTRO=timezone.now())
            data = self.data(empresa)
            gate = [fila for fila in data['camiones'] if fila['zona'] == 'entrada_salida']
            self.assertEqual([fila['cupo'] for fila in gate], list(range(1, 9)))
            self.assertEqual(len({fila['id'] for fila in data['camiones']}), 9)
            self.assertEqual(data['total'], sum(z['ocupados'] for z in data['zonas']))

    def test_piso2_reutiliza_llamado_salida_y_autorizacion_sin_duplicar(self):
        camion = self.camiones[2]
        secuencia = camion.CI_NID.SC_NID
        secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_2'
        secuencia.save(update_fields=['SE_CCODIGO'])
        self.preparar_guardia(camion)
        SYSLOGGER.objects.create(EP_NID=camion.EP_NID, US_NID=self.user,
            LOG_COPERACION='APRUEBA_AR', LOG_CADD1=str(camion.CI_NID_id), LOG_FFECHAREGISTRO=timezone.now())
        inicial = self.data(2)
        for _ in range(2):
            data = self.data(2)
            self.assertEqual(len(data['camiones']), 1)
            fila = data['camiones'][0]
            self.assertEqual(fila['estado_operacional'], 'llamado_planta')
            self.assertNotEqual(fila['zona'], 'entrada_salida')
            self.assertEqual(sum(z['ocupados'] for z in data['zonas']), 1)
        guardia = get_user_model().objects.create_user('guardia_piso2_control')
        porteria = get_user_model().objects.create_user('porteria_piso2_control')
        response = self.enviar_guardia(camion, guardia)
        self.assertEqual(response.status_code, 200, response.content)
        for _ in range(2):
            data = self.data(2)
            self.assertEqual(len(data['camiones']), 1)
            fila = data['camiones'][0]
            self.assertEqual(fila['estado_operacional'], 'salida_hacia_planta')
            self.assertEqual(fila['zona'], 'entrada_salida')
            self.assertEqual(data['total'], inicial['total'])
            self.assertFalse(views.citacion_habilitada_operacion(camion.CI_NID))
        avisos = views.NOTIFICACION.objects.filter(EP_NID_id=2,
            NOT_CURL__endswith=f'citacion={camion.CI_NID_id}').count()
        self.assertEqual(self.enviar_guardia(camion, guardia).status_code, 409)
        self.data(2)
        self.assertEqual(views.NOTIFICACION.objects.filter(EP_NID_id=2,
            NOT_CURL__endswith=f'citacion={camion.CI_NID_id}').count(), avisos)
        self.assertEqual(SYSLOGGER.objects.filter(LOG_CADD1=str(camion.CI_NID_id),
            LOG_COPERACION='ENVIA_GUARDIA_PORTERIA').count(), 1)
        self.assertEqual(self.enviar_guardia(camion, porteria, porteria=True).status_code, 200)
        self.assertTrue(views.citacion_habilitada_operacion(camion.CI_NID))
        self.assertEqual(self.data(2)['camiones'], [])

    def test_sap_manual_reutiliza_bitacora_de_etapas_y_respeta_calidad_patio(self):
        from apps.home.services import sap_manual

        camion = self.camiones[2]
        secuencia = camion.CI_NID.SC_NID
        def registrar(paso):
            SYSLOGGER.objects.create(EP_NID=camion.EP_NID, US_NID=self.user,
                LOG_CADD1=str(camion.CI_NID_id), LOG_COPERACION='SAP_MANUAL_ETAPA',
                LOG_CDESCRIPCION=paso, LOG_FFECHAREGISTRO=timezone.now())

        secuencia.SE_CCODIGO = sap_manual.VARIANTES['RECEPCION']['RECEPCION_ESTANQUE_SBH'][0]
        secuencia.save(update_fields=['SE_CCODIGO'])
        registrar(sap_manual.LLEGADA)
        self.assertEqual(self.data(2)['camiones'][0]['estado_operacional'], 'llamado_planta')
        registrar(sap_manual.GUARDIA)
        self.assertEqual(self.data(2)['camiones'][0]['zona'], 'entrada_salida')

        secuencia.SE_CCODIGO = sap_manual.VARIANTES['RECEPCION']['RECEPCION_ESTANQUE_SBH_PATIO'][0]
        secuencia.save(update_fields=['SE_CCODIGO'])
        self.assertNotEqual(self.data(2)['camiones'][0]['zona'], 'entrada_salida')
        registrar(sap_manual.PATIO_REVISION)
        self.assertEqual(self.data(2)['camiones'][0]['zona'], 'entrada_salida')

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
