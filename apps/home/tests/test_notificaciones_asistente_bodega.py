from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.models import (
    EMPRESA,
    NOTIFICACION,
    PERFIL,
    PERFIL_USUARIO,
    USERS_EMPRESA,
)


class NotificacionesAsistenteBodegaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.emisor = User.objects.create_user('emisor_bodega_test')
        cls.empresa = EMPRESA.objects.create(
            id=1,
            EP_CRAZONSOCIAL='TERRAMAR CHILE',
            EP_CRUT='1-9',
            EP_CBASEDATOS='terramar_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )
        cls.otra_empresa = EMPRESA.objects.create(
            id=2,
            EP_CRAZONSOCIAL='ACEITES SBH',
            EP_CRUT='2-7',
            EP_CBASEDATOS='aceites_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )
        cls.perfil_bodega = PERFIL.objects.create(
            US_NID=cls.emisor,
            PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega',
            PR_BHABILITADO=True,
        )
        cls.perfil_legacy = PERFIL.objects.create(
            US_NID=cls.emisor,
            PR_CCODIGO='ASISTENTE_CD',
            PR_CNOMBRE='ASISTENTE CD',
            PR_BHABILITADO=True,
        )

    def crear_usuario(
        self,
        username,
        *,
        empresa=None,
        perfil=None,
        usuario_activo=True,
        asignacion_habilitada=True,
    ):
        usuario = get_user_model().objects.create_user(
            username,
            is_active=usuario_activo,
        )
        USERS_EMPRESA.objects.create(
            US_NID=usuario,
            EP_NID=empresa or self.empresa,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=usuario,
            PR_NID=perfil or self.perfil_bodega,
            PE_BHABILITADO=asignacion_habilitada,
        )
        return usuario

    def citacion_evento(self, citacion_id=38796):
        return SimpleNamespace(
            id=citacion_id,
            PL_NID_id=1310,
            EP_NID=self.empresa,
            EP_NID_id=self.empresa.id,
        )

    def ids_destinatarios(self):
        return {
            usuario.id
            for usuario in views.obtener_usuarios_asistente_bodega(self.empresa.id)
        }

    def test_cvalenzuela_perfil_22_empresa_1_recibe(self):
        cvalenzuela = self.crear_usuario('CVALENZUELA')

        self.assertIn(cvalenzuela.id, self.ids_destinatarios())
        self.assertTrue(views.usuario_es_asistente_bodega(cvalenzuela))

    def test_rpena_perfil_22_empresa_1_recibe(self):
        rpena = self.crear_usuario('RPEÑA')

        self.assertIn(rpena.id, self.ids_destinatarios())
        self.assertTrue(views.usuario_es_asistente_bodega(rpena))

    def test_usuario_historico_recibe_solo_si_cumple_regla_actual(self):
        historico = self.crear_usuario(
            'Asistente_bodega',
            perfil=self.perfil_legacy,
        )
        self.assertNotIn(historico.id, self.ids_destinatarios())
        self.assertFalse(views.usuario_es_asistente_bodega(historico))

        PERFIL_USUARIO.objects.create(
            US_NID=historico,
            PR_NID=self.perfil_bodega,
            PE_BHABILITADO=True,
        )
        self.assertIn(historico.id, self.ids_destinatarios())
        self.assertTrue(views.usuario_es_asistente_bodega(historico))

    def test_perfil_bodega_de_empresa_2_no_recibe_evento_empresa_1(self):
        usuario = self.crear_usuario('BODEGA_EMPRESA_2', empresa=self.otra_empresa)

        self.assertNotIn(usuario.id, self.ids_destinatarios())

    def test_perfil_deshabilitado_no_recibe(self):
        perfil_deshabilitado = PERFIL.objects.create(
            US_NID=self.emisor,
            PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega deshabilitado',
            PR_BHABILITADO=False,
        )
        usuario = self.crear_usuario(
            'BODEGA_PERFIL_DESHABILITADO',
            perfil=perfil_deshabilitado,
        )

        self.assertNotIn(usuario.id, self.ids_destinatarios())
        self.assertFalse(views.usuario_es_asistente_bodega(usuario))

    def test_asignacion_perfil_deshabilitada_no_recibe(self):
        usuario = self.crear_usuario(
            'BODEGA_ASIGNACION_DESHABILITADA',
            asignacion_habilitada=False,
        )

        self.assertNotIn(usuario.id, self.ids_destinatarios())
        self.assertFalse(views.usuario_es_asistente_bodega(usuario))

    def test_usuario_inactivo_no_recibe(self):
        usuario = self.crear_usuario(
            'BODEGA_INACTIVO',
            usuario_activo=False,
        )

        self.assertNotIn(usuario.id, self.ids_destinatarios())
        self.assertFalse(views.usuario_es_asistente_bodega(usuario))

    def test_dos_usuarios_validos_generan_dos_notificaciones_deduplicadas(self):
        cvalenzuela = self.crear_usuario('CVALENZUELA_DOS')
        rpena = self.crear_usuario('RPENA_DOS')
        PERFIL_USUARIO.objects.create(
            US_NID=cvalenzuela,
            PR_NID=self.perfil_bodega,
            PE_BHABILITADO=True,
        )
        citacion = self.citacion_evento()

        creadas = views.notificar_asistentes_bodega_citacion(
            citacion,
            self.emisor,
            'Citacion aprobada y pendiente de Asistente_bodega.',
        )

        self.assertEqual(len(creadas), 2)
        self.assertSetEqual(
            {notificacion.USER_RECEIVER_ID_id for notificacion in creadas},
            {cvalenzuela.id, rpena.id},
        )
        self.assertTrue(all(
            notificacion.NOT_CURL
            == '/pla_listone/1310?citacion=38796&evento=asistente_bodega'
            for notificacion in creadas
        ))

    def test_resolver_evento_cierra_todas_las_notificaciones_hermanas(self):
        self.crear_usuario('CVALENZUELA_CIERRE')
        self.crear_usuario('RPENA_CIERRE')
        citacion = self.citacion_evento()
        creadas = views.notificar_asistentes_bodega_citacion(
            citacion,
            self.emisor,
            'Citacion aprobada y pendiente de Asistente_bodega.',
        )
        otra = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.emisor,
            USER_RECEIVER_ID=creadas[0].USER_RECEIVER_ID,
            EP_NID=self.empresa,
            NOT_CCONTENIDO='Otro evento',
            NOT_CURL='/pla_listone/1310?citacion=99999',
        )

        actualizadas = views.resolver_notificaciones_asistente_bodega(citacion)

        self.assertEqual(actualizadas, 2)
        self.assertEqual(
            NOTIFICACION.objects.filter(
                id__in=[notificacion.id for notificacion in creadas],
                NOT_BREAD=True,
                NOT_FFECHALEIDO__isnull=False,
            ).count(),
            2,
        )
        otra.refresh_from_db()
        self.assertFalse(otra.NOT_BREAD)
        self.assertIsNone(otra.NOT_FFECHALEIDO)

    def test_perfil_22_puede_abrir_atencion_preoperacional_terramar(self):
        usuario = self.crear_usuario('BODEGA_MODAL_TERRAMAR')
        request = RequestFactory().get('/pla-citacion-estanque/38796/')
        request.user = usuario
        citacion = SimpleNamespace(
            id=38796,
            SC_NID=SimpleNamespace(id=10),
            ETAPA_ACTUAL=SimpleNamespace(id=20),
        )
        consulta = MagicMock()
        consulta.get.return_value = citacion
        detalles = MagicMock()
        detalles.first.return_value = None

        with patch.object(views, 'Verificar_empresa', return_value=self.empresa.id), \
             patch.object(views.CITACION.objects, 'select_related', return_value=consulta), \
             patch.object(views, 'es_flujo_preoperacional_terramar', return_value=True), \
             patch.object(views, 'es_recepcion_new_jersey_p3', return_value=False), \
             patch.object(views.DETALLE_SECUENCIA.objects, 'filter', return_value=detalles):
            response = views.PLANIFICACION_CITACION_ESTANQUE(request, citacion.id)

        self.assertEqual(response.status_code, 400)
        self.assertNotIn('No tiene permisos', response.content.decode())

    def test_perfil_22_avanza_solo_en_ramal_preoperacional_terramar(self):
        usuario = self.crear_usuario('BODEGA_AVANCE_TERRAMAR')
        request = RequestFactory().post('/pla-citacion-estanque-avanzar/38796/')
        request.user = usuario
        citacion = SimpleNamespace(id=38796)
        consulta = MagicMock()
        consulta.get.return_value = citacion
        bloqueo = MagicMock()

        with patch.object(views, 'Verificar_empresa', return_value=self.empresa.id), \
             patch.object(views.CITACION.objects, 'select_related', return_value=consulta), \
             patch.object(views.CITACION.objects, 'select_for_update', return_value=bloqueo), \
             patch.object(views, 'es_flujo_preoperacional_terramar', return_value=True), \
             patch.object(views, 'es_recepcion_new_jersey_p3', return_value=False), \
             patch.object(views.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(
                 views,
                 'avanzar_recepcion_terramar_a_guardia',
                 return_value=JsonResponse({'success': True}),
             ) as avanzar:
            response = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request, citacion.id)

        self.assertEqual(response.status_code, 200)
        avanzar.assert_called_once_with(request, citacion)

        with patch.object(views, 'Verificar_empresa', return_value=self.empresa.id), \
             patch.object(views.CITACION.objects, 'select_related', return_value=consulta), \
             patch.object(views, 'es_flujo_preoperacional_terramar', return_value=False):
            response_fuera_terramar = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(
                request,
                citacion.id,
            )

        self.assertEqual(response_fuera_terramar.status_code, 403)


