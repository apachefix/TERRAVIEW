from unittest.mock import patch
from uuid import uuid4
from django.test import TransactionTestCase, RequestFactory
from django.template.loader import render_to_string
from django.utils import timezone
from apps.home import views
from apps.home.models import CITACION, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG as Log, RESULTADO_CALIDAD_OPERACION, NOTIFICACION, SYSLOGGER
from apps.home.services import muestreo_patio as mp, sbh_ruta_calidad as ruta
from apps.home.tests import test_ingreso_sap_sbh as fixtures


class RutaPatioPlantaTests(TransactionTestCase):
    crear_citacion=fixtures.IngresoSbhTests.crear_citacion
    camion=fixtures.IngresoSbhTests.camion
    etapa=fixtures.IngresoSbhTests.etapa
    derivar=fixtures.IngresoSbhTests.derivar
    setUp=fixtures.IngresoSbhTests.setUp

    def habilitar(self):
        Log.objects.create(CI_NID=self.citacion,PL_NID=self.plan,EP_NID_id=2,US_NID=self.actor,
            OPL_CPASO='Habilitar Operacion Planta',OPL_CESTADO=Log.ESTADO_COMPLETADO)
        SYSLOGGER.objects.create(US_NID=self.actor,EP_NID_id=2,LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',LOG_CADD1=str(self.citacion.pk))

    def tomar(self, resultado=''):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Muestra sintética')
        if resultado:
            mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,
                'aprobar' if resultado=='APROBADO' else 'rechazar','Decisión sintética')

    def finalizar(self, ticket=True, permiso=True):
        request=RequestFactory().post('/',{'paso':'Pesaje Entrada'})
        request.user=self.cd
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(views,'usuario_puede_acceder_operacion_planta_empresa',return_value=True), \
             patch.object(views,'usuario_puede_paso_operacion',return_value=permiso), \
             patch.object(views,'_ticket_pesaje_obligatorio_guardado',return_value=ticket):
            return views.OPERACION_PLANTA_GUARDAR_PASO(request,self.citacion.pk)

    def test_importacion_con_toma_en_patio_conserva_resultado_sin_aprobacion_ficticia(self):
        ci = self.citacion
        detalle = ci.detalle_operacional
        detalle.CDO_CTIPO_RECEPCION = 'IMPORTACION'
        detalle.save(update_fields=['CDO_CTIPO_RECEPCION'])
        # Variante histórica, sin cliente en los datos de planificación.
        ci.CI_CVARIANTE_SECUENCIA = ruta.IMPORTACION_CALIDAD_OPCIONAL
        ci.save(update_fields=['CI_CVARIANTE_SECUENCIA'])
        self.assertFalse(mp.derivacion_aplica(ci))
        self.assertTrue(mp.motivo_bloqueo(ci))
        self.tomar()
        self.assertFalse(mp.motivo_bloqueo(ci))
        self.habilitar()
        respuesta = self.finalizar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        ci.refresh_from_db()
        self.assertEqual(views.obtener_paso_activo_operacion(ci)[0], views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=ci).RCO_CESTADO, 'PENDIENTE')
        self.assertIsNone(mp.toma_actual(ci).usuario_resultado_id)
        self.client_sap.post_draft.assert_not_called()

    def test_aprobada_pasa_descarga_persistida_sin_calidad_ficticia(self):
        self.tomar('APROBADO')
        self.habilitar()
        avisos=NOTIFICACION.objects.count()
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0],'Pesaje Entrada')
        response=self.finalizar()
        self.assertEqual(response.status_code,200,response.content)
        recargada=CITACION.objects.get(pk=self.citacion.pk)
        self.assertEqual(views.obtener_paso_activo_operacion(recargada)[0],'Ciclo Descarga')
        pasos=[n for n,_ in views.obtener_pasos_operacion_citacion(recargada)[1]]
        self.assertFalse(ruta.PASOS_CALIDAD_PLANTA.intersection(pasos))
        self.assertFalse(Log.objects.filter(CI_NID=recargada,OPL_CPASO__in=ruta.PASOS_CALIDAD_PLANTA).exists())
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=recargada).exists())
        log=Log.objects.get(CI_NID=recargada,OPL_CPASO='Pesaje Entrada')
        self.assertIn('Calidad aprobada en patio',log.OPL_COBSERVACION)
        self.assertIn(str(mp.toma_actual(recargada).pk),log.OPL_COBSERVACION)
        self.assertEqual(self.finalizar().status_code,409)
        self.assertEqual(Log.objects.filter(CI_NID=recargada,OPL_CPASO='Pesaje Entrada').count(),1)
        self.assertEqual(NOTIFICACION.objects.count(),avisos)
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_json.assert_not_called()
        html=render_to_string('home/CITACION/_calidad_patio_estanque.html',{'calidad_patio_estanque':ruta.estado(recargada)})
        self.assertIn('Calidad aprobada en patio',html)
        self.assertIn(self.calidad.username,html)
        self.assertNotIn('<button',html)

    def test_pendiente_finalizada_sin_resultado_y_rechazada_bloquean(self):
        self.tomar()
        self.habilitar()
        response=self.finalizar()
        self.assertEqual(response.status_code,409,response.content)
        self.assertIn('falta el resultado',response.content.decode())
        toma=mp.toma_actual(self.citacion)
        toma.resultado='RECHAZADO'
        toma.usuario_resultado=self.calidad
        toma.fecha_resultado=timezone.now()
        toma.save(update_fields=['resultado','usuario_resultado','fecha_resultado'])
        response=self.finalizar()
        self.assertEqual(response.status_code,409,response.content)
        self.assertIn('rechaz',response.content.decode())
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion,OPL_CPASO='Pesaje Entrada').exists())
        self.assertFalse(mp.reconocer_en_planta(self.citacion,self.cd))
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())

    def test_sin_muestra_no_avanza(self):
        self.habilitar()
        self.assertEqual(self.finalizar().status_code,409)
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion,OPL_CPASO='Pesaje Entrada').exists())

    def test_no_conserva_calidad_en_planta(self):
        self.citacion.CI_BMUESTREO_PATIO=False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.habilitar()
        _,pasos=views.obtener_pasos_operacion_citacion(self.citacion)
        nombres=[n for n,_ in pasos]
        i=nombres.index('Pesaje Entrada')
        self.assertEqual(nombres[i:i+5],['Pesaje Entrada','Toma de muestra','Analisis y calidad','Resultado Calidad','Ciclo Descarga'])
        response=self.finalizar()
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(views.obtener_paso_activo_operacion(CITACION.objects.get(pk=self.citacion.pk))[0],'Toma de muestra')
        self.assertFalse(ruta.estado(self.citacion)['aplica'])

    def test_ticket_y_permiso_siguen_obligatorios(self):
        self.tomar('APROBADO')
        self.habilitar()
        self.assertEqual(self.finalizar(ticket=False).status_code,400)
        self.assertEqual(self.finalizar(permiso=False).status_code,403)
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion,OPL_CPASO='Pesaje Entrada').exists())

    def test_aprobacion_de_otro_camion_no_sirve(self):
        self.tomar('APROBADO')
        self.habilitar()
        self.truck.CPA_CPATENTE='OTRA99'
        self.truck.save(update_fields=['CPA_CPATENTE'])
        self.assertFalse(ruta.estado(self.citacion)['aprobada'])
        self.assertEqual(self.finalizar().status_code,409)


    def preparar_descarga_patio(self, borrador_confirmado=True):
        self.tomar('APROBADO')
        self.habilitar()
        self.assertEqual(self.finalizar().status_code, 200)
        views.guardar_dato_operacion_codigo(self.citacion, 'ETA3_ESTANQUE', 'TK18', self.actor)
        if borrador_confirmado:
            INGRESO_SAP_SBH.objects.create(
                CI_NID=self.citacion, clave=uuid4(),
                preparacion={'borrador_estado': 'CONFIRMADO', 'borrador_docentry': 3584},
            )
        return Log.objects.get(CI_NID=self.citacion, OPL_CPASO='Pesaje Entrada')

    def iniciar_descarga_patio(self, datos):
        request = RequestFactory().post('/', {'tipo_descarga': 'Descarga Estanque', **datos})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'usuario_puede_acceder_operacion_planta_empresa', return_value=True), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True), \
             patch.object(views, '_obtener_citacion_operacion_planta_ajax', return_value=(self.citacion, None)):
            return views.ajax_operacion_planta_iniciar_ciclo_descarga(request, self.citacion.pk)

    def test_espera_patio_desde_pesaje_sobrevive_recarga(self):
        from datetime import timedelta
        log = self.preparar_descarga_patio()
        for segundos in (60, 120):
            with patch.object(views.timezone, 'now', return_value=log.OPL_FFECHAREGISTRO + timedelta(seconds=segundos)):
                recargada = CITACION.objects.get(pk=self.citacion.pk)
                ciclo = views._payload_ciclo_descarga(recargada)
            self.assertFalse(ciclo['iniciada'])
            self.assertEqual(ciclo['espera_descarga']['inicio'], log.OPL_FFECHAREGISTRO.isoformat())
            self.assertEqual(ciclo['espera_descarga']['duracion_segundos'], segundos)
            self.assertFalse(ciclo['espera_descarga']['finalizada'])
        self.assertIsNone(views._leer_metadata_ciclo_descarga(self.citacion))

    def test_descarga_patio_sin_borrador_confirmado_no_avanza(self):
        self.preparar_descarga_patio(borrador_confirmado=False)
        respuesta = self.iniciar_descarga_patio({'sitio_descarga': 'Sitio 2', 'bomba_descarga': 'Bomba 3'})
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('Confirme el borrador SAP', respuesta.content.decode())
        self.assertIsNone(views._leer_metadata_ciclo_descarga(self.citacion))
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO='INICIA_DESCARGA').exists())
        self.client_sap.post_draft.assert_not_called()

    def test_sitio_bomba_obligatorios_y_espera_se_cierra_solo_al_iniciar(self):
        log = self.preparar_descarga_patio()
        for datos in ({}, {'sitio_descarga': 'Sitio 99', 'bomba_descarga': 'Bomba 1'},
                      {'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 99'},
                      {'sitio_descarga': 'Sitio 1', 'bomba_descarga': ''}):
            self.assertEqual(self.iniciar_descarga_patio(datos).status_code, 400)
            self.assertFalse(views._payload_ciclo_descarga(self.citacion)['espera_descarga']['finalizada'])
            self.assertIsNone(views._leer_metadata_ciclo_descarga(self.citacion))
        from datetime import timedelta
        inicio = log.OPL_FFECHAREGISTRO + timedelta(seconds=300)
        with patch.object(views.timezone, 'now', return_value=inicio):
            respuesta = self.iniciar_descarga_patio({'sitio_descarga': 'Sitio 2', 'bomba_descarga': 'Bomba 3'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        recargada = CITACION.objects.get(pk=self.citacion.pk)
        with patch.object(views.timezone, 'now', return_value=inicio + timedelta(seconds=40)):
            ciclo = views._payload_ciclo_descarga(recargada)
        self.assertTrue(ciclo['iniciada'])
        self.assertEqual(ciclo['duracion_legible'], views.formatear_duracion_operacional(timedelta(seconds=40)))
        self.assertEqual(ciclo['espera_descarga']['duracion_segundos'], 300)
        self.assertTrue(ciclo['espera_descarga']['finalizada'])
        self.assertEqual(ciclo['espera_descarga']['fin'], ciclo['inicio_descarga'])
        preparacion = views._payload_preparacion_descarga(recargada)
        self.assertEqual((preparacion['sitio_descarga'], preparacion['bomba_descarga']), ('Sitio 2', 'Bomba 3'))
        self.assertEqual(preparacion['estanque_destino'], 'TK18')
        self.assertEqual(self.iniciar_descarga_patio({}).status_code, 200)
        self.assertEqual(Log.objects.filter(CI_NID=recargada, OPL_CPASO='INICIA_DESCARGA').count(), 1)
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_fallo_de_inicio_revierte_preparacion_y_conserva_espera(self):
        self.preparar_descarga_patio()
        with patch.object(views, '_guardar_metadata_ciclo_descarga', side_effect=RuntimeError('Fallo de prueba')):
            respuesta = self.iniciar_descarga_patio({'sitio_descarga': 'Sitio 2', 'bomba_descarga': 'Bomba 3'})
        self.assertEqual(respuesta.status_code, 500)
        self.assertIsNone(views._leer_metadata_ciclo_descarga(self.citacion))
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertFalse(views._payload_ciclo_descarga(self.citacion)['espera_descarga']['finalizada'])
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO='INICIA_DESCARGA').exists())


    def test_preparacion_previa_valida_no_finaliza_espera_y_se_reutiliza(self):
        self.preparar_descarga_patio()
        views._registrar_preparacion_descarga(
            self.citacion, self.cd, 'Sitio 4', 'Bomba 5', 'TK18',
        )
        self.assertFalse(views._payload_ciclo_descarga(self.citacion)['espera_descarga']['finalizada'])
        self.assertFalse(views._payload_ciclo_descarga(self.citacion)['iniciada'])
        respuesta = self.iniciar_descarga_patio({})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        preparacion = views._payload_preparacion_descarga(CITACION.objects.get(pk=self.citacion.pk))
        self.assertEqual((preparacion['sitio_descarga'], preparacion['bomba_descarga']), ('Sitio 4', 'Bomba 5'))
