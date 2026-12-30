import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, CITACION_DETALLE_OPERACIONAL, DATO_OPERACION,
    DETALLE_SECUENCIA, EMPRESA, ETAPA, ETAPA_LOG, ITEM, MUESTREO_PATIO, NOTIFICACION,
    OPERACION_PLANTA_LOG, PERFIL, PERFIL_USUARIO, PLANIFICACION,
    RESULTADO_CALIDAD_OPERACION, SECUENCIA, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.services import muestreo_patio as mp


class MuestreoPatioTests(TestCase):
    """También se puede ejecutar transaccionalmente en QA: todos los datos se revierten."""
    @classmethod
    def setUpTestData(cls):
        sufijo = uuid.uuid4().hex[:10]
        cls.empresas = {}
        for pk, nombre in ((1, 'TERRAMAR CHILE'), (2, 'ACEITES SBH')):
            cls.empresas[pk], _ = EMPRESA.objects.get_or_create(pk=pk, defaults={
                'EP_CRAZONSOCIAL': nombre, 'EP_CRUT': f'{pk}-9',
                'EP_CBASEDATOS': 'QA', 'EP_CUSUARIOSBD': 'test', 'EP_CPORT': '5432',
            })
        cls.usuarios = {}
        for rol in ('CALIDAD', 'ASISTENTE_CD', 'ASISTENTE_RECEPCION', 'GUARDIA', 'GUARDIA_PORTERIA', 'PLAN'):
            u = get_user_model().objects.create_user(f'qa_muestreo_{rol.lower()}_{sufijo}')
            perfil, _ = PERFIL.objects.get_or_create(PR_CCODIGO=rol, defaults={
                'US_NID': u, 'PR_CNOMBRE': rol.replace('_', ' '), 'PR_BHABILITADO': True,
            })
            PERFIL_USUARIO.objects.create(US_NID=u, PR_NID=perfil, PE_BHABILITADO=True)
            USERS_EMPRESA.objects.create(US_NID=u, EP_NID=cls.empresas[2])
            cls.usuarios[rol] = u
        cls.actor = cls.usuarios['ASISTENTE_RECEPCION']
        cls.calidad = cls.usuarios['CALIDAD']
        cls.cd = cls.usuarios['ASISTENTE_CD']
        cls.sin_rol = get_user_model().objects.create_user(f'qa_muestreo_sin_rol_{sufijo}')
        USERS_EMPRESA.objects.create(US_NID=cls.sin_rol, EP_NID=cls.empresas[2])
        cls.calendario = CALENDARIO.objects.create(
            US_NID=cls.actor, EP_NID=cls.empresas[2], CA_CNOMBRE=f'Muestreo QA {sufijo}',
            CA_NDIA=30, CA_NMES=11, CA_NANO=2026, CA_NCANTIDADCUPOS=50,
        )
        cls.plan = PLANIFICACION.objects.create(
            US_NID=cls.actor, EP_NID=cls.empresas[2], CAL_NID=cls.calendario,
            PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=timezone.now(), PL_NCANTIDADCUPOS=50,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.actor, EP_NID=cls.empresas[2], SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_ESTANQUE_SBH', SE_CNOMBRE='Estanque SBH', SE_BHABILITADO=True,
        )
        cls.etapas = []
        for numero in range(1, 6):
            etapa = ETAPA.objects.create(
                US_NID=cls.actor, EP_NID=cls.empresas[2], ET_CTIPO='OPERACION',
                ET_CCODIGO=f'QA_MUESTREO_{sufijo}_{numero}', ET_CNOMBRE=f'Etapa prueba {numero}',
                ET_NCANTIDADMAXIMA=10, ET_BHABILITADO=True,
            )
            DETALLE_SECUENCIA.objects.create(
                US_NID=cls.actor, EP_NID=cls.empresas[2], SC_NID=cls.secuencia,
                ET_NID=etapa, SE_NPASO=numero, SE_BHABILITADO=True,
            )
            cls.etapas.append(etapa)
        ITEM.objects.get_or_create(pk=26, defaults={
            'EP_NID': cls.empresas[2], 'IT_CCODIGO': 'QA-MUESTREO', 'IT_CNOMBRE': 'Producto QA',
        })

    def setUp(self):
        # Toda prueba falla si por error se intenta usar un servicio externo.
        self.addCleanup(patch.stopall)
        self.http = patch('requests.sessions.Session.request', side_effect=AssertionError('HTTP externo prohibido')).start()
        self.sap = patch.object(views, 'crear_borrador_sap_recepcion_interno', side_effect=AssertionError('SAP prohibido')).start()
        self.citacion = self.crear_citacion()

    def crear_citacion(self, respuesta=True, fecha=None, secuencia=None, empresa=2):
        ci = CITACION.objects.create(
            US_NID=self.actor, EP_NID=self.empresas[empresa], PL_NID=self.plan,
            SC_NID=secuencia or self.secuencia, CI_FFECHACITACION=fecha or timezone.now(),
            CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='Insumo Programado',
            CI_BMUESTREO_PATIO=respuesta, CI_CNUMERODOCUMENTO='QA-MUESTREO',
        )
        CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=ci, EP_NID=ci.EP_NID, CDO_CORIGEN='planificacion',
            CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK18', CDO_CINSUMO='Producto QA',
        )
        return ci

    def camion(self, citacion=None, patente='QA1234', confirmado=True):
        return CAMION_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=citacion, CPA_CPATENTE=patente,
            CPA_CNOMBRE_CONDUCTOR='Prueba QA', CPA_CTIPO_DOCUMENTO='GD',
            transporte_a_cargo='CLIENTE', CPA_CTRANSPORTISTA_DECLARADO='CLIENTE',
            US_GUARDIA_ID=self.actor, US_ASOCIA_ID=self.actor if confirmado else None,
            CPA_FFECHAASOCIACION=timezone.now() if confirmado else None,
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION if citacion else CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
        )

    def finalizar(self, ci=None, camion=None):
        ci = ci or self.citacion
        camion = camion or self.camion(ci)
        if mp.derivacion_aplica(ci):
            self.derivar(ci)
        toma = mp.accionar(ci.pk, camion.pk, self.calidad, 'iniciar')
        return camion, mp.accionar(ci.pk, camion.pk, self.calidad, 'finalizar', 'Muestra identificada y tomada.')

    def derivar(self, ci=None):
        ci = ci or self.citacion
        SYSLOGGER.objects.get_or_create(
            US_NID=self.actor, EP_NID=self.empresas[2],
            LOG_COPERACION=mp.EVENTO_DERIVACION, LOG_CADD1=str(ci.pk),
        )

    def log(self, paso, ci=None):
        ci = ci or self.citacion
        return OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.cd, EP_NID=ci.EP_NID, PL_NID=ci.PL_NID, CI_NID=ci,
            OPL_CPASO=paso, OPL_CPERFIL_RESPONSABLE='ASISTENTE C D',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )

    def etapa(self, numero, ci=None):
        ci = ci or self.citacion
        ETAPA_LOG.objects.create(
            CI_NID=ci, EP_NID=ci.EP_NID, SC_NID=ci.SC_NID, ET_NID=self.etapas[numero-1],
            EL_FFECHAINICIO=timezone.now(), US_INICIO_ID=self.actor,
        )

    def request(self, funcion, usuario, data=None, ci=None):
        request = RequestFactory().post('/', data or {})
        request.user = usuario
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return funcion(request, (ci or self.citacion).pk)

    def usar_prosesa(self, piso):
        self.secuencia.SE_CCODIGO = f'RECEPCION_PROSESA_PISO_{piso}'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion = CITACION.objects.select_related('SC_NID', 'PL_NID').get(pk=self.citacion.pk)

    def envio_porteria(self, ci=None):
        ci = ci or self.citacion
        SYSLOGGER.objects.create(US_NID=self.actor, EP_NID=self.empresas[2],
                                 LOG_COPERACION='ENVIA_GUARDIA_PORTERIA', LOG_CADD1=str(ci.pk))

    def test_respuesta_explicita(self):
        for valor in (None, '', 'Seleccione', 'arbitrario', 1, 0):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                mp.normalizar_respuesta(valor)
        self.assertIs(mp.normalizar_respuesta(False), False)
        self.assertIs(mp.normalizar_respuesta('No'), False)
        self.assertIs(mp.normalizar_respuesta('Sí'), True)

    def test_programada_y_camion_sin_asociar_no_activan(self):
        self.camion()
        self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))
        self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(NOTIFICACION.objects.filter(NOT_CCONTENIDO__contains=f'#{self.citacion.pk};').exists())
        self.assertFalse(any(f['citacion'].pk == self.citacion.pk for f in mp.filas_bandeja()))

    def test_asociacion_tecnica_sin_confirmacion_no_activa(self):
        self.camion(self.citacion, confirmado=False)
        self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))

    def test_aviso_calidad_e_inicio_idempotentes(self):
        camion = self.camion(self.citacion)
        self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))
        self.derivar()
        a = mp.asegurar_disponibilidad(self.citacion, self.actor)
        b = mp.asegurar_disponibilidad(self.citacion, self.actor)
        self.assertEqual(a.pk, b.pk)
        mp.notificar_derivacion(self.citacion, self.actor)
        mp.notificar_derivacion(self.citacion, self.actor)
        avisos = NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.calidad, NOT_CURL__contains=f'citacion={self.citacion.pk}')
        self.assertEqual(avisos.count(), 1)
        avisos.update(NOT_BREAD=True)
        primero = mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
        segundo = mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
        self.assertEqual(primero.inicio, segundo.inicio)
        self.assertEqual(avisos.count(), 1)
        self.assertTrue(mp.motivo_bloqueo(self.citacion))

    def test_asociacion_habitual_activa_aviso_solo_despues_de_persistir(self):
        camion = self.camion()
        self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).exists())
        views._asociar_camion_patio_a_citacion(
            camion=camion, citacion=self.citacion, usuario=self.actor,
            empresa=self.empresas[2], origen='ASOCIACION_MANUAL',
        )
        camion.refresh_from_db()
        self.assertEqual(camion.CI_NID_id, self.citacion.pk)
        self.assertIsNone(mp.toma_actual(self.citacion))
        self.derivar()
        mp.notificar_derivacion(self.citacion, self.actor)
        self.assertIsNotNone(mp.toma_actual(self.citacion))
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.calidad, NOT_CURL__contains=f'citacion={self.citacion.pk}').count(), 1)

    def test_derivacion_recepcion_a_calidad_y_toma_sin_avance(self):
        camion = self.camion(self.citacion)
        camion.CPA_CNUMERO_GUIA = 'GUIA-TEST'
        camion.save(update_fields=['CPA_CNUMERO_GUIA'])
        self.etapa(2)
        self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))
        self.assertFalse(any(f['citacion'].pk == self.citacion.pk for f in mp.filas_bandeja()))
        self.assertFalse(NOTIFICACION.objects.filter(NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())

        payload = {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'}
        with patch.object(views, 'requiere_ruta_transportista_revision', return_value=False), \
                self.captureOnCommitCallbacks(execute=True):
            respuesta = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor, payload)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        historial = SYSLOGGER.objects.get(LOG_COPERACION=mp.EVENTO_DERIVACION,
                                          LOG_CADD1=str(self.citacion.pk))
        self.assertEqual(historial.US_NID_id, self.actor.pk)
        self.assertIsNotNone(historial.LOG_FFECHAREGISTRO)
        self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, self.etapas[1].pk)
        self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='APRUEBA_AR',
                                                   LOG_CADD1=str(self.citacion.pk)).exists())
        toma = mp.toma_actual(self.citacion)
        self.assertIsNotNone(toma)
        self.assertIsNone(toma.inicio)
        aviso = NOTIFICACION.objects.get(USER_RECEIVER_ID=self.calidad,
                                         NOT_CURL__contains=f'citacion={self.citacion.pk}')
        self.assertIn('Muestreo en patio pendiente', aviso.NOT_CCONTENIDO)
        self.assertIn('GUIA-TEST', aviso.NOT_CCONTENIDO)
        self.assertIn('Producto QA', aviso.NOT_CCONTENIDO)
        self.assertFalse(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd,
                                                      NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())
        self.client.force_login(self.calidad)
        bandeja = self.client.get(aviso.NOT_CURL)
        self.assertEqual(bandeja.status_code, 200)
        self.assertContains(bandeja, 'muestreo-enfocado')
        self.assertContains(bandeja, 'Pendiente de toma')
        self.assertContains(bandeja, 'GUIA-TEST')
        self.assertNotContains(bandeja, 'class="muestreo-contador"')
        url = reverse('muestreo_patio_accion', args=[self.citacion.pk]) + '?_empresa_id=2'
        self.assertEqual(self.client.post(url, {'accion': 'iniciar', 'camion_id': camion.pk}).status_code, 200)
        toma_iniciada = MUESTREO_PATIO.objects.get(CI_NID=self.citacion)
        bandeja_activa = self.client.get(aviso.NOT_CURL)
        self.assertContains(bandeja_activa, 'Toma en curso')
        self.assertContains(bandeja_activa, 'Tiempo transcurrido')
        self.assertContains(bandeja_activa, 'class="muestreo-contador"')
        self.assertContains(bandeja_activa, timezone.localtime(toma_iniciada.inicio, mp.ZONA).strftime('%Y-%m-%dT%H:%M:%S'))
        self.assertContains(self.client.get(aviso.NOT_CURL), 'class="muestreo-contador"')
        self.assertEqual(self.client.post(url, {'accion': 'finalizar', 'camion_id': camion.pk,
                                                'comentario': 'Tomada'}).status_code, 200)
        self.assertEqual(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).count(), 1)
        bandeja_final = self.client.get(aviso.NOT_CURL)
        self.assertContains(bandeja_final, 'Pendiente de resultado')
        self.assertNotContains(bandeja_final, 'class="muestreo-contador"')
        aviso.refresh_from_db()
        self.assertTrue(aviso.NOT_BREAD)
        self.client.force_login(self.actor)
        modal = self.client.get(reverse('pla_citacion_revision_asistente', args=[self.citacion.pk]) + '?_empresa_id=2')
        self.assertEqual(modal.status_code, 200, modal.content)
        self.assertEqual(modal.json()['apertura_lote']['estado_muestra'], 'Finalizada')
        self.assertTrue(modal.json()['derivado_calidad_muestreo'])
        self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, self.etapas[1].pk)
        self.assertFalse(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd,
                                                      NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())
        self.sap.assert_not_called()

    def test_listado_usa_destino_del_modal_y_flecha_conserva_enlace(self):
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        expresion = "{{ object.47.accion_validacion_revision_display|default:'Validar y enviar a Asistente_C_D' }}"
        self.assertEqual(source.count(expresion), 4)  # Título y tarjeta para Recepción y superusuario.
        inicio = source.index('<div>{% if object.47.es_new_jersey_p3 %}')
        fragmento = Template(source[inicio:source.index('</div>', inicio) + len('</div>')])
        botones = re.findall(r'<button\b[^>]*\bjs-avanzar-asistente\b[^>]*>', source, re.S)
        self.assertEqual(len(botones), 2)
        self.assertTrue(all('onclick="openRevisionAsistenteModal({{ object.0 }})"' in boton
                            for boton in botones))
        flecha = Template(botones[0])

        def texto(citacion):
            fila = [''] * 48
            fila[0] = citacion.pk
            fila[47] = views.presentacion_destino_revision_preoperacional(citacion)
            return fragmento.render(Context({'object': fila}))

        self.assertIn('Validar y enviar a Calidad para muestreo', texto(self.citacion))
        fila = [''] * 48
        fila[0] = self.citacion.pk
        fila[47] = views.presentacion_destino_revision_preoperacional(self.citacion)
        flecha_calidad = flecha.render(Context({'object': fila}))
        self.assertIn(f'openRevisionAsistenteModal({self.citacion.pk})', flecha_calidad)
        self.assertIn('title="Validar y enviar a Calidad para muestreo"', flecha_calidad)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.assertIn('Validar y enviar a Asistente_C_D', texto(self.citacion))
        fila[47] = views.presentacion_destino_revision_preoperacional(self.citacion)
        flecha_cd = flecha.render(Context({'object': fila}))
        self.assertIn(f'openRevisionAsistenteModal({self.citacion.pk})', flecha_cd)
        self.assertIn('title="Validar y enviar a Asistente_C_D"', flecha_cd)

    def test_tarjeta_enviada_usa_evento_y_estado_real_para_ambos_destinos(self):
        camion_calidad = self.camion(self.citacion)
        self.etapa(2)
        enviado_calidad = timezone.now()
        evento_calidad = SYSLOGGER.objects.create(
            US_NID=self.actor, EP_NID=self.empresas[2], LOG_COPERACION=mp.EVENTO_DERIVACION,
            LOG_CADD1=str(self.citacion.pk), LOG_FFECHAREGISTRO=enviado_calidad,
        )
        sin_muestreo = self.crear_citacion(respuesta=False)
        self.camion(sin_muestreo, patente='QA5678')
        self.etapa(2, ci=sin_muestreo)
        enviado_cd = timezone.now() + timedelta(minutes=1)
        SYSLOGGER.objects.create(
            US_NID=self.cd, EP_NID=self.empresas[2], LOG_COPERACION='APRUEBA_AR',
            LOG_CADD1=str(sin_muestreo.pk), LOG_FFECHAREGISTRO=enviado_cd,
        )
        self.client.force_login(self.actor)
        with patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            respuesta = self.client.get(
                reverse('pla_listone', args=[self.plan.pk])
                + '?_empresa_id=2&tipo=RECEPCION&flujo=INGRESO_MERCADERIA'
            )
        self.assertEqual(respuesta.status_code, 200)
        filas = {fila[0]: fila for fila in respuesta.context['recepciones']}
        calidad = filas[self.citacion.pk]
        cd = filas[sin_muestreo.pk]
        self.assertEqual(calidad[47]['responsable_preoperacional_display'], 'Calidad para muestreo')
        self.assertEqual(calidad[47]['estado_muestreo_envio'], 'Pendiente de toma')
        self.assertEqual(calidad[19], self.actor.username)
        self.assertEqual(calidad[20], enviado_calidad)
        self.assertEqual(cd[47]['responsable_preoperacional_display'], 'Asistente_C_D')
        self.assertFalse(cd[47]['envio_revision_a_calidad'])
        self.assertEqual(cd[19], self.cd.username)
        self.assertEqual(cd[20], enviado_cd)
        html = respuesta.content.decode('utf-8')
        self.assertIn('Enviado a Calidad para muestreo', html)
        self.assertIn('Muestreo: Pendiente de toma', html)
        self.assertIn('Enviado a Asistente_C_D', html)
        self.assertIn(f'Etapa: {cd[5]}', html)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        with patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            recarga = self.client.get(
                reverse('pla_listone', args=[self.plan.pk])
                + '?_empresa_id=2&tipo=RECEPCION&flujo=INGRESO_MERCADERIA'
            )
        fila_recargada = next(fila for fila in recarga.context['recepciones'] if fila[0] == self.citacion.pk)
        self.assertEqual(fila_recargada[47]['responsable_preoperacional_display'], 'Calidad para muestreo')
        self.assertEqual(fila_recargada[47]['estado_muestreo_envio'], 'Pendiente de toma')
        toma = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=self.citacion, CPA_NID=camion_calidad,
            patente=mp.patente_actual(camion_calidad), inicio=timezone.now(), usuario_inicio=self.calidad,
        )
        self.assertEqual(views.presentacion_envio_revision_registrada(
            self.citacion, evento_calidad)['estado_muestreo_envio'], 'En curso')
        toma.termino = timezone.now()
        toma.usuario_termino = self.calidad
        toma.save(update_fields=['termino', 'usuario_termino'])
        self.assertEqual(views.presentacion_envio_revision_registrada(
            self.citacion, evento_calidad)['estado_muestreo_envio'], 'Pendiente de resultado')
        self.assertFalse(NOTIFICACION.objects.filter(NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())
        self.sap.assert_not_called()

    def test_derivacion_bloquea_ruta_antigua_permisos_y_reintento(self):
        camion = self.camion(self.citacion)
        antecedente = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=self.citacion, CPA_NID=camion,
            patente=mp.patente_actual(camion),
        )
        aviso_anterior = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.actor, USER_RECEIVER_ID=self.calidad, EP_NID=self.empresas[2],
            NOT_CCONTENIDO='Muestreo en patio disponible.',
            NOT_CURL=reverse('muestreo_patio_bandeja') + f'?_empresa_id=2&citacion={self.citacion.pk}',
            NOT_BHABILITADO=False,
            NOT_BREAD=True,
        )
        en_etapa_anterior = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                         {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'})
        self.assertEqual(en_etapa_anterior.status_code, 409)
        self.etapa(2)
        with patch.object(views, 'requiere_ruta_transportista_revision', return_value=False):
            directo = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                   {'peso_informado_guia': '25000'})
            ajeno = self.request(views.APROBAR_CAMION_ASISTENTE, self.cd,
                                 {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'})
            self.assertEqual(directo.status_code, 409)
            self.assertEqual(ajeno.status_code, 403)
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION=mp.EVENTO_DERIVACION,
                                                       LOG_CADD1=str(self.citacion.pk)).exists())
            with self.captureOnCommitCallbacks(execute=True):
                primero = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                       {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'})
                segundo = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                       {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'})
        self.assertEqual(primero.status_code, 200, primero.content)
        self.assertEqual(segundo.status_code, 200, segundo.content)
        self.assertTrue(json.loads(segundo.content)['reused'])
        self.assertEqual(SYSLOGGER.objects.filter(LOG_COPERACION=mp.EVENTO_DERIVACION,
                                                   LOG_CADD1=str(self.citacion.pk)).count(), 1)
        self.assertEqual(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertTrue(MUESTREO_PATIO.objects.filter(pk=antecedente.pk).exists())
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.calidad,
                                                     NOT_CURL__contains=f'citacion={self.citacion.pk}').count(), 1)
        aviso_anterior.refresh_from_db()
        self.assertIn('Muestreo en patio pendiente', aviso_anterior.NOT_CCONTENIDO)
        self.assertTrue(aviso_anterior.NOT_BHABILITADO)
        self.assertFalse(aviso_anterior.NOT_BREAD)

    def test_aviso_fallido_no_oculta_pendiente_y_queda_registrado(self):
        self.camion(self.citacion)
        self.etapa(2)
        with patch.object(views, 'requiere_ruta_transportista_revision', return_value=False), \
                patch.object(mp, 'notificar_derivacion', side_effect=RuntimeError('falla sintética')), \
                self.captureOnCommitCallbacks(execute=True):
            respuesta = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                     {'destino_revision': 'calidad_muestreo', 'peso_informado_guia': '25000'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(any(f['citacion'].pk == self.citacion.pk and f['estado'] == 'Pendiente de toma'
                            for f in mp.filas_bandeja()))
        self.assertTrue(SYSLOGGER.objects.filter(LOG_COPERACION='DERIVA_CAL_AVISO_ERROR',
                                                  LOG_CADD1=str(self.citacion.pk)).exists())

    def test_sin_muestreo_no_genera_pendiente_de_calidad(self):
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.camion(self.citacion)
        self.etapa(2)
        with patch.object(views, 'requiere_ruta_transportista_revision', return_value=False):
            respuesta = self.request(views.APROBAR_CAMION_ASISTENTE, self.actor,
                                     {'peso_informado_guia': '25000'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.calidad,
                                                     NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())

    def test_finalizar_comentario_y_aviso_cd_unicos_sin_avance(self):
        camion = self.camion(self.citacion)
        self.derivar()
        mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
        with self.assertRaises(ValueError):
            mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'finalizar', '  ')
        _, toma = self.finalizar(camion=camion)
        otra = mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'finalizar', 'No sobrescribir')
        self.assertEqual(toma.termino, otra.termino)
        self.assertEqual(otra.comentario, 'Muestra identificada y tomada.')
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd, NOT_CURL__contains=f'evento=muestreo_patio_{toma.pk}').count(), 0)
        self.assertIn('Pendiente de resultado', mp.motivo_bloqueo(self.citacion))
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())
        self.sap.assert_not_called()

    def test_no_finaliza_sin_inicio(self):
        camion = self.camion(self.citacion)
        with self.assertRaises(ValueError):
            mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'finalizar', 'Comentario')

    def test_permiso_estricto_y_menu_sin_otras_acciones(self):
        self.client.force_login(self.calidad)
        response = self.client.get(reverse('muestreo_patio_bandeja') + '?_empresa_id=2')
        self.assertEqual(response.status_code, 200)
        request = response.wsgi_request
        menu = render_to_string('includes/component-navbar-inner.html', {'request': request})
        self.assertIn('Ingreso de cami&oacute;n', menu)
        self.assertIn(reverse('muestreo_patio_bandeja'), menu)
        self.assertIn(reverse('camiones_patio_control'), menu)
        self.assertTrue(views.usuario_puede_ver_control_camion_patio_empresa(self.calidad, 2))
        rutas_menu = [href.split('?', 1)[0] for href in re.findall(r'href="([^"]+)"', menu)]
        for ruta in ('camiones_patio_list', 'camiones_patio_registrar', 'pla_listall'):
            self.assertNotIn(reverse(ruta), rutas_menu)
        self.assertFalse(views.usuario_puede_revisar_camion_patio_empresa(self.calidad, 2))
        with patch.object(views, '_serializar_camiones_control_patio', return_value=[]), \
             patch.object(views, '_salidas_autorizadas_control_patio', return_value=[]), \
             patch.object(views, '_generar_base_control_patio', return_value=''):
            self.assertEqual(self.client.get(reverse('camiones_patio_control') + '?_empresa_id=2').status_code, 200)
            self.assertEqual(self.client.get(reverse('camiones_patio_control_data') + '?_empresa_id=2').status_code, 200)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(reverse('muestreo_patio_bandeja') + '?_empresa_id=2').status_code, 403)
        self.assertEqual(self.client.post(reverse('muestreo_patio_accion', args=[self.citacion.pk]) + '?_empresa_id=2', {'accion': 'iniciar'}).status_code, 403)
        with self.assertRaises(PermissionError):
            mp.accionar(self.citacion.pk, 1, self.sin_rol, 'iniciar')

    def test_otros_roles_solo_consultan_calidad(self):
        camion = self.camion(self.citacion)
        for rol in ('ASISTENTE_CD', 'ASISTENTE_RECEPCION', 'GUARDIA', 'GUARDIA_PORTERIA', 'PLAN'):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuarios[rol])
                response = self.client.get(reverse('muestreo_patio_bandeja') + '?_empresa_id=2')
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('Solo consulta', html)
                self.assertNotIn('class="muestreo-accion"', html)
                self.assertNotIn('Iniciar toma de muestra', html)
                self.assertNotIn('Finalizar toma de muestra', html)
                menu = render_to_string('includes/component-navbar-inner.html', {'request': response.wsgi_request})
                self.assertIn(reverse('muestreo_patio_bandeja'), menu)
                accion = self.client.post(reverse('muestreo_patio_accion', args=[self.citacion.pk]) + '?_empresa_id=2',
                                         {'accion': 'iniciar', 'camion_id': camion.pk})
                self.assertEqual(accion.status_code, 403)
        self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).exists())

    def test_calidad_empresa_ajena_no_tiene_acceso(self):
        USERS_EMPRESA.objects.filter(US_NID=self.calidad, EP_NID_id=2).delete()
        USERS_EMPRESA.objects.create(US_NID=self.calidad, EP_NID_id=1)
        self.client.force_login(self.calidad)
        self.assertEqual(self.client.get(reverse('muestreo_patio_bandeja') + '?_empresa_id=2').status_code, 403)
        self.assertFalse(mp.puede_calidad(self.calidad, 1))

    def test_acciones_autenticadas_y_doble_post(self):
        camion = self.camion(self.citacion)
        self.derivar()
        self.client.force_login(self.calidad)
        url = reverse('muestreo_patio_accion', args=[self.citacion.pk]) + '?_empresa_id=2'
        self.assertEqual(self.client.get(url).status_code, 405)
        for accion in ('iniciar', 'iniciar', 'finalizar', 'finalizar'):
            result = self.client.post(url, {'accion': accion, 'camion_id': camion.pk, 'comentario': 'Correcto'})
            self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).count(), 1)

    def test_abierta_sigue_visible_al_cambiar_dia_y_zona(self):
        self.citacion.CI_FFECHACITACION = timezone.now() - timedelta(days=2)
        self.citacion.save(update_fields=['CI_FFECHACITACION'])
        camion = self.camion(self.citacion)
        self.derivar()
        toma = mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
        with timezone.override('Asia/Tokyo'):
            filas = mp.filas_bandeja()
        self.assertTrue(any(f['toma'] and f['toma'].pk == toma.pk for f in filas))

    def test_fecha_prevista_usa_limites_de_santiago(self):
        ahora = datetime.fromisoformat('2026-12-01T01:00:00+00:00')
        self.citacion.CI_FFECHACITACION = ahora
        self.citacion.save(update_fields=['CI_FFECHACITACION'])
        self.derivar()
        with patch.object(mp.timezone, 'now', return_value=ahora), timezone.override('Asia/Tokyo'):
            self.assertTrue(any(f['citacion'].pk == self.citacion.pk for f in mp.filas_bandeja()))

    def test_otro_camion_no_hereda_toma_y_conserva_antecedente(self):
        camion, toma = self.finalizar()
        camion.CPA_CESTADO = CAMION_PATIO.ESTADO_CANCELADO
        camion.save(update_fields=['CPA_CESTADO'])
        nuevo = self.camion(self.citacion, 'QA5678')
        mp.asegurar_disponibilidad(self.citacion, self.actor)
        self.assertTrue(mp.motivo_bloqueo(self.citacion))
        self.assertEqual(mp.toma_actual(self.citacion).CPA_NID_id, nuevo.pk)
        self.assertTrue(MUESTREO_PATIO.objects.filter(pk=toma.pk, termino__isnull=False).exists())

    def test_cambio_patente_mismo_registro_no_hereda_toma(self):
        camion, toma = self.finalizar()
        camion.CPA_CPATENTE = 'QA9988'
        camion.save(update_fields=['CPA_CPATENTE'])
        nueva = mp.asegurar_disponibilidad(self.citacion, self.actor)
        self.assertNotEqual(toma.pk, nueva.pk)
        self.assertTrue(mp.motivo_bloqueo(self.citacion))

    def test_cancelada_o_ingresada_no_permite_iniciar(self):
        camion = self.camion(self.citacion)
        self.log('Habilitar Operacion Planta')
        with self.assertRaises(ValueError):
            mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).delete()
        camion.CPA_CESTADO = CAMION_PATIO.ESTADO_CANCELADO
        camion.save(update_fields=['CPA_CESTADO'])
        with self.assertRaises(ValueError):
            mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')

    def test_cd_y_porteria_bloqueados_pendiente_y_en_curso(self):
        camion = self.camion(self.citacion)
        self.derivar()
        self.etapa(3)
        for en_curso in (False, True):
            if en_curso:
                mp.accionar(self.citacion.pk, camion.pk, self.calidad, 'iniciar')
            for funcion, usuario in ((views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA, self.cd),
                                     (views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'])):
                response = self.request(funcion, usuario)
                self.assertEqual(response.status_code, 409, response.content)
                self.assertIn('Muestreo', json.loads(response.content)['message'])
        self.assertFalse(SYSLOGGER.objects.filter(LOG_CADD1=str(self.citacion.pk), LOG_COPERACION__in=['ENVIA_CD_NEXT', 'AUTORIZA_INGRESO_PLANTA']).exists())

    def test_cd_finalizada_permanece_bloqueada_hasta_definir_continuidad(self):
        self.finalizar()
        self.etapa(3)
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '12.5', self.actor)
        with patch.object(views, 'requiere_ruta_transportista_revision', return_value=False):
            response = self.request(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA, self.cd, {'documentos_revisados': '1'})
        self.assertEqual(response.status_code, 409, response.content)
        self.assertFalse(SYSLOGGER.objects.filter(LOG_CADD1=str(self.citacion.pk), LOG_COPERACION='ENVIA_CD_NEXT').exists())
        self.sap.assert_not_called()

    def test_piso_2_null_y_si_residual_fuera_de_bandeja_avisos_y_acciones(self):
        self.usar_prosesa(2)
        camion = self.camion(self.citacion)
        # Antecedente existente: se conserva incluso abierto, pero no activa el flujo.
        anterior = MUESTREO_PATIO.objects.create(
            EP_NID=self.empresas[2], CI_NID=self.citacion, CPA_NID=camion,
            patente=mp.patente_actual(camion), inicio=timezone.now(), usuario_inicio=self.calidad,
        )
        self.client.force_login(self.calidad)
        url = reverse('muestreo_patio_accion', args=[self.citacion.pk]) + '?_empresa_id=2'
        for valor in (None, True):
            with self.subTest(marca=valor):
                self.citacion.CI_BMUESTREO_PATIO = valor
                self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
                self.assertFalse(mp.en_alcance(self.citacion))
                self.assertFalse(mp.requiere(self.citacion))
                self.assertEqual(mp.motivo_bloqueo(self.citacion), '')
                self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))
                self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
                self.assertFalse(any(f['citacion'].pk == self.citacion.pk for f in mp.filas_bandeja()))
                for accion in ('iniciar', 'finalizar'):
                    response = self.client.post(url, {'accion': accion, 'camion_id': camion.pk, 'comentario': 'No corresponde'})
                    self.assertEqual(response.status_code, 409, response.content)
                self.citacion.refresh_from_db()
                self.assertIs(self.citacion.CI_BMUESTREO_PATIO, valor)
        anterior.refresh_from_db()
        self.assertIsNone(anterior.termino)
        self.assertEqual(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertFalse(NOTIFICACION.objects.filter(NOT_CURL__contains=f'citacion={self.citacion.pk}').exists())

    def test_piso_2_sin_muestreo_conserva_validaciones_normales_porteria(self):
        self.usar_prosesa(2)
        for valor in (None, True):
            with self.subTest(marca=valor):
                ci = self.crear_citacion(respuesta=valor)
                self.camion(ci, patente=f'QA{ci.pk}')
                denegado = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.sin_rol, ci=ci)
                self.assertEqual(denegado.status_code, 403)
                guardia_pendiente = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA'], ci=ci)
                self.assertEqual(guardia_pendiente.status_code, 400)
                self.assertIn('Asistente Recepcion', json.loads(guardia_pendiente.content)['message'])
                previo = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'], ci=ci)
                self.assertEqual(previo.status_code, 400)
                self.assertIn('aun no fue enviada', json.loads(previo.content)['message'])
                ETAPA_LOG.objects.create(CI_NID=ci, EP_NID=ci.EP_NID, SC_NID=ci.SC_NID,
                    ET_NID=self.etapas[2], US_INICIO_ID=self.actor, EL_FFECHAINICIO=timezone.now())
                SYSLOGGER.objects.create(US_NID=self.actor, EP_NID=ci.EP_NID,
                    LOG_COPERACION='APRUEBA_AR', LOG_CADD1=str(ci.pk))
                enviado = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA'], ci=ci)
                self.assertEqual(enviado.status_code, 200, enviado.content)
                autorizado = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'], ci=ci)
                self.assertEqual(autorizado.status_code, 200, autorizado.content)
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(CI_NID=ci, OPL_CPASO='Habilitar Operacion Planta').exists())
                repetido = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'], ci=ci)
                self.assertEqual(repetido.status_code, 409)
                self.assertIn('ya fue autorizado', json.loads(repetido.content)['message'])
                self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=ci).exists())
                self.assertFalse(NOTIFICACION.objects.filter(NOT_CURL__contains=f'evento=muestreo_patio_').exists())

    def test_piso_1_si_exige_camion_vigente_y_reconoce_sin_segunda_muestra(self):
        self.usar_prosesa(1)
        camion, anterior = self.finalizar()
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.calidad, NOT_CURL__contains=f'citacion={self.citacion.pk}').count(), 1)
        camion.CPA_CESTADO = CAMION_PATIO.ESTADO_CANCELADO
        camion.save(update_fields=['CPA_CESTADO'])
        nuevo = self.camion(self.citacion, patente='QA5678')
        self.envio_porteria()
        pendiente = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'])
        self.assertEqual(pendiente.status_code, 409)
        _, actual = self.finalizar(camion=nuevo)
        self.assertNotEqual(anterior.pk, actual.pk)
        autorizado = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'])
        self.assertEqual(autorizado.status_code, 200, autorizado.content)
        self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
        self.log('Pesaje Entrada')
        self.assertTrue(mp.reconocer_en_planta(self.citacion, self.cd))
        self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_PROSESA_DEPOSITAR_PISO_1)
        muestra = OPERACION_PLANTA_LOG.objects.get(CI_NID=self.citacion, OPL_CPASO='Toma de muestra')
        self.assertIn(f'Registro #{actual.pk}', muestra.OPL_COBSERVACION)
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())
        self.sap.assert_not_called()

    def test_piso_1_no_conserva_toma_en_planta(self):
        self.usar_prosesa(1)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.camion(self.citacion)
        self.assertIsNone(mp.asegurar_disponibilidad(self.citacion, self.actor))
        self.envio_porteria()
        autorizado = self.request(views.ENVIAR_GUARDIA_PORTERIA, self.usuarios['GUARDIA_PORTERIA'])
        self.assertEqual(autorizado.status_code, 200, autorizado.content)
        self.log('Pesaje Entrada')
        self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Toma de muestra')
        inicio = self.request(views.ajax_operacion_planta_registrar_accion_toma_muestra, self.cd)
        self.assertEqual(inicio.status_code, 200, inicio.content)
        fin = self.request(views.OPERACION_PLANTA_GUARDAR_PASO, self.cd, {'paso': 'Toma de muestra'})
        self.assertEqual(fin.status_code, 200, fin.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_PROSESA_DEPOSITAR_PISO_1)
        self.assertFalse(MUESTREO_PATIO.objects.filter(CI_NID=self.citacion).exists())

    def test_estanque_sin_resultado_no_fabrica_calidad_en_planta(self):
        _, toma = self.finalizar()
        self.log('Habilitar Operacion Planta')
        SYSLOGGER.objects.create(US_NID=self.actor, EP_NID=self.empresas[2], LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.citacion.pk))
        self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())
        self.log('Pesaje Entrada')
        self.assertFalse(mp.reconocer_en_planta(self.citacion, self.cd))
        logs = OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Toma de muestra')
        self.assertEqual(logs.count(), 0)
        self.assertFalse(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Resultado Calidad').exists())
        self.sap.assert_not_called()

    def test_cierre_pesaje_patio_aprobado_va_a_descarga(self):
        self.etapa(2)
        camion, toma = self.finalizar()
        mp.accionar(self.citacion.pk,camion.pk,self.calidad,'aprobar','Apta')
        self.log('Habilitar Operacion Planta')
        SYSLOGGER.objects.create(US_NID=self.actor, EP_NID=self.empresas[2], LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.citacion.pk))
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), patch.object(
            views, 'usuario_puede_paso_operacion', return_value=True,
        ):
            response = self.request(views.OPERACION_PLANTA_GUARDAR_PASO, self.cd, {'paso': 'Pesaje Entrada'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Ciclo Descarga')
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Toma de muestra').count(), 0)
        self.sap.assert_not_called()

    def test_no_historicos_empresa1_transferencia_servicios_sin_cambios(self):
        for valor in (None, False):
            ci = self.crear_citacion(respuesta=valor)
            self.camion(ci, f'QA{ci.pk}')
            self.assertEqual(mp.motivo_bloqueo(ci), '')
            self.assertIsNone(mp.asegurar_disponibilidad(ci, self.actor))
            self.assertFalse(mp.reconocer_en_planta(ci, self.cd))
        ci = self.crear_citacion(empresa=1)
        self.assertFalse(mp.requiere(ci))
        for codigo in ('RECEPCION_TRANSFERENCIA_SBH', 'RECEPCION_SERVICIO', 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA'):
            self.secuencia.SE_CCODIGO = codigo
            self.secuencia.save(update_fields=['SE_CCODIGO'])
            ci = CITACION.objects.select_related('SC_NID').get(pk=self.citacion.pk)
            self.assertFalse(mp.requiere(ci))

    def test_creacion_multiple_si_no_y_vacio_en_django(self):
        # Las nuevas recepciones SBH conservan No aun fuera de Estanque.
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        base = dict(fecha_llegada=timezone.localdate().isoformat(), tipo_operacion='RECEPCION',
                    tipo_origen_recepcion='NACIONAL', flujo='INGRESO_MERCADERIA',
                    secuencia_id=self.secuencia.pk, almacen_destino='SBH', estanque_destino='TK18',
                    codigo='QA-MUESTREO', insumo='Producto QA', pedido='12345', sap_opor_id='777',
                    docentry='777', line_num='0', proveedor='manual:Proveedor QA')
        def crear(items):
            req = RequestFactory().post('/crear-planificacion-citacion/', {
                'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps(items),
            })
            req.user = self.usuarios['PLAN']
            with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
                views, 'consultar_saldo_linea_pedido_sap', return_value={
                    'DocStatus': 'O', 'DocEntry': 777, 'DocNum': 12345,
                    'LineNum': 0, 'ItemCode': 'QA-MUESTREO', 'OpenQty': '12.5',
                }
            ):
                return views.CREAR_PLANIFICACION_CITACION(req)
        response = crear([base, {**base, 'muestreo_patio': 'Si'}, {**base, 'muestreo_patio': 'No'}])
        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertTrue(payload['success'], response.content)
        self.assertEqual([CITACION.objects.get(pk=pk).CI_BMUESTREO_PATIO for pk in payload['citaciones']], [False, False, False])
