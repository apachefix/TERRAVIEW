from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO,
    CITACION,
    DETALLE_SECUENCIA,
    EMPRESA,
    ETAPA,
    ETAPA_LOG,
    NOTIFICACION,
    PERFIL,
    PERFIL_USUARIO,
    PLANIFICACION,
    SECUENCIA,
    SYSLOGGER,
    USERS_EMPRESA,
)


class NotificacionesAsistenteCdTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sender = get_user_model().objects.create_user('emisor_ar_test')
        cls.empresa_sbh = cls._crear_empresa(2, 'ACEITES SBH')
        cls.empresa_ajena = cls._crear_empresa(1, 'TERRAMAR CHILE')
        cls.perfil_cd = PERFIL.objects.create(
            US_NID=cls.sender,
            PR_CCODIGO='ASISTENTE_CD',
            PR_CNOMBRE='ASISTENTE CD',
            PR_BHABILITADO=True,
        )
        cls.asistentes = []
        for username in ('JSPISSINI', 'NLOUZAS', 'PINOSTROZA', 'SGACITUA'):
            usuario = get_user_model().objects.create_user(username)
            PERFIL_USUARIO.objects.create(
                US_NID=usuario,
                PR_NID=cls.perfil_cd,
                PE_BHABILITADO=True,
            )
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=cls.empresa_sbh)
            cls.asistentes.append(usuario)

        cls.asistente_empresa_ajena = get_user_model().objects.create_user(
            'ASISTENTE_CD_EMPRESA_AJENA'
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.asistente_empresa_ajena,
            PR_NID=cls.perfil_cd,
            PE_BHABILITADO=True,
        )
        USERS_EMPRESA.objects.create(
            US_NID=cls.asistente_empresa_ajena,
            EP_NID=cls.empresa_ajena,
        )
        cls.legacy = get_user_model().objects.create_user('Asistente_C_D')
        USERS_EMPRESA.objects.create(US_NID=cls.legacy, EP_NID=cls.empresa_sbh)

        calendario = CALENDARIO.objects.create(
            US_NID=cls.sender,
            EP_NID=cls.empresa_sbh,
            CA_CNOMBRE='Calendario notificaciones CD',
            CA_NDIA=1,
            CA_NMES=10,
            CA_NANO=2026,
            CA_NCANTIDADCUPOS=2,
        )
        cls.planificacion = PLANIFICACION.objects.create(
            US_NID=cls.sender,
            EP_NID=cls.empresa_sbh,
            CAL_NID=calendario,
            PL_CTIPOCUPO='RECEPCION',
            PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=2,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.sender,
            EP_NID=cls.empresa_sbh,
            SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_ESTANQUE_SBH_NOTIFICACION_TEST',
            SE_CNOMBRE='Recepcion estanque prueba notificacion',
            SE_BHABILITADO=True,
        )
        cls.etapa_cd = cls._crear_etapa('ASISTENTE_CD_TEST', 'Asistente CD')
        cls.etapa_guardia = cls._crear_etapa('GUARDIA_TEST', 'Guardia')
        for paso, etapa in ((3, cls.etapa_cd), (4, cls.etapa_guardia)):
            DETALLE_SECUENCIA.objects.create(
                US_NID=cls.sender,
                EP_NID=cls.empresa_sbh,
                SC_NID=cls.secuencia,
                ET_NID=etapa,
                SE_NPASO=paso,
                SE_BHABILITADO=True,
            )
        cls.citacion = cls._crear_citacion()
        cls.otra_citacion = cls._crear_citacion()

    @classmethod
    def _crear_empresa(cls, pk, nombre):
        return EMPRESA.objects.create(
            id=pk,
            EP_CRAZONSOCIAL=nombre,
            EP_CRUT=f'{pk}-9',
            EP_CBASEDATOS=f'empresa_{pk}',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )

    @classmethod
    def _crear_etapa(cls, codigo, nombre):
        return ETAPA.objects.create(
            US_NID=cls.sender,
            EP_NID=cls.empresa_sbh,
            ET_CTIPO='OPERACION',
            ET_CCODIGO=codigo,
            ET_CNOMBRE=nombre,
            ET_NCANTIDADMAXIMA=1,
            ET_BHABILITADO=True,
        )

    @classmethod
    def _crear_citacion(cls):
        citacion = CITACION.objects.create(
            US_NID=cls.sender,
            EP_NID=cls.empresa_sbh,
            PL_NID=cls.planificacion,
            SC_NID=cls.secuencia,
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=1,
            CI_CTIPO='RECEPCION',
            CI_CESTADO='EN PROCESO',
        )
        ETAPA_LOG.objects.create(
            CI_NID=citacion,
            EP_NID=cls.empresa_sbh,
            SC_NID=cls.secuencia,
            ET_NID=cls.etapa_cd,
            US_INICIO_ID=cls.sender,
            EL_FFECHAINICIO=timezone.now(),
        )
        return citacion

    def _generar(self, citacion=None):
        citacion = citacion or self.citacion
        contenido = (
            'Citacion aprobada por Asistente de recepcion y pendiente de Asistente_C_D.\n'
            f'Citacion: {citacion.id}\nPatente: ABCD12'
        )
        return views.notificar_asistentes_cd_citacion(
            citacion, self.sender, contenido
        )

    def test_evento_genera_cuatro_notificaciones_con_url_operativa_canonica(self):
        notificaciones = self._generar()

        self.assertEqual(len(notificaciones), 4)
        self.assertEqual(
            {notificacion.USER_RECEIVER_ID_id for notificacion in notificaciones},
            {usuario.id for usuario in self.asistentes},
        )
        self.assertTrue(all(
            notificacion.NOT_CURL == (
                f'/pla_listone/{self.planificacion.id}?_empresa_id=2'
                f'&tipo=RECEPCION&flujo=INGRESO_MERCADERIA'
                f'&citacion={self.citacion.id}&evento=asistente_cd'
            )
            for notificacion in notificaciones
        ))

    def test_usuario_fuera_de_empresa_2_no_recibe(self):
        self._generar()

        self.assertFalse(
            NOTIFICACION.objects.filter(
                USER_RECEIVER_ID=self.asistente_empresa_ajena
            ).exists()
        )

    def test_cuenta_legacy_sin_perfil_formal_no_recibe(self):
        self._generar()

        self.assertFalse(
            NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.legacy).exists()
        )

    def test_lectura_individual_no_resuelve_notificaciones_hermanas(self):
        self._generar()
        self.client.force_login(self.asistentes[0])
        session = self.client.session
        session['empresa_id'] = self.empresa_sbh.id
        session.save()

        response = self.client.post(reverse('limpiar_notificaciones'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['cantidad'], 1)
        self.assertEqual(
            NOTIFICACION.objects.filter(NOT_BREAD=False).count(), 3
        )

    def test_accion_operacional_resuelve_todas_las_hermanas(self):
        notificaciones = self._generar()
        fecha_lectura_individual = timezone.now() - timedelta(minutes=5)
        NOTIFICACION.objects.filter(pk=notificaciones[0].pk).update(
            NOT_BREAD=True,
            NOT_FFECHALEIDO=fecha_lectura_individual,
        )

        actualizadas = views.resolver_notificaciones_asistente_cd(self.citacion)

        self.assertEqual(actualizadas, 4)
        self.assertEqual(
            NOTIFICACION.objects.filter(
                NOT_BREAD=True,
                NOT_FFECHALEIDO__isnull=False,
            ).count(),
            4,
        )
        notificaciones[0].refresh_from_db()
        self.assertGreater(
            notificaciones[0].NOT_FFECHALEIDO,
            fecha_lectura_individual,
        )

    def test_resolver_no_cierra_evento_de_otra_citacion_misma_planificacion(self):
        self._generar(self.citacion)
        self._generar(self.otra_citacion)

        views.resolver_notificaciones_asistente_cd(self.citacion)

        self.assertEqual(
            NOTIFICACION.objects.filter(
                NOT_CURL=views._url_notificacion_asistente_cd(self.citacion),
                NOT_BREAD=True,
            ).count(),
            4,
        )
        self.assertEqual(
            NOTIFICACION.objects.filter(
                NOT_CURL=views._url_notificacion_asistente_cd(self.otra_citacion),
                NOT_BREAD=False,
            ).count(),
            4,
        )

    def test_doble_procesamiento_ejecuta_una_sola_transicion(self):
        self._generar()

        def avanzar(citacion, usuario, accion, observacion):
            SYSLOGGER.objects.create(
                US_NID=usuario,
                EP_NID=citacion.EP_NID,
                LOG_FFECHAREGISTRO=timezone.now(),
                LOG_COPERACION=accion,
                LOG_CADD1=str(citacion.id),
            )
            return self.etapa_cd, self.etapa_guardia

        with patch(
            'apps.home.views.avanzar_citacion_a_siguiente_etapa',
            side_effect=avanzar,
        ) as transicion:
            resultado = views._avanzar_asistente_cd_bloqueado(
                citacion_id=self.citacion.id,
                empresa_id=self.empresa_sbh.id,
                usuario=self.asistentes[0],
                observacion='Envio de prueba',
            )
            with self.assertRaises(views.TransicionAsistenteCdYaProcesada):
                views._avanzar_asistente_cd_bloqueado(
                    citacion_id=self.citacion.id,
                    empresa_id=self.empresa_sbh.id,
                    usuario=self.asistentes[1],
                    observacion='Segundo envio',
                )

        self.assertEqual(transicion.call_count, 1)
        self.assertEqual(resultado[3], 4)
        self.assertEqual(
            SYSLOGGER.objects.filter(
                LOG_COPERACION='ENVIA_CD_NEXT',
                LOG_CADD1=str(self.citacion.id),
            ).count(),
            1,
        )

    def test_resolver_compatibiliza_notificaciones_legacy_sin_cerrar_otra_citacion(self):
        for usuario in self.asistentes:
            NOTIFICACION.objects.create(
                USER_SENDER_ID=self.sender,
                USER_RECEIVER_ID=usuario,
                EP_NID=self.empresa_sbh,
                NOT_CCONTENIDO=(
                    'Citacion aprobada por Asistente de recepcion y pendiente de Asistente_C_D.\n'
                    f'Citacion: {self.citacion.id}\nPatente: ABCD12'
                ),
                NOT_CURL=f'/pla_listone/{self.planificacion.id}',
            )
            NOTIFICACION.objects.create(
                USER_SENDER_ID=self.sender,
                USER_RECEIVER_ID=usuario,
                EP_NID=self.empresa_sbh,
                NOT_CCONTENIDO=(
                    'Citacion aprobada por Asistente de recepcion y pendiente de Asistente_C_D.\n'
                    f'Citacion: {self.otra_citacion.id}\nPatente: EFGH34'
                ),
                NOT_CURL=f'/pla_listone/{self.planificacion.id}',
            )

        actualizadas = views.resolver_notificaciones_asistente_cd(self.citacion)

        self.assertEqual(actualizadas, 4)
        self.assertEqual(
            NOTIFICACION.objects.filter(NOT_BREAD=False).count(), 4
        )

    def test_resolver_compatibiliza_url_anterior_con_evento(self):
        url_anterior = views._url_notificacion_asistente_cd_legacy(self.citacion)
        for usuario in self.asistentes:
            NOTIFICACION.objects.create(
                USER_SENDER_ID=self.sender,
                USER_RECEIVER_ID=usuario,
                EP_NID=self.empresa_sbh,
                NOT_CCONTENIDO='Evento anterior de Asistente_C_D.',
                NOT_CURL=url_anterior,
            )

        actualizadas = views.resolver_notificaciones_asistente_cd(self.citacion)

        self.assertEqual(actualizadas, 4)
        self.assertFalse(NOTIFICACION.objects.filter(NOT_BREAD=False).exists())

    def test_resolver_compatibiliza_url_reciente_sin_evento(self):
        url_sin_evento = views._url_notificacion_asistente_cd(
            self.citacion, incluir_evento=False,
        )
        for usuario in self.asistentes:
            NOTIFICACION.objects.create(
                USER_SENDER_ID=self.sender,
                USER_RECEIVER_ID=usuario,
                EP_NID=self.empresa_sbh,
                NOT_CCONTENIDO='Evento reciente de Asistente_C_D.',
                NOT_CURL=url_sin_evento,
            )

        self.assertEqual(views.resolver_notificaciones_asistente_cd(self.citacion), 4)
        self.assertFalse(NOTIFICACION.objects.filter(NOT_BREAD=False).exists())

    def test_campana_normaliza_enlace_historico_sin_marcarlo_leido(self):
        aviso = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.sender,
            USER_RECEIVER_ID=self.asistentes[0],
            EP_NID=self.empresa_sbh,
            NOT_CCONTENIDO='Pendiente de Asistente_C_D.',
            NOT_CURL=views._url_notificacion_asistente_cd_legacy(self.citacion),
        )
        self.client.force_login(self.asistentes[0])
        sesion = self.client.session
        sesion['empresa_id'] = self.empresa_sbh.id
        sesion.save()

        response = self.client.get(reverse('check_notifications'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['notificaciones'][0][2],
            views._url_notificacion_asistente_cd(self.citacion),
        )
        aviso.refresh_from_db()
        self.assertEqual(
            aviso.NOT_CURL,
            views._url_notificacion_asistente_cd_legacy(self.citacion),
        )
        self.assertFalse(aviso.NOT_BREAD)

    def test_campana_normaliza_enlace_reciente_sin_evento(self):
        aviso = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.sender,
            USER_RECEIVER_ID=self.asistentes[0],
            EP_NID=self.empresa_sbh,
            NOT_CCONTENIDO='Pendiente de Asistente_C_D.',
            NOT_CURL=views._url_notificacion_asistente_cd(
                self.citacion, incluir_evento=False,
            ),
        )
        self.client.force_login(self.asistentes[0])
        sesion = self.client.session
        sesion['empresa_id'] = self.empresa_sbh.id
        sesion.save()

        response = self.client.get(reverse('check_notifications'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['notificaciones'][0][2],
            views._url_notificacion_asistente_cd(self.citacion),
        )
        aviso.refresh_from_db()
        self.assertFalse(aviso.NOT_BREAD)
