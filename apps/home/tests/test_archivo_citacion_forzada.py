"""Regresiones aisladas del archivo administrativo de citaciones."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.http import HttpResponse
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import resolve
from django.utils import timezone

from apps.home import views
from apps.home import recepcion_servicio as rs
from apps.home.services import archivo_citacion as archivo
from apps.home.archivo_citacion_views import ARCHIVAR_CITACION_FORZADA
from apps.home.middleware_archivo_citacion import CitacionArchivadaMiddleware
from apps.home.models import (
    ARCHIVO_CITACION_USUARIO_EMPRESA, CALENDARIO, CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CITACION, CITACION_ARCHIVO, CITACION_DOCUMENTO, EMPRESA, PERFIL, PERFIL_USUARIO,
    NOTIFICACION, OPERACION_PLANTA_LOG, PERMISO, PLANIFICACION, SECUENCIA,
    SYSLOGGER, USERS_EMPRESA, VISTA,
)
from apps.home.services.archivo_citacion import (
    _notificacion_corresponde, citacion_operable,
)


class ArchivoForzadoGuardTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = CitacionArchivadaMiddleware(lambda request: HttpResponse('ok'))

    def test_post_operacional_archivado_devuelve_409(self):
        request = self.factory.post('/operacion-planta/42/guardar-paso/', {})
        request.resolver_match = resolve(request.path)
        with patch('apps.home.middleware_archivo_citacion.CITACION.objects.filter') as filtro:
            # La consulta SAP manual precede al bloqueo de citaci?n archivada.
            filtro.return_value.exists.side_effect = [False, True]
            response = self.middleware.process_view(request, None, (), {'pk': 42})
        self.assertEqual(response.status_code, 409)
        self.assertFalse(json.loads(response.content)['success'])
        filtro.assert_any_call(pk=42, CI_BARCHIVADO=True)

    def test_new_jersey_prosesa_y_servicios_pasan_por_guard(self):
        for ruta in (
            '/operacion-planta/42/new-jersey-p3/tk-final/',
            '/operacion-planta/42/prosesa-piso-2/transferencia-sap-crear/',
            '/operacion-planta/42/recepcion-servicio/conforme/',
            '/pla-citacion/42/generar-lote-sap/',
            '/sap/despacho/42/crear-draft/',
        ):
            with self.subTest(ruta=ruta), patch(
                'apps.home.middleware_archivo_citacion.CITACION.objects.filter'
            ) as filtro:
                filtro.return_value.exists.return_value = True
                request = self.factory.post(ruta, {})
                request.resolver_match = resolve(request.path)
                self.assertEqual(
                    self.middleware.process_view(request, None, (), {'pk': 42}).status_code,
                    409,
                )

    def test_ruta_archivo_no_se_bloquea_y_pk_plan_no_es_citacion(self):
        for ruta in ('/citaciones/42/archivo-forzado/', '/cit_addmasive/42'):
            with self.subTest(ruta=ruta), patch(
                'apps.home.middleware_archivo_citacion.CITACION.objects.filter'
            ) as filtro:
                request = self.factory.get(ruta)
                request.resolver_match = resolve(request.path)
                self.assertIsNone(self.middleware.process_view(request, None, (), {'pk': 42}))
                filtro.assert_not_called()

    def test_citacion_archivada_no_tiene_accion_ni_proceso_pese_a_logs(self):
        citacion = SimpleNamespace(
            CI_BARCHIVADO=True, CI_BHABILITADO=True, EP_NID_id=2,
            operacion_planta_habilitada=True,
        )
        self.assertFalse(citacion_operable(citacion))
        self.assertFalse(views.citacion_habilitada_operacion(citacion))
        self.assertFalse(views._citacion_tiene_proceso_operacional_iniciado(citacion))
        self.assertFalse(views.requiere_accion_operacion_planta(
            citacion, SimpleNamespace(), 2, operacion_habilitada=False,
        ))
        self.assertEqual(citacion.operacion_estado_visible, 'ARCHIVADA')

    def test_busqueda_por_patente_excluye_archivadas(self):
        with (
            patch.object(views, '_ids_citaciones_por_patente', return_value={42}),
            patch.object(views.CITACION.objects, 'select_related') as citaciones,
        ):
            views._citaciones_por_patente_operacional('ABCD12', 2)
        self.assertFalse(citaciones.return_value.filter.call_args.kwargs['CI_BARCHIVADO'])

    def test_recepcion_servicio_no_ofrece_archivadas_pendientes(self):
        with (
            patch.object(rs.RECEPCION_SERVICIO_DETALLE.objects, 'select_related') as detalles,
            patch.object(rs.SYSLOGGER.objects, 'filter') as logs,
        ):
            detalles.return_value.filter.return_value.order_by.return_value = []
            logs.return_value.values_list.return_value = []
            self.assertEqual(rs.pendientes_por_patente(2, 'ABCD12'), [])
        self.assertFalse(detalles.return_value.filter.call_args.kwargs['CI_NID__CI_BARCHIVADO'])


class ArchivoForzadoNotificacionTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(id=42, PL_NID_id=100)

    def test_solo_resuelve_la_citacion_exacta(self):
        for url, contenido, esperado in (
            ('/operacion-planta/42/', '', True),
            ('/operacion-planta/420/', '', False),
            ('/pla_listone/100?citacion=42', '', True),
            ('/pla_listone/100?citacion=43', 'Citación #42', False),
            ('/pla_listone/101?citacion=42', '', False),
            ('/pla_listone/100', 'Citación #42 pendiente', True),
            ('/pla_listone/100', 'Citación #420 pendiente', False),
        ):
            with self.subTest(url=url, contenido=contenido):
                self.assertEqual(_notificacion_corresponde(
                    self.citacion,
                    SimpleNamespace(NOT_CURL=url, NOT_CCONTENIDO=contenido),
                ), esperado)

    def test_url_invalida_no_interrumpe_archivo(self):
        self.assertFalse(_notificacion_corresponde(
            self.citacion,
            SimpleNamespace(pk=3, NOT_CURL='http://[invalida?citacion=42', NOT_CCONTENIDO=''),
        ))


class ArchivoForzadoCupoTests(SimpleTestCase):
    def test_total_citaciones_excluye_archivadas(self):
        planificacion = PLANIFICACION(pk=100)
        with patch.object(CITACION.objects, 'filter') as filtro:
            filtro.return_value.exclude.return_value.count.return_value = 2
            self.assertEqual(planificacion.TOTAL_CITACIONES, 2)
        self.assertFalse(filtro.call_args.kwargs['CI_BARCHIVADO'])


class ArchivoForzadoPermisoTests(SimpleTestCase):
    def test_permiso_es_explicito_y_acotado_a_empresa(self):
        usuario = SimpleNamespace(is_authenticated=True, is_active=True)
        with (
            patch.object(archivo.USERS_EMPRESA.objects, 'filter') as empresas,
            patch.object(archivo.PERFIL_USUARIO.objects, 'filter') as perfiles,
            patch.object(archivo.PERMISO.objects, 'filter') as permisos,
        ):
            empresas.return_value.exists.return_value = False
            self.assertFalse(archivo.usuario_puede_archivar_citacion(usuario, 2))
            permisos.assert_not_called()
            empresas.return_value.exists.return_value = True
            usuario._archivo_forzado_permiso_por_empresa.clear()
            perfiles.return_value.values.return_value = [{'PR_NID_id': 7}]
            permisos.return_value.exists.return_value = True
            self.assertTrue(archivo.usuario_puede_archivar_citacion(usuario, 2))
            self.assertEqual(
                permisos.call_args.kwargs['VI_NID__VI_CCODIGO'],
                'ARCHIVAR_CITACION_FORZADA',
            )


class ArchivoForzadoEndpointTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(
            id=42, EP_NID_id=2, CI_BARCHIVADO=False,
            camiones_patio=MagicMock(),
        )
        self.citacion.camiones_patio.all.return_value = []
        self.usuario = SimpleNamespace(is_authenticated=True)

    def _request(self, data):
        request = RequestFactory().post('/citaciones/42/archivo-forzado/', data)
        request.user = self.usuario
        return request

    def test_sin_permiso_no_archiva(self):
        with (
            patch('apps.home.archivo_citacion_views.get_object_or_404', return_value=self.citacion),
            patch('apps.home.archivo_citacion_views.usuario_puede_archivar_citacion', return_value=False),
            patch('apps.home.archivo_citacion_views.archivar_citacion_forzada') as archivar,
        ):
            response = ARCHIVAR_CITACION_FORZADA(self._request({'motivo': 'Prueba', 'confirmacion': '42'}), 42)
        self.assertEqual(response.status_code, 403)
        archivar.assert_not_called()

    def test_confirmacion_fuerte_requerida(self):
        with (
            patch('apps.home.archivo_citacion_views.get_object_or_404', return_value=self.citacion),
            patch('apps.home.archivo_citacion_views.usuario_puede_archivar_citacion', return_value=True),
            patch('apps.home.archivo_citacion_views._snapshot_etapas', return_value=('', '')),
            patch('apps.home.archivo_citacion_views._patente_citacion', return_value='TEST42'),
            patch('apps.home.archivo_citacion_views._referencias_sap', return_value={}),
            patch('apps.home.archivo_citacion_views.render', return_value=HttpResponse(status=400)),
            patch('apps.home.archivo_citacion_views.archivar_citacion_forzada') as archivar,
        ):
            response = ARCHIVAR_CITACION_FORZADA(self._request({'motivo': 'Prueba', 'confirmacion': '43'}), 42)
        self.assertEqual(response.status_code, 400)
        archivar.assert_not_called()


class ArchivoForzadoServicioTests(SimpleTestCase):
    def test_vinculo_con_otra_citacion_advierte_pero_no_bloquea_ni_cancela_ajeno(self):
        citacion = SimpleNamespace(
            id=42, EP_NID_id=2, EP_NID=SimpleNamespace(id=2),
            PL_NID=SimpleNamespace(id=100), PL_NID_id=100,
            CI_BARCHIVADO=False, CI_CESTADO='EN PROCESO', save=MagicMock(),
        )
        camion = SimpleNamespace(
            id=101, pk=101, CI_NID_id=43, EP_NID_id=2,
            CPA_CPATENTE='OTRA43',
            CPA_CESTADO=archivo.CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        with (
            patch.object(archivo, 'usuario_puede_archivar_citacion', return_value=True),
            patch.object(archivo, '_snapshot_etapas', return_value=('', '')),
            patch.object(archivo, '_patente_citacion', return_value='ABCD12'),
            patch.object(archivo, '_referencias_sap', return_value={}),
            patch.object(archivo.CITACION.objects, 'select_for_update') as citaciones,
            patch.object(archivo.CAMION_PATIO.objects, 'filter') as camiones,
            patch.object(archivo.CAMION_PATIO.objects, 'select_for_update') as bloqueados,
            patch.object(archivo.CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects, 'filter') as trazas,
            patch.object(archivo.CAMION_PATIO_NO_PLANIFICADO.objects, 'filter') as no_planificados,
            patch.object(archivo.CITACION_ARCHIVO.objects, 'create', return_value=SimpleNamespace(id=9)) as crear,
            patch.object(archivo.ESTANQUE_RESERVA.objects, 'filter'),
            patch.object(archivo.NOTIFICACION.objects, 'select_for_update') as notificaciones,
            patch.object(archivo.SYSLOGGER.objects, 'create') as logs,
        ):
            citaciones.return_value.select_related.return_value.get.return_value = citacion
            camiones.return_value.values_list.return_value = []
            bloqueados.return_value.filter.return_value.order_by.return_value = [camion]
            trazas.return_value.values_list.return_value = [101]
            no_planificados.return_value.values_list.return_value = []
            trazas.return_value.exclude.return_value.values_list.return_value = []
            no_planificados.return_value.exclude.return_value.values_list.return_value = []
            notificaciones.return_value.filter.return_value.filter.return_value = []
            _, aplicado = archivo.archivar_citacion_forzada.__wrapped__(
                42, SimpleNamespace(id=5), 'Retiro administrativo',
            )
            self.assertTrue(aplicado)
            self.assertTrue(citacion.CI_BARCHIVADO)
            citacion.save.assert_called_once_with(update_fields=['CI_BARCHIVADO'])
            self.assertEqual(crear.call_args.kwargs['CAF_CRESULTADO'], 'ARCHIVADA_AVISO')
            self.assertEqual(
                crear.call_args.kwargs['CAF_CONFLICTOS'][0]['accion'],
                'PRESERVADO_POR_VINCULO_OPERATIVO_A_OTRA_CITACION',
            )
            camiones.return_value.update.assert_not_called()
            self.assertEqual(logs.call_count, 2)

    def test_archivo_cancela_solo_camion_vinculado_y_no_crea_log_operacional(self):
        citacion = SimpleNamespace(
            id=42, EP_NID_id=2, EP_NID=SimpleNamespace(id=2),
            PL_NID=SimpleNamespace(id=100), PL_NID_id=100, CI_BARCHIVADO=False,
            CI_CESTADO='EN PROCESO', save=MagicMock(),
        )
        camion = SimpleNamespace(
            id=101, pk=101, CI_NID_id=42, EP_NID_id=2,
            CPA_CPATENTE='ABCD12',
            CPA_CESTADO=archivo.CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        usuario = SimpleNamespace(id=5)
        auditoria = SimpleNamespace(id=9)
        with (
            patch.object(archivo, 'usuario_puede_archivar_citacion', return_value=True),
            patch.object(archivo, '_snapshot_etapas', return_value=('PESAJE', 'Pesaje Salida')),
            patch.object(archivo, '_patente_citacion', return_value='ABCD12'),
            patch.object(archivo, '_referencias_sap', return_value={'draft_docentry': '3543'}),
            patch.object(archivo.CITACION.objects, 'select_for_update') as citaciones,
            patch.object(archivo.CAMION_PATIO.objects, 'filter') as camiones,
            patch.object(archivo.CAMION_PATIO.objects, 'select_for_update') as camiones_bloqueados,
            patch.object(archivo.CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects, 'filter') as trazas,
            patch.object(archivo.CAMION_PATIO_NO_PLANIFICADO.objects, 'filter') as no_planificados,
            patch.object(archivo.CITACION_ARCHIVO.objects, 'create', return_value=auditoria) as crear_auditoria,
            patch.object(archivo.ESTANQUE_RESERVA.objects, 'filter'),
            patch.object(archivo.NOTIFICACION.objects, 'select_for_update') as notificaciones,
            patch.object(archivo.SYSLOGGER.objects, 'create') as logs_admin,
            patch('apps.home.models.OPERACION_PLANTA_LOG.objects.create') as logs_operacionales,
        ):
            citaciones.return_value.select_related.return_value.get.return_value = citacion
            camiones.return_value.values_list.return_value = [101]
            camiones_bloqueados.return_value.filter.return_value.order_by.return_value = [camion]
            trazas.return_value.values_list.return_value = []
            trazas.return_value.exclude.return_value.values_list.return_value = []
            no_planificados.return_value.values_list.return_value = []
            no_planificados.return_value.exclude.return_value.values_list.return_value = []
            notificaciones.return_value.filter.return_value.filter.return_value = []

            resultado, aplicado = archivo.archivar_citacion_forzada.__wrapped__(
                42, usuario, 'Retiro administrativo',
            )

            self.assertTrue(aplicado)
            self.assertEqual(resultado.id, 9)
            self.assertTrue(citacion.CI_BARCHIVADO)
            citacion.save.assert_called_once_with(update_fields=['CI_BARCHIVADO'])
            camiones.return_value.update.assert_called_once_with(
                CPA_CESTADO=archivo.CAMION_PATIO.ESTADO_CANCELADO,
                CPA_FFECHAACTUALIZACION=camiones.return_value.update.call_args.kwargs['CPA_FFECHAACTUALIZACION'],
            )
            self.assertEqual(crear_auditoria.call_args.kwargs['CAF_REFERENCIAS_SAP']['draft_docentry'], '3543')
            self.assertEqual(logs_admin.call_count, 2)
            logs_operacionales.assert_not_called()


class ArchivoForzadoBodegaExternaDBTests(TestCase):
    """Ejercita SQL y transacción con una citación ficticia, nunca la real."""

    @classmethod
    def setUpTestData(cls):
        usuario = get_user_model().objects.create_user(username='eli_archivo_test')
        empresa = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='Terramar prueba', EP_CRUT='11111111-1',
            EP_CBASEDATOS='test', EP_CUSUARIOSBD='test', EP_CPORT='30015',
        )
        USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)
        perfil = PERFIL.objects.create(
            US_NID=usuario, PR_CCODIGO='ARCHIVADOR_CITACION_FORZADA_TEST',
            PR_CNOMBRE='Archivador de prueba',
        )
        vista = VISTA.objects.create(
            US_NID=usuario, VI_CCODIGO='ARCHIVAR_CITACION_FORZADA',
            VI_CNOMBRE='Archivo forzado',
        )
        PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
        PERMISO.objects.create(US_NID=usuario, PR_NID=perfil, VI_NID=vista)
        calendario = CALENDARIO.objects.create(
            EP_NID=empresa, CA_NDIA=23, CA_NMES=10, CA_NANO=2026,
            CA_NCANTIDADCUPOS=1,
        )
        plan = PLANIFICACION.objects.create(
            EP_NID=empresa, CAL_NID=calendario, PL_CTIPOCUPO='DESPACHO',
            PL_NCANTIDADCUPOS=1,
        )
        secuencia = SECUENCIA.objects.create(
            EP_NID=empresa, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Despacho Bodega Externa', SE_BHABILITADO=True,
        )
        citacion = CITACION.objects.create(
            EP_NID=empresa, PL_NID=plan, SC_NID=secuencia,
            CI_FFECHACITACION=timezone.now(), CI_FFECHAINICIO=timezone.now(),
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO='EN PROCESO',
        )
        camion = CAMION_PATIO.objects.create(
            EP_NID=empresa, CI_NID=citacion, US_GUARDIA_ID=usuario,
            CPA_CPATENTE='VF9451', CPA_CNOMBRE_CONDUCTOR='Conductor prueba',
            CPA_CTIPO_DOCUMENTO='GD',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
            CPA_NID=camion, CI_NID=citacion, PL_NID=plan, EP_NID=empresa,
            CPTR_CPATENTE_CONSULTADA='VF9451',
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH', US_NID=usuario,
        )
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=usuario, EP_NID=empresa, PL_NID=plan, CI_NID=citacion,
            OPL_CPASO='Retorno a Planta', OPL_CPERFIL_RESPONSABLE='ASISTENTE_DESPACHO',
        )
        NOTIFICACION.objects.create(
            USER_SENDER_ID=usuario, USER_RECEIVER_ID=usuario, EP_NID=empresa,
            NOT_CCONTENIDO=f'Citacion #{citacion.pk} pendiente',
            NOT_CURL=f'/operacion-planta/{citacion.pk}/',
        )
        cls.usuario = usuario
        cls.empresa = empresa
        cls.plan = plan
        cls.secuencia = secuencia
        cls.citacion = citacion
        cls.camion = camion
        cls.documento = CITACION_DOCUMENTO.objects.create(
            CI_NID=citacion, EP_NID=empresa,
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA,
            CD_CORIGEN='PRUEBA_ARCHIVO_FORZADO',
            CD_CRUTA_ARCHIVO='pruebas/guia-archivo-forzado.pdf',
            CD_CNOMBRE_ARCHIVO='guia-archivo-forzado.pdf',
        )

    def _otra_citacion(self):
        return CITACION.objects.create(
            EP_NID=self.empresa, PL_NID=self.plan, SC_NID=self.secuencia,
            CI_FFECHACITACION=timezone.now(), CI_FFECHAINICIO=timezone.now(),
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO='EN PROCESO',
        )

    def _camion(self, patente, citacion):
        return CAMION_PATIO.objects.create(
            EP_NID=self.empresa, CI_NID=citacion, US_GUARDIA_ID=self.usuario,
            CPA_CPATENTE=patente, CPA_CNOMBRE_CONDUCTOR='Conductor prueba',
            CPA_CTIPO_DOCUMENTO='GD',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )

    def _post_archivo(self, usuario=None, *, follow=False):
        self.client.force_login(usuario or self.usuario)
        with (
            patch.object(archivo, '_snapshot_etapas', return_value=('AUTORIZACION_INGRESO', 'Pesaje Entrada')),
            patch.object(archivo, '_referencias_sap', return_value={'draft_docentry': 'SAP-PRUEBA'}),
        ):
            return self.client.post(
                f'/citaciones/{self.citacion.pk}/archivo-forzado/',
                {'motivo': 'Error de digitalización', 'confirmacion': str(self.citacion.pk)},
                follow=follow,
            )

    def test_post_archiva_bodega_externa_con_camion_asociado(self):
        response = self._post_archivo()
        self.assertEqual(response.status_code, 302)
        self.citacion.refresh_from_db()
        self.camion.refresh_from_db()
        self.assertTrue(self.citacion.CI_BARCHIVADO)
        self.assertEqual(self.camion.CPA_CESTADO, CAMION_PATIO.ESTADO_CANCELADO)
        self.assertEqual(CITACION_ARCHIVO.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertEqual(SYSLOGGER.objects.filter(LOG_CMODULO='CITACION_ARCHIVO').count(), 2)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertTrue(CITACION_DOCUMENTO.objects.filter(pk=self.documento.pk).exists())
        self.assertFalse(NOTIFICACION.objects.filter(NOT_BREAD=False).exists())

    def test_patron_real_283_282_archiva_cancela_directo_y_preserva_ajeno(self):
        otra = self._otra_citacion()
        camion_ajeno = self._camion('FWGS16', otra)
        traza_directo = CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.get(
            CPA_NID=self.camion,
        )
        traza_directo.CI_NID = otra
        traza_directo.save(update_fields=['CI_NID'])
        traza_ajena = CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
            CPA_NID=camion_ajeno, CI_NID=self.citacion, PL_NID=self.plan,
            EP_NID=self.empresa, CPTR_CPATENTE_CONSULTADA='FWGS16',
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH', US_NID=self.usuario,
        )

        response = self._post_archivo(follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[-1][1], 302)
        self.assertContains(response, 'archivada con vínculos contradictorios de patio')
        self.citacion.refresh_from_db()
        self.camion.refresh_from_db()
        camion_ajeno.refresh_from_db()
        traza_directo.refresh_from_db()
        traza_ajena.refresh_from_db()
        self.assertTrue(self.citacion.CI_BARCHIVADO)
        self.assertEqual(self.camion.CPA_CESTADO, CAMION_PATIO.ESTADO_CANCELADO)
        self.assertEqual(camion_ajeno.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertEqual(camion_ajeno.CI_NID_id, otra.id)
        self.assertEqual(traza_directo.CI_NID_id, otra.id)
        self.assertEqual(traza_ajena.CI_NID_id, self.citacion.id)

        auditoria = CITACION_ARCHIVO.objects.get(CI_NID=self.citacion)
        conflictos = {
            item['camion_patio_id']: item for item in auditoria.CAF_CONFLICTOS
        }
        self.assertEqual(auditoria.CAF_CRESULTADO, 'ARCHIVADA_AVISO')
        self.assertEqual(auditoria.CAF_CPATENTE, 'VF9451')
        self.assertEqual(conflictos[self.camion.id]['accion'], 'CANCELADO')
        self.assertEqual(
            conflictos[camion_ajeno.id]['accion'],
            'PRESERVADO_POR_VINCULO_OPERATIVO_A_OTRA_CITACION',
        )
        self.assertTrue(SYSLOGGER.objects.filter(
            LOG_COPERACION='CIT_ARCH_PATIO_ALERTA',
            LOG_CADD1=str(self.citacion.id),
        ).exists())

    def test_multiples_vinculos_contradictorios_cancelan_todos_los_directos(self):
        otra = self._otra_citacion()
        camion_dos = self._camion('VF9451', self.citacion)
        camion_tres = self._camion('VF9451', self.citacion)
        for camion in (camion_dos, camion_tres):
            CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
                CPA_NID=camion, CI_NID=otra, PL_NID=self.plan,
                EP_NID=self.empresa, CPTR_CPATENTE_CONSULTADA='VF9451',
                CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH', US_NID=self.usuario,
            )

        response = self._post_archivo()

        self.assertEqual(response.status_code, 302)
        estados = dict(CAMION_PATIO.objects.filter(
            pk__in=[self.camion.id, camion_dos.id, camion_tres.id],
        ).values_list('id', 'CPA_CESTADO'))
        self.assertEqual(set(estados.values()), {CAMION_PATIO.ESTADO_CANCELADO})
        auditoria = CITACION_ARCHIVO.objects.get(CI_NID=self.citacion)
        self.assertEqual(set(auditoria.CAF_CAMIONES_IDS), set(estados))
        self.assertEqual(
            {item['accion'] for item in auditoria.CAF_CONFLICTOS},
            {'CANCELADO'},
        )
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertTrue(CITACION_DOCUMENTO.objects.filter(pk=self.documento.pk).exists())

    def test_usuario_sin_permiso_sigue_rechazado(self):
        sin_permiso = get_user_model().objects.create_user(username='sin_archivo_forzado')
        USERS_EMPRESA.objects.create(US_NID=sin_permiso, EP_NID=self.empresa)

        response = self._post_archivo(sin_permiso)

        self.assertEqual(response.status_code, 403)
        self.citacion.refresh_from_db()
        self.assertFalse(self.citacion.CI_BARCHIVADO)

    def test_empresa_no_asignada_sigue_rechazada(self):
        USERS_EMPRESA.objects.filter(
            US_NID=self.usuario,
            EP_NID=self.empresa,
        ).delete()

        response = self._post_archivo()

        self.assertEqual(response.status_code, 403)
        self.citacion.refresh_from_db()
        self.assertFalse(self.citacion.CI_BARCHIVADO)

    def test_error_intermedio_revierte_todo_y_muestra_mensaje_funcional(self):
        self.client.force_login(self.usuario)
        with (
            patch.object(archivo, '_snapshot_etapas', return_value=('INICIO_CARGA_BODEGA_EXTERNA', 'Retorno a Planta')),
            patch.object(archivo, '_referencias_sap', return_value={}),
            patch.object(archivo.SYSLOGGER.objects, 'create', side_effect=RuntimeError('fallo interno privado')),
            patch('apps.home.archivo_citacion_views.logger') as logger,
        ):
            response = self.client.post(
                f'/citaciones/{self.citacion.pk}/archivo-forzado/',
                {'motivo': 'Retiro administrativo de prueba', 'confirmacion': str(self.citacion.pk)},
            )
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, 'No fue posible archivar', status_code=503)
        self.assertNotContains(response, 'fallo interno privado', status_code=503)
        logger.exception.assert_called_once()
        self.citacion.refresh_from_db()
        self.camion.refresh_from_db()
        self.assertFalse(self.citacion.CI_BARCHIVADO)
        self.assertEqual(self.camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertFalse(CITACION_ARCHIVO.objects.filter(CI_NID=self.citacion).exists())
        self.assertTrue(NOTIFICACION.objects.filter(NOT_BREAD=False).exists())


class ArchivoPorUsuarioEmpresaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.actor = User.objects.create_superuser('admin_archivo', password='qa')
        cls.usuario = User.objects.create_user('archivo_sbh')
        cls.otro = User.objects.create_user('mismo_perfil')
        cls.legacy = User.objects.create_user('archivo_legacy')
        perfil = PERFIL.objects.create(US_NID=cls.actor, PR_CCODIGO='QA_PLAN', PR_CNOMBRE='QA')
        for u in (cls.usuario, cls.otro):
            PERFIL_USUARIO.objects.create(US_NID=u, PR_NID=perfil)
        cls.citaciones = {}
        for eid in (1, 2):
            e = EMPRESA.objects.create(id=eid, EP_CRAZONSOCIAL=f'Empresa QA {eid}',
                EP_CRUT=str(eid), EP_CBASEDATOS='qa', EP_CUSUARIOSBD='qa', EP_CPORT='5432')
            for u in (cls.usuario, cls.otro, cls.legacy):
                USERS_EMPRESA.objects.create(US_NID=u, EP_NID=e)
            cal = CALENDARIO.objects.create(EP_NID=e, CA_NDIA=21, CA_NMES=12, CA_NANO=2026, CA_NCANTIDADCUPOS=1)
            plan = PLANIFICACION.objects.create(EP_NID=e, CAL_NID=cal, PL_CTIPOCUPO='RECEPCION')
            sec = SECUENCIA.objects.create(EP_NID=e, SE_CTIPO='RECEPCION',
                SE_CCODIGO='RECEPCION_ESTANQUE_SBH' if eid == 2 else 'RECEPCION_TERRAMAR', SE_CNOMBRE='QA')
            cls.citaciones[eid] = CITACION.objects.create(EP_NID=e, PL_NID=plan, SC_NID=sec,
                CI_FFECHACITACION=timezone.now(), CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO')
        cls.permiso = ARCHIVO_CITACION_USUARIO_EMPRESA.objects.create(
            US_NID=cls.usuario, EP_NID_id=2, asignado_por=cls.actor)
        perfil_legacy = PERFIL.objects.create(US_NID=cls.actor, PR_CCODIGO='QA_ARCHIVO', PR_CNOMBRE='QA archivo')
        vista = VISTA.objects.create(US_NID=cls.actor, VI_CCODIGO=archivo.PERMISO_ARCHIVO_FORZADO, VI_CNOMBRE='Archivo')
        PERMISO.objects.create(US_NID=cls.actor, PR_NID=perfil_legacy, VI_NID=vista)
        PERFIL_USUARIO.objects.create(US_NID=cls.legacy, PR_NID=perfil_legacy)

    def test_acotado_sin_afectar_perfil_compartido_y_legacy(self):
        self.assertTrue(archivo.usuario_puede_archivar_citacion(self.usuario, '2'))
        self.assertFalse(archivo.usuario_puede_archivar_citacion(self.usuario, 1))
        for e in (1, 2):
            self.assertFalse(archivo.usuario_puede_archivar_citacion(self.otro, e))
            self.assertTrue(archivo.usuario_puede_archivar_citacion(self.legacy, e))

    def test_membresia_y_usuario_activo_obligatorios(self):
        USERS_EMPRESA.objects.filter(US_NID=self.usuario, EP_NID_id=2).delete()
        self.assertFalse(archivo.usuario_puede_archivar_citacion(self.usuario, 2))
        self.usuario.is_active = False
        self.assertFalse(archivo.usuario_puede_archivar_citacion(self.usuario, 1))

    def test_revocacion(self):
        self.permiso.habilitado = False
        self.permiso.save()
        self.assertFalse(archivo.usuario_puede_archivar_citacion(self.usuario, 2))

    def test_get_post_terramar_rechazados_aunque_url_diga_sbh(self):
        ci = self.citaciones[1]
        self.client.force_login(self.usuario)
        url = f'/citaciones/{ci.pk}/archivo-forzado/?_empresa_id=2'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'motivo':'QA', 'confirmacion':str(ci.pk)}).status_code, 403)
        with self.assertRaises(PermissionError):
            archivo.archivar_citacion_forzada(ci.pk, self.usuario, 'QA')
        ci.refresh_from_db()
        self.assertFalse(ci.CI_BARCHIVADO)
        self.assertFalse(CITACION_ARCHIVO.objects.exists())

    def test_get_post_sbh_auditado_y_confirmacion_obligatoria(self):
        ci = self.citaciones[2]
        self.client.force_login(self.usuario)
        url = f'/citaciones/{ci.pk}/archivo-forzado/?_empresa_id=1'
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {'motivo':'QA', 'confirmacion':'erronea'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'motivo':'Prueba sint?tica', 'confirmacion':str(ci.pk)}).status_code, 302)
        ci.refresh_from_db()
        self.assertTrue(ci.CI_BARCHIVADO)
        self.assertEqual(CITACION_ARCHIVO.objects.filter(CI_NID=ci).count(), 1)
        self.assertTrue(SYSLOGGER.objects.filter(EP_NID_id=2, US_NID=self.usuario, LOG_CMODULO='CITACION_ARCHIVO').exists())

    def test_boton_usa_misma_empresa_real(self):
        from django.template import Context, Template
        template = Template('{% load permission_filters %}{% if user|puede_archivar_citacion_forzada:ci.EP_NID_id %}Archivar citaci?n{% endif %}')
        self.assertIn('Archivar citaci?n', template.render(Context({'user':self.usuario,'ci':self.citaciones[2]})))
        self.assertNotIn('Archivar citaci?n', template.render(Context({'user':self.usuario,'ci':self.citaciones[1]})))

    def test_comando_idempotente_auditado_y_dry_run(self):
        from django.core.management import call_command
        from io import StringIO
        args = dict(actor_id=self.actor.pk, usuario_id=self.otro.pk, empresa_id=2, stdout=StringIO())
        call_command('asignar_archivo_citacion_empresa', dry_run=True, **args)
        self.assertFalse(ARCHIVO_CITACION_USUARIO_EMPRESA.objects.filter(US_NID=self.otro).exists())
        call_command('asignar_archivo_citacion_empresa', **args)
        call_command('asignar_archivo_citacion_empresa', **args)
        self.assertEqual(ARCHIVO_CITACION_USUARIO_EMPRESA.objects.filter(US_NID=self.otro).count(), 1)
        self.assertEqual(SYSLOGGER.objects.filter(LOG_COPERACION='PERMISO_ARCHIVO_EMPRESA').count(), 1)
        call_command('asignar_archivo_citacion_empresa', revocar=True, **args)
        self.assertFalse(archivo.usuario_puede_archivar_citacion(self.otro, 2))
