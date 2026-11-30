from datetime import time
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home import traslado_bodegas
from apps.home.context_processors import empresa_context
from apps.home.models import (
    CALENDARIO,
    CITACION,
    DETALLE_SECUENCIA,
    EMPRESA,
    ETAPA,
    OPERACION_PLANTA_LOG,
    NOTIFICACION,
    PERFIL,
    PERFIL_USUARIO,
    PLANIFICACION,
    SECUENCIA,
    SYSLOGGER,
    USERS_EMPRESA,
)


class IndicadorGlobalOperacionPlantaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.propietario = User.objects.create_user('owner_indicador_operacion')
        cls.recepcion = User.objects.create_user(
            'Asistente_Recepci\u00f3n', password='test',
        )
        cls.empresa_1 = cls._crear_empresa(1, 'TERRAMAR CHILE')
        cls.empresa_2 = cls._crear_empresa(2, 'ACEITES SBH')
        for empresa in (cls.empresa_1, cls.empresa_2):
            USERS_EMPRESA.objects.create(US_NID=cls.recepcion, EP_NID=empresa)

        perfil_recepcion = PERFIL.objects.create(
            US_NID=cls.propietario,
            PR_CCODIGO='ASISTENTE_RECEPCION',
            PR_CNOMBRE='Asistente de Recepcion',
            PR_BHABILITADO=True,
        )
        perfil_secundario = PERFIL.objects.create(
            US_NID=cls.propietario,
            PR_CCODIGO='ASISTENTE_DESPACHO',
            PR_CNOMBRE='Asistente Despacho',
            PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.recepcion, PR_NID=perfil_recepcion, PE_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.recepcion, PR_NID=perfil_secundario, PE_BHABILITADO=True,
        )

        cls.citacion_38831 = cls._crear_citacion_documentacion(
            empresa=cls.empresa_1, citacion_id=38831,
        )
        cls.citacion_38840 = cls._crear_citacion_documentacion(
            empresa=cls.empresa_1, citacion_id=38840, documentacion_completada=True,
        )
        cls.citacion_empresa_2 = cls._crear_citacion_documentacion(
            empresa=cls.empresa_2, citacion_id=48831,
        )

    @classmethod
    def _crear_empresa(cls, empresa_id, nombre):
        return EMPRESA.objects.create(
            id=empresa_id,
            EP_CRAZONSOCIAL=nombre,
            EP_CRUT=f'{empresa_id}-9',
            EP_CBASEDATOS=f'empresa_{empresa_id}_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )

    @classmethod
    def _crear_citacion_documentacion(
        cls, *, empresa, citacion_id, documentacion_completada=False,
    ):
        calendario = CALENDARIO.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            CA_CNOMBRE=f'Operacion {empresa.id} {citacion_id}',
            CA_FHORA_APERTURA=time(0),
            CA_FHORA_CIERRE=time(23, 59),
            CA_NDIA=1,
            CA_NMES=1,
            CA_NANO=2026,
            CA_NCANTIDADCUPOS=10,
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO',
            PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=10,
        )
        secuencia = SECUENCIA.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR',
            SE_CNOMBRE='Despacho Terramar',
            SE_BHABILITADO=True,
        )
        etapa = ETAPA.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='INICIO_CARGA',
            ET_CNOMBRE='Inicio Carga',
            ET_NCANTIDADMAXIMA=1,
            ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            SC_NID=secuencia,
            ET_NID=etapa,
            SE_NPASO=1,
            SE_BHABILITADO=True,
            SE_BOBLIGATORIO=True,
        )
        citacion = CITACION.objects.create(
            id=citacion_id,
            US_NID=cls.propietario,
            EP_NID=empresa,
            PL_NID=planificacion,
            SC_NID=secuencia,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_FFECHAINICIO=timezone.now(),
            CI_NCUPO=1,
            CI_CTIPO='DESPACHO',
            CI_CESTADO='EN PROCESO',
        )
        SYSLOGGER.objects.create(
            US_NID=cls.propietario,
            EP_NID=empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Ingreso autorizado',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(citacion.id),
        )
        pasos_completados = [
            'Habilitar Operacion Planta',
            'Pesaje Entrada',
            views.PASO_CICLO_CARGA_TERRAMAR,
            'Pesaje Salida',
        ]
        if documentacion_completada:
            pasos_completados.append(views.PASO_DOCUMENTACION_TERRAMAR)
        for paso in pasos_completados:
            OPERACION_PLANTA_LOG.objects.create(
                US_NID=cls.propietario,
                EP_NID=empresa,
                PL_NID=planificacion,
                CI_NID=citacion,
                OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE='TEST',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
        return citacion

    def _completar_tareas_asistente(self, citacion):
        for paso in (views.PASO_DOCUMENTACION_TERRAMAR,):
            OPERACION_PLANTA_LOG.objects.get_or_create(
                US_NID=self.propietario,
                EP_NID=citacion.EP_NID,
                PL_NID=citacion.PL_NID,
                CI_NID=citacion,
                OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
        views._guardar_revision_conformidad_sbh(
            citacion, self.recepcion, 'SI', paso_operacion=views.PASO_DOCUMENTACION_TERRAMAR,
        )

    def test_38831_fila_y_navbar_comparten_resultado_rojo(self):
        citacion = CITACION.objects.select_related(
            'EP_NID', 'PL_NID', 'SC_NID',
        ).get(pk=38831)
        self.assertTrue(views.requiere_accion_operacion_planta(
            citacion, self.recepcion, 1, operacion_terminada=False,
        ))
        self.assertEqual(citacion.nombre_paso_activo, views.PASO_DOCUMENTACION_TERRAMAR)
        self.assertTrue(citacion.requiere_accion_usuario)
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 1,
        ))

        self.client.force_login(self.recepcion)
        session = self.client.session
        session['empresa_id'] = 2
        session.save()
        response = self.client.get(reverse('cit_listall_recepciones'), {
            'contexto': 'operacion_planta',
            'tipo': 'DESPACHO',
            'empresa_id': 1,
            '_empresa_id': 1,
        })
        self.assertEqual(response.status_code, 200)
        fila = next(item for item in response.context['object_list'] if item.id == 38831)
        self.assertTrue(fila.requiere_accion_usuario)
        self.assertEqual(response.context['empresa_activa'].id, 1)
        self.assertTrue(response.context['operacion_planta_tiene_pendiente'])
        self.assertContains(response, 'operacion-planta-global is-pending')
        self.assertContains(response, 'Acci&oacute;n pendiente en Operaci&oacute;n Planta')

    def test_context_processor_prioriza_empresa_explicita_y_no_cachea_empresa(self):
        request = RequestFactory().get('/', {'_empresa_id': 1})
        request.user = self.recepcion
        request.session = {'empresa_id': 2}
        contexto_1 = empresa_context(request)
        self.assertEqual(contexto_1['empresa_activa'].id, 1)
        self.assertEqual(request.session['empresa_id'], 1)
        self.assertTrue(contexto_1['operacion_planta_tiene_pendiente'])

        request_2 = RequestFactory().get('/', {'_empresa_id': 2})
        request_2.user = self.recepcion
        request_2.session = {'empresa_id': 1}
        contexto_2 = empresa_context(request_2)
        self.assertEqual(contexto_2['empresa_activa'].id, 2)
        self.assertTrue(contexto_2['operacion_planta_tiene_pendiente'])

    def test_al_completar_tareas_despacho_cambia_a_verde_si_no_quedan_tareas(self):
        self._completar_tareas_asistente(self.citacion_38831)
        self._completar_tareas_asistente(self.citacion_38840)
        citacion = CITACION.objects.select_related('EP_NID', 'PL_NID', 'SC_NID').get(pk=38831)
        self.assertFalse(views.requiere_accion_operacion_planta(
            citacion, self.recepcion, 1, operacion_terminada=False,
        ))
        self.assertEqual(citacion.nombre_paso_activo, 'Confirmar Salida')
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 1,
        ))

        html = render_to_string('includes/navigation.html', {
            'empresa_activa': self.empresa_1,
            'empresas_usuario': [],
            'total_empresas_usuario': 1,
            'operacion_planta_indicador_disponible': True,
            'operacion_planta_indicador_visible': True,
            'operacion_planta_tiene_pendiente': False,
        })
        self.assertIn('Sin acci&oacute;n pendiente en Operaci&oacute;n Planta', html)
        self.assertNotIn('operacion-planta-global is-pending', html)

    def test_varias_citaciones_short_circuit_y_aislamiento_por_empresa(self):
        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion_38840,
            OPL_CPASO=views.PASO_DOCUMENTACION_TERRAMAR,
        ).delete()
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 1,
        ))
        self._completar_tareas_asistente(self.citacion_38831)
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 1,
        ))
        self._completar_tareas_asistente(self.citacion_38840)
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 1,
        ))
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(
            self.recepcion, 2,
        ))

    def test_consultas_globales_son_acotadas_y_no_por_citacion(self):
        with CaptureQueriesContext(connection) as consultas:
            resultado = views.usuario_tiene_acciones_operacion_planta(
                self.recepcion, 1,
            )
        self.assertTrue(resultado)
        self.assertLessEqual(len(consultas), 15)

    def test_documentacion_historica_sin_conformidad_mantiene_rojo_para_revision(self):
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.recepcion, EP_NID=self.empresa_1,
            PL_NID=self.citacion_38831.PL_NID, CI_NID=self.citacion_38831,
            OPL_CPASO=views.PASO_DOCUMENTACION_TERRAMAR,
            OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.assertTrue(views.requiere_accion_operacion_planta(self.citacion_38831, self.recepcion, 1))
        self.assertEqual(self.citacion_38831.nombre_paso_activo, 'Documentación')

    def test_recepcion_sin_perfil_despacho_no_recibe_documentacion_terramar(self):
        PERFIL_USUARIO.objects.filter(
            US_NID=self.recepcion, PR_NID__PR_CCODIGO='ASISTENTE_DESPACHO',
        ).update(PE_BHABILITADO=False)
        self.assertFalse(views.requiere_accion_operacion_planta(self.citacion_38831, self.recepcion, 1))

    def test_cinco_asistentes_comparten_pendiente_hasta_que_mbarra_lo_resuelve(self):
        perfil = PERFIL.objects.get(PR_CCODIGO='ASISTENTE_DESPACHO')
        usuarios = [self.recepcion]
        for nombre in ('CGUERRERO', 'MBARRA', 'BSAAVEDRA', 'SCHAVEZ'):
            usuario = get_user_model().objects.create_user(nombre)
            for empresa in (self.empresa_1, self.empresa_2):
                USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil, PE_BHABILITADO=True)
            usuarios.append(usuario)
        destinatarios = {u.id for u in views.obtener_usuarios_por_perfil_empresa(1, 'ASISTENTE_DESPACHO')}
        self.assertEqual(destinatarios, {u.id for u in usuarios})
        for usuario in usuarios:
            self.assertTrue(views.usuario_tiene_acciones_operacion_planta(usuario, 1))

        mbarra = next(u for u in usuarios if u.username == 'MBARRA')
        log = OPERACION_PLANTA_LOG.objects.create(
            US_NID=mbarra, EP_NID=self.empresa_1,
            PL_NID=self.citacion_38831.PL_NID, CI_NID=self.citacion_38831,
            OPL_CPASO=views.PASO_DOCUMENTACION_TERRAMAR,
            OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        views._guardar_revision_conformidad_sbh(
            self.citacion_38831, mbarra, 'SI',
            paso_operacion=views.PASO_DOCUMENTACION_TERRAMAR,
        )
        views._guardar_revision_conformidad_sbh(
            self.citacion_38840, mbarra, 'SI',
            paso_operacion=views.PASO_DOCUMENTACION_TERRAMAR,
        )
        self.assertEqual(log.US_NID.username, 'MBARRA')
        for usuario in usuarios:
            self.assertFalse(views.usuario_tiene_acciones_operacion_planta(usuario, 1))
            self.assertTrue(views.usuario_tiene_acciones_operacion_planta(usuario, 2))

    def test_avisos_despacho_se_crean_y_resuelven_para_todos_por_empresa_y_camion(self):
        perfil = PERFIL.objects.get(PR_CCODIGO='ASISTENTE_DESPACHO')
        usuarios = [self.recepcion]
        for nombre in ('CGUERRERO', 'MBARRA', 'BSAAVEDRA', 'SCHAVEZ'):
            usuario = get_user_model().objects.create_user(nombre)
            for empresa in (self.empresa_1, self.empresa_2):
                USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
            usuarios.append(usuario)
        camion = SimpleNamespace(
            id=117, EP_NID=self.empresa_1, EP_NID_id=1,
            CPA_CPATENTE='AZSX11', CPA_CNOMBRE_CONDUCTOR='Conductor',
            CPA_CTRANSPORTISTA_DECLARADO='Transporte',
            CPA_FFECHALLEGADA=timezone.now(),
            trazabilidad_planificacion=SimpleNamespace(CI_NID_id=38831, PL_NID_id=10),
        )
        self.assertEqual(views.notificar_camion_patio_asistente_despacho(
            camion, self.propietario, origen='Guardia',
        ), 5)
        self.assertEqual(views.notificar_camion_patio_asistente_despacho(
            camion, self.propietario, origen='Guardia',
        ), 0)
        avisos = NOTIFICACION.objects.filter(
            EP_NID_id=1, NOT_BREAD=False,
            NOT_CURL=views._url_notificacion_camion_patio_asistente_despacho(camion),
        )
        self.assertEqual(set(avisos.values_list('USER_RECEIVER_ID_id', flat=True)),
                         {usuario.id for usuario in usuarios})
        self.assertEqual(views.resolver_notificaciones_camion_patio_asistente_despacho(camion), 5)
        self.assertFalse(avisos.exists())
        self.assertFalse(NOTIFICACION.objects.filter(EP_NID_id=2).exists())

    def test_aviso_documentacion_despacho_se_comparte_y_cierra_para_todos(self):
        perfil = PERFIL.objects.get(PR_CCODIGO='ASISTENTE_DESPACHO')
        usuarios = [self.recepcion]
        for nombre in ('CGUERRERO', 'MBARRA', 'BSAAVEDRA', 'SCHAVEZ'):
            usuario = get_user_model().objects.create_user(nombre)
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=self.empresa_1)
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
            usuarios.append(usuario)
        views._notificar_transicion_relleno(
            self.citacion_38831, self.propietario, 'ASISTENTE_DESPACHO',
            'documentacion_final', 'Documentación final pendiente.',
        )
        avisos = NOTIFICACION.objects.filter(
            EP_NID=self.empresa_1, NOT_BREAD=False,
            NOT_CURL=views._url_notificacion_relleno(
                self.citacion_38831, 'documentacion_final',
            ),
        )
        self.assertEqual(
            set(avisos.values_list('USER_RECEIVER_ID_id', flat=True)),
            {usuario.id for usuario in usuarios},
        )
        self.assertEqual(views._resolver_notificaciones_relleno(
            self.citacion_38831, 'documentacion_final',
        ), 5)
        self.assertFalse(avisos.exists())

    def test_avisos_operacionales_obsoletos_se_cierran_por_estado_y_url(self):
        self.citacion_38840.CI_CESTADO = 'TERMINADO'
        self.citacion_38840.CI_FFECHATERMINO = timezone.now()
        self.citacion_38840.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        casos = (
            (self.citacion_38840, 'carga_bodega', True),
            (self.citacion_38831, 'pesaje_salida', True),
            (self.citacion_38831, 'documentacion_final', False),
            (self.citacion_empresa_2, 'documentacion_final', False),
        )
        avisos = []
        for citacion, evento, _ in casos:
            avisos.append(NOTIFICACION.objects.create(
                USER_SENDER_ID=self.propietario,
                USER_RECEIVER_ID=self.recepcion,
                EP_NID=citacion.EP_NID,
                NOT_CCONTENIDO='Aviso operacional de prueba',
                NOT_CURL=views._url_notificacion_relleno(citacion, evento),
            ))
        self.assertEqual(views.resolver_notificaciones_operacionales_obsoletas(1), 2)
        for aviso, (_, _, esperado_leido) in zip(avisos, casos):
            aviso.refresh_from_db()
            self.assertEqual(aviso.NOT_BREAD, esperado_leido)
            self.assertEqual(bool(aviso.NOT_FFECHALEIDO), esperado_leido)

    def test_menu_asistente_despacho_sin_plan_muestra_bandejas_y_consulta_traslados(self):
        usuario = get_user_model().objects.create_user('MBARRA')
        for empresa in (self.empresa_1, self.empresa_2):
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)
        perfil = PERFIL.objects.get(PR_CCODIGO='ASISTENTE_DESPACHO')
        PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
        self.assertTrue(traslado_bodegas.usuario_puede_ver(usuario))
        self.assertFalse(traslado_bodegas.usuario_puede_planificar(usuario))

        request = RequestFactory().get('/', {'_empresa_id': 1})
        request.user = usuario
        request.session = {'empresa_id': 1}
        contexto = empresa_context(request)
        html = render_to_string('includes/component-navbar-inner.html', contexto, request=request)
        self.assertIn('Bandeja Operaci&oacute;n Planta', html)
        self.assertIn('Bandeja Operaciones Terminadas', html)
        self.assertIn('Traslados entre bodegas', html)

        request_2 = RequestFactory().get('/', {'_empresa_id': 2})
        request_2.user = usuario
        request_2.session = {'empresa_id': 2}
        contexto_2 = empresa_context(request_2)
        html_2 = render_to_string('includes/component-navbar-inner.html', contexto_2, request=request_2)
        self.assertIn('Bandeja Operaci&oacute;n Planta', html_2)
        self.assertNotIn('Traslados entre bodegas', html_2)

