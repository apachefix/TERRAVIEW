import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import recepcion_servicio as rs
from apps.home import despacho_servicio as ds
from apps.home import sap_di_api
from apps.home import views
from apps.home.context_processors import empresa_context
from apps.home.templatetags.permission_filters import es_encargado_bodega_servicio_empresa
from apps.home.models import (
    CAMION_PATIO,
    CITACION,
    CITACION_DOCUMENTO,
    CITACION_ITEM,
    DESPACHO_SERVICIO_DETALLE,
    DETALLE_SECUENCIA,
    EMPRESA,
    ETAPA,
    NOTIFICACION,
    OPERACION_PLANTA_LOG,
    PERFIL,
    PERFIL_USUARIO,
    PERMISO,
    RECEPCION_SERVICIO_DETALLE,
    SECUENCIA,
    SOCIONEGOCIO,
    SYSLOGGER,
    USERS_EMPRESA,
    VISTA,
)


class RecepcionServicioGeneralTests(TestCase):
    def setUp(self):
        def proveedor_sap(empresa_id, q=None, *, cardcode=None):
            proveedores = {
                1: [
                    {'CardCode': 'SERV-1', 'CardName': 'Proveedor Servicio Terramar', 'LicTradNum': '11111111-1'},
                    {'CardCode': 'P96568740', 'CardName': 'GASCO GLP S.A', 'LicTradNum': '96568740-8'},
                ],
                2: [
                    {'CardCode': 'SERV-2', 'CardName': 'Proveedor Servicio SBH', 'LicTradNum': '22222222-2'},
                    {'CardCode': 'P77783750', 'CardName': 'ABASTECIMIENTOS TECNICOS LIMITADA', 'LicTradNum': '77783750-8'},
                ],
            }
            filas = proveedores.get(empresa_id, [])
            if cardcode is not None:
                return [fila for fila in filas if fila['CardCode'] == cardcode]
            return [fila for fila in filas if q.lower() in ' '.join(fila.values()).lower()]

        self.sap_mock = patch.object(rs, 'consultar_proveedores_maestro_sap', side_effect=proveedor_sap)
        self.sap_mock.start()
        self.addCleanup(self.sap_mock.stop)

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser('rs_admin', 'rs_admin@example.com', 'test')
        cls.maesc = User.objects.create_user('MAESC', password='test')
        cls.jnovoa = User.objects.create_user('JNOVOA', password='test')
        cls.asistente_recepcion = User.objects.create_user('rs_asistente_recepcion', password='test')
        cls.guardia = User.objects.create_user('rs_guardia_porteria', password='test')
        cls.asistente_cd = User.objects.create_user('rs_asistente_cd', password='test')
        cls.mantencion = User.objects.create_user('rs_mantencion', password='test')
        cls.encargado = User.objects.create_user('rs_encargado_bodega', password='test')
        cls.encargado_segundo = User.objects.create_user('rs_encargado_bodega_2', password='test')

        cls.empresa_1 = EMPRESA.objects.create(
            id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='11-1',
            EP_CBASEDATOS='TEST1', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        cls.empresa_2 = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='22-2',
            EP_CBASEDATOS='TEST2', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )

        perfiles = {}
        for codigo, nombre in (
            ('PLAN', 'PLAN'),
            ('ASISTENTE_RECEPCION', 'ASISTENTE RECEPCION'),
            ('GUARDIA_PORTERIA', 'GUARDIA PORTERIA'),
            ('ASISTENTE_CD', 'ASISTENTE CD'),
            (rs.PERFIL_MANTENCION_SERVICIO_SBH, 'Mantención Servicio'),
            ('ENCARGADO_BODEGA', 'Encargado Bodega'),
        ):
            perfiles[codigo] = PERFIL.objects.create(
                US_NID=cls.admin, PR_CCODIGO=codigo, PR_CNOMBRE=nombre,
                PR_BHABILITADO=True,
            )
        for usuario, perfil in (
            (cls.maesc, perfiles['PLAN']),
            (cls.jnovoa, perfiles['PLAN']),
            (cls.asistente_recepcion, perfiles['ASISTENTE_RECEPCION']),
            (cls.guardia, perfiles['GUARDIA_PORTERIA']),
            (cls.asistente_cd, perfiles['ASISTENTE_CD']),
            (cls.mantencion, perfiles[rs.PERFIL_MANTENCION_SERVICIO_SBH]),
            (cls.encargado, perfiles['ENCARGADO_BODEGA']),
            (cls.encargado_segundo, perfiles['ENCARGADO_BODEGA']),
        ):
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil, PE_BHABILITADO=True)

        for usuario, empresa in (
            (cls.maesc, cls.empresa_2),
            (cls.jnovoa, cls.empresa_1),
            (cls.asistente_recepcion, cls.empresa_1),
            (cls.asistente_recepcion, cls.empresa_2),
            (cls.guardia, cls.empresa_1),
            (cls.guardia, cls.empresa_2),
            (cls.asistente_cd, cls.empresa_1),
            (cls.mantencion, cls.empresa_2),
            (cls.encargado, cls.empresa_1),
            (cls.encargado_segundo, cls.empresa_1),
        ):
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)

        cls.proveedor_1 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_1, SN_CCODIGO_SAP='SERV-1',
            SN_CRAZONSOCIAL='Proveedor Servicio Terramar', SN_CRUT='11111111-1',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.proveedor_2 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_2, SN_CCODIGO_SAP='SERV-2',
            SN_CRAZONSOCIAL='Proveedor Servicio SBH', SN_CRUT='22222222-2',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.proveedor_inactivo = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_1, SN_CCODIGO_SAP='SERV-X',
            SN_CRAZONSOCIAL='Proveedor Inactivo', SN_CRUT='33333333-3',
            SN_CTIPO='S', SN_BHABILITADO=False,
        )

    def planificar(self, usuario, empresa, proveedor, patente='RSVC10', tipo='GAS', token=None):
        self.client.force_login(usuario)
        fecha = timezone.localdate() + timedelta(days=1)
        return self.client.post(reverse('recepcion_servicio_registro'), {
            '_empresa_id': empresa.id,
            'section': 'planificacion',
            'idempotencia': str(token or uuid.uuid4()),
            'tipo_servicio': tipo,
            'proveedor_cardcode': proveedor.SN_CCODIGO_SAP,
            'patente': patente,
            'nombre_chofer': 'Chofer Servicio',
            'fecha': fecha.isoformat(),
            'hora': '10:30',
            'observacion': 'Visita de servicio',
        })

    def crear_detalle_1(self, patente='RSVC10', tipo='GAS'):
        response = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1,
            patente=patente, tipo=tipo,
        )
        self.assertEqual(response.status_code, 302, response.content)
        return RECEPCION_SERVICIO_DETALLE.objects.latest('id')

    def test_detalle_planificacion_recepcion_servicio_sin_citacion_item(self):
        detalle = self.crear_detalle_1(patente='RSNOITEM', tipo='GAS')
        citacion = detalle.CI_NID
        citacion.CI_CESTADO = views.CIT_TERMINADO
        citacion.CI_FFECHATERMINO = timezone.now()
        citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        self.assertFalse(CITACION_ITEM.objects.filter(CI_NID=citacion).exists())
        cantidad_antes = CITACION_ITEM.objects.count()
        self.client.force_login(self.jnovoa)

        with patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            respuesta = self.client.get(
                reverse('pla_listone', args=[citacion.PL_NID_id]),
                {'_empresa_id': self.empresa_1.id},
            )

        self.assertEqual(respuesta.status_code, 200, respuesta.content[:1000])
        self.assertContains(respuesta, str(citacion.id))
        self.assertContains(respuesta, 'Gas')
        self.assertEqual(CITACION_ITEM.objects.count(), cantidad_antes)

    def test_archivador_ve_accion_en_recepcion_y_usuario_comun_no(self):
        detalle = self.crear_detalle_1(patente='RSARCH1', tipo='GAS')
        url_archivo = reverse(
            'archivar_citacion_forzada', args=[detalle.CI_NID_id],
        )

        sin_permiso = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion',
            'estado': 'PENDIENTES',
        })
        self.assertEqual(sin_permiso.status_code, 200)
        self.assertNotContains(sin_permiso, f'href="{url_archivo}"')

        vista, _ = VISTA.objects.get_or_create(
            VI_CCODIGO='ARCHIVAR_CITACION_FORZADA',
            defaults={
                'US_NID': self.admin,
                'VI_CNOMBRE': 'ARCHIVAR_CITACION_FORZADA',
                'VI_BHABILITADO': True,
            },
        )
        perfil = PERFIL_USUARIO.objects.get(US_NID=self.jnovoa).PR_NID
        PERMISO.objects.update_or_create(
            PR_NID=perfil, VI_NID=vista,
            defaults={'US_NID': self.admin, 'PE_BHABILITADO': True},
        )

        autorizado = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion',
            'estado': 'PENDIENTES',
        })
        self.assertEqual(autorizado.status_code, 200)
        self.assertContains(autorizado, f'href="{url_archivo}"')
        self.assertContains(autorizado, 'Archivar citación')

    def test_consulta_y_reemplazo_legacy_sin_item_son_seguros(self):
        detalle = self.crear_detalle_1(patente='RSREEMPL', tipo='PALLET')
        citacion = detalle.CI_NID
        producto = views.obtener_producto_consulta_citacion(citacion)
        self.assertIsNone(views.obtener_citacion_item_legacy(citacion))
        self.assertEqual((producto['codigo'], producto['nombre']), ('PALLET', 'Pallet'))
        citaciones_antes = CITACION.objects.count()
        self.client.force_login(self.admin)

        respuesta = self.client.post(reverse('cit_replace', args=[citacion.id]))

        self.assertFalse(respuesta.json()['valid'])
        self.assertIn('no utiliza CITACION_ITEM', respuesta.json()['msg'])
        self.assertEqual(CITACION.objects.count(), citaciones_antes)
        self.assertFalse(CITACION_ITEM.objects.filter(CI_NID=citacion).exists())

    def confirmar_ingreso(self, detalle, usuario=None):
        self.client.force_login(usuario or self.guardia)
        return self.client.post(
            reverse('recepcion_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': detalle.EP_NID_id, 'patente': detalle.RSD_CPATENTE},
        )

    def crear_citacion_operacional_normal(self, *, tipo, codigo, planificacion, empresa=None):
        empresa = empresa or self.empresa_1
        secuencia = SECUENCIA.objects.create(
            US_NID=self.admin, EP_NID=empresa,
            SE_CTIPO=tipo, SE_CCODIGO=codigo, SE_CNOMBRE=codigo,
            SE_BHABILITADO=True,
        )
        etapa = ETAPA.objects.create(
            US_NID=self.admin, EP_NID=empresa,
            ET_CTIPO='OPERACION', ET_CCODIGO=f'{codigo}_INICIO',
            ET_CNOMBRE='Inicio', ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=self.admin, EP_NID=empresa,
            SC_NID=secuencia, ET_NID=etapa, SE_NPASO=1,
            SE_BHABILITADO=True, SE_BOBLIGATORIO=True,
        )
        citacion = CITACION.objects.create(
            US_NID=self.admin, EP_NID=empresa,
            PL_NID=planificacion, SC_NID=secuencia,
            CI_FFECHACITACION=timezone.now(), CI_FFECHAINICIO=timezone.now(),
            CI_NCUPO=1, CI_CTIPO=tipo, CI_CESTADO='EN PROCESO',
        )
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.admin, EP_NID=empresa,
            PL_NID=planificacion, CI_NID=citacion,
            OPL_CPASO='Habilitar Operacion Planta',
            OPL_CPERFIL_RESPONSABLE='GUARDIA PORTERIA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        SYSLOGGER.objects.create(
            US_NID=self.guardia, EP_NID=empresa,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(citacion.id),
        )
        return citacion

    def test_acceso_asistente_y_planificadores_por_empresa(self):
        casos_permitidos = (
            (self.asistente_recepcion, self.empresa_1),
            (self.asistente_recepcion, self.empresa_2),
            (self.maesc, self.empresa_2),
            (self.jnovoa, self.empresa_1),
        )
        for usuario, empresa in casos_permitidos:
            with self.subTest(usuario=usuario.username, empresa=empresa.id):
                self.client.force_login(usuario)
                response = self.client.get(reverse('recepcion_servicio_registro'), {
                    '_empresa_id': empresa.id, 'section': 'planificacion',
                })
                self.assertEqual(response.status_code, 200, response.content)
                self.assertContains(response, 'id="btn-nueva-planificacion-servicio"', html=False)
                self.assertContains(response, 'id="modalNuevaPlanificacionServicio"', html=False)
                for campo in (
                    'tipo_servicio', 'proveedor_cardcode', 'patente', 'nombre_chofer',
                    'fecha', 'hora', 'observacion',
                ):
                    self.assertContains(response, f'name="{campo}"', html=False)
                for tipo in ('GAS', 'PALLET', 'MAXIS', 'PETROLEO', 'NITROGENO'):
                    self.assertContains(response, f'value="{tipo}"', html=False)
        for usuario, empresa in (
            (self.jnovoa, self.empresa_2),
            (self.maesc, self.empresa_1),
            (self.asistente_cd, self.empresa_1),
        ):
            with self.subTest(usuario=usuario.username, empresa=empresa.id):
                self.client.force_login(usuario)
                response = self.client.get(reverse('recepcion_servicio_registro'), {
                    '_empresa_id': empresa.id, 'section': 'planificacion',
                })
                self.assertEqual(response.status_code, 403)

    def test_alias_seccion_y_proveedores_aislados(self):
        self.client.force_login(self.jnovoa)
        response = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'seccion': 'planificacion',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'api/sap/recepcion-servicio/proveedores/')
        self.assertNotContains(response, self.proveedor_1.SN_CRAZONSOCIAL)
        resultado = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
            '_empresa_id': 1, 'q': 'gasco',
        })
        self.assertEqual(resultado.status_code, 200)
        self.assertEqual(resultado.json()['results'][0]['id'], 'P96568740')

    def test_citacion_38809_equivalente_cambia_de_pendiente_a_activa_y_completada(self):
        detalle = self.crear_detalle_1(patente='GFDDSA', tipo='GAS')
        celda = f'<td>#{detalle.CI_NID_id}</td>'
        url = reverse('recepcion_servicio_registro')
        parametros = {'section': 'planificacion', '_empresa_id': 1}
        self.client.force_login(self.jnovoa)
        pendiente = self.client.get(url, {**parametros, 'estado': 'PENDIENTES'})
        self.assertContains(pendiente, celda)
        self.assertNotContains(self.client.get(url, {**parametros, 'estado': 'ACTIVOS'}), celda)

        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, views.CIT_EN_PROCESO)
        self.assertIsNotNone(detalle.CI_NID.CI_FFECHAINICIO)
        self.client.force_login(self.jnovoa)
        sin_estado = self.client.get(url, parametros)
        self.assertNotContains(sin_estado, celda)
        activos = self.client.get(url, {**parametros, 'estado': 'ACTIVOS'})
        self.assertContains(activos, celda)
        self.assertContains(activos, 'filtroEstado.addEventListener')
        self.assertNotContains(self.client.get(url, {**parametros, 'estado': 'PENDIENTES'}), celda)

        detalle.CI_NID.CI_CESTADO = views.CIT_TERMINADO
        detalle.CI_NID.CI_FFECHATERMINO = timezone.now()
        detalle.CI_NID.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        self.assertNotContains(self.client.get(url, {**parametros, 'estado': 'ACTIVOS'}), celda)
        self.assertContains(self.client.get(url, {**parametros, 'estado': 'COMPLETADOS'}), celda)

    def test_activos_aislados_por_empresa_y_excluye_archivadas(self):
        terramar = self.crear_detalle_1(patente='TERR100')
        self.assertEqual(self.confirmar_ingreso(terramar).status_code, 200)
        respuesta_sbh = self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2, patente='SBH100',
        )
        self.assertEqual(respuesta_sbh.status_code, 302)
        sbh = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='SBH100')
        self.assertEqual(self.confirmar_ingreso(sbh).status_code, 200)
        celda_terramar = f'<td>#{terramar.CI_NID_id}</td>'
        celda_sbh = f'<td>#{sbh.CI_NID_id}</td>'
        url = reverse('recepcion_servicio_registro')

        self.client.force_login(self.jnovoa)
        listado_terramar = self.client.get(url, {
            'section': 'planificacion', '_empresa_id': 1, 'estado': 'ACTIVOS',
        })
        self.assertContains(listado_terramar, celda_terramar)
        self.assertNotContains(listado_terramar, celda_sbh)
        self.client.force_login(self.maesc)
        listado_sbh = self.client.get(url, {
            'section': 'planificacion', '_empresa_id': 2, 'estado': 'ACTIVOS',
        })
        self.assertContains(listado_sbh, celda_sbh)
        self.assertNotContains(listado_sbh, celda_terramar)

        terramar.CI_NID.CI_BARCHIVADO = True
        terramar.CI_NID.save(update_fields=['CI_BARCHIVADO'])
        self.assertEqual(rs.estado(terramar), 'CERRADA')
        self.client.force_login(self.jnovoa)
        archivada = self.client.get(url, {
            'section': 'planificacion', '_empresa_id': 1, 'estado': 'ACTIVOS',
        })
        self.assertNotContains(archivada, celda_terramar)

    def test_endpoint_consulta_solo_empresa_autorizada(self):
        self.client.force_login(self.asistente_recepcion)
        for empresa_id, buscado, esperado in (
            (1, 'gasco', 'P96568740'),
            (2, 'serv', 'SERV-2'),
        ):
            with self.subTest(empresa=empresa_id):
                respuesta = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
                    '_empresa_id': empresa_id, 'q': buscado,
                })
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.json()['results'][0]['id'], esperado)
        sin_gasco = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
            '_empresa_id': 2, 'q': 'gasco',
        })
        self.assertEqual(sin_gasco.json()['results'], [])
        self.client.force_login(self.jnovoa)
        denegado = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
            '_empresa_id': 2, 'q': 'serv',
        })
        self.assertEqual(denegado.status_code, 403)

    def test_reutiliza_socio_local_y_actualiza_solo_maestro(self):
        self.proveedor_1.SN_CRAZONSOCIAL = 'Nombre anterior'
        self.proveedor_1.SN_CRUT = 'RUT anterior'
        self.proveedor_1.save(update_fields=['SN_CRAZONSOCIAL', 'SN_CRUT'])
        respuesta = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_1)
        self.assertEqual(respuesta.status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get()
        self.assertEqual(detalle.PRO_NID_id, self.proveedor_1.id)
        self.assertEqual(detalle.CI_NID.PRO_NID_id, self.proveedor_1.id)
        self.proveedor_1.refresh_from_db()
        self.assertEqual(self.proveedor_1.SN_CRAZONSOCIAL, 'Proveedor Servicio Terramar')
        self.assertEqual(self.proveedor_1.SN_CRUT, '11111111-1')
        self.assertEqual(SOCIONEGOCIO.objects.filter(EP_NID_id=1, SN_CCODIGO_SAP='SERV-1').count(), 1)

    def test_modal_reabierto_conserva_proveedor_preseleccionado(self):
        respuesta = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1, tipo='INVALIDO',
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, 'value="SERV-1" selected', status_code=400)
        self.assertContains(respuesta, 'Proveedor Servicio Terramar', status_code=400)

    def test_gasco_se_crea_desde_sap_terramar_y_persiste_fk(self):
        self.proveedor_1.SN_CCODIGO_SAP = 'P96568740'
        respuesta = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_1)
        self.assertEqual(respuesta.status_code, 302, respuesta.content)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.select_related('PRO_NID', 'CI_NID').get()
        self.assertEqual(detalle.PRO_NID.SN_CCODIGO_SAP, 'P96568740')
        self.assertEqual(detalle.PRO_NID.SN_CRAZONSOCIAL, 'GASCO GLP S.A')
        self.assertEqual(detalle.PRO_NID.SN_CRUT, '96568740-8')
        self.assertEqual(detalle.CI_NID.PRO_NID_id, detalle.PRO_NID_id)
        listado = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion', 'estado': 'TODOS',
        })
        self.assertContains(listado, 'GASCO GLP S.A')

    def test_sbh_crea_socio_de_su_empresa(self):
        self.proveedor_2.SN_CCODIGO_SAP = 'P77783750'
        respuesta = self.planificar(self.maesc, self.empresa_2, self.proveedor_2)
        self.assertEqual(respuesta.status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get()
        self.assertEqual(detalle.PRO_NID.EP_NID_id, 2)
        self.assertEqual(detalle.PRO_NID.SN_CCODIGO_SAP, 'P77783750')
        self.assertEqual(detalle.PRO_NID.SN_CRAZONSOCIAL, 'ABASTECIMIENTOS TECNICOS LIMITADA')
        self.assertEqual(detalle.PRO_NID.SN_CRUT, '77783750-8')

    def test_codigo_invalido_inactivo_y_sap_caido_no_guardan(self):
        self.proveedor_1.SN_CCODIGO_SAP = 'NO-EXISTE'
        invalido = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_1)
        self.assertEqual(invalido.status_code, 400)
        self.assertContains(invalido, 'no existe o no está activo', status_code=400)
        self.proveedor_1.SN_CCODIGO_SAP = 'CONGELADO'
        congelado = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_1)
        self.assertEqual(congelado.status_code, 400)
        with patch.object(rs, 'consultar_proveedores_maestro_sap', side_effect=OSError('HANA caído')):
            error_post = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_1)
            error_get = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
                '_empresa_id': 1, 'q': 'gasco',
            })
        self.assertEqual(error_post.status_code, 400)
        self.assertContains(error_post, 'No fue posible consultar proveedores SAP.', status_code=400)
        self.assertEqual(error_get.status_code, 503)
        self.assertEqual(error_get.json()['message'], 'No fue posible consultar proveedores SAP.')
        self.assertEqual(RECEPCION_SERVICIO_DETALLE.objects.count(), 0)

    def test_asistente_recepcion_puede_crear_en_empresa_asignada(self):
        response = self.planificar(
            self.asistente_recepcion, self.empresa_2, self.proveedor_2,
            patente='as-r 200', tipo='NITROGENO',
        )
        self.assertEqual(response.status_code, 302, response.content)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get()
        self.assertEqual(detalle.EP_NID_id, self.empresa_2.id)
        self.assertEqual(detalle.RSD_CPATENTE, 'ASR200')
        self.assertEqual(detalle.RSD_CTIPO_SERVICIO, 'NITROGENO')

    def test_campos_obligatorios_se_validan_en_backend(self):
        fecha = (timezone.localdate() + timedelta(days=1)).isoformat()
        base = {
            '_empresa_id': self.empresa_1.id,
            'section': 'planificacion',
            'idempotencia': str(uuid.uuid4()),
            'tipo_servicio': 'GAS',
            'proveedor_cardcode': self.proveedor_1.SN_CCODIGO_SAP,
            'patente': 'REQ100',
            'nombre_chofer': 'Chofer Requerido',
            'fecha': fecha,
            'hora': '10:30',
            'observacion': 'Validación',
        }
        self.client.force_login(self.jnovoa)
        for campo in ('tipo_servicio', 'proveedor_cardcode', 'patente', 'nombre_chofer', 'fecha', 'hora'):
            with self.subTest(campo=campo):
                datos = base.copy()
                datos['idempotencia'] = str(uuid.uuid4())
                datos[campo] = ''
                response = self.client.post(reverse('recepcion_servicio_registro'), datos)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertContains(response, 'modalNuevaPlanificacionServicio', status_code=400)
                self.assertContains(
                    response,
                    "jQuery('#modalNuevaPlanificacionServicio').modal('show')",
                    status_code=400,
                )
        self.assertEqual(RECEPCION_SERVICIO_DETALLE.objects.count(), 0)
        self.assertEqual(CITACION.objects.count(), 0)

    def test_crea_gas_repetible_idempotente_y_sin_camion_patio(self):
        token = uuid.uuid4()
        primera = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1,
            patente='ga-s 100', token=token,
        )
        repetida = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1,
            patente='GAS100', token=token,
        )
        segunda_visita = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1,
            patente='GAS100', token=uuid.uuid4(),
        )
        self.assertEqual((primera.status_code, repetida.status_code, segunda_visita.status_code), (302, 302, 302))
        detalles = RECEPCION_SERVICIO_DETALLE.objects.filter(RSD_CPATENTE='GAS100')
        self.assertEqual(detalles.count(), 2)
        self.assertEqual(set(detalles.values_list('RSD_CTIPO_SERVICIO', flat=True)), {'GAS'})
        self.assertEqual(CAMION_PATIO.objects.filter(CI_NID_id__in=detalles.values('CI_NID_id')).count(), 0)
        self.assertEqual(CITACION.objects.filter(
            pk__in=detalles.values('CI_NID_id'),
            EP_NID=self.empresa_1,
            PL_NID__isnull=False,
            SC_NID__SE_CCODIGO=rs.SECUENCIA_CODIGO,
        ).count(), 2)
        self.assertEqual(SECUENCIA.objects.filter(EP_NID=1, SE_CCODIGO=rs.SECUENCIA_CODIGO).count(), 1)
        self.assertGreaterEqual(NOTIFICACION.objects.filter(EP_NID=1, USER_RECEIVER_ID=self.guardia).count(), 2)
        self.client.force_login(self.jnovoa)
        listado = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion', 'estado': 'TODOS',
        })
        self.assertContains(listado, 'GAS100')

    def test_empresa_y_proveedor_ajenos_bloqueados_backend(self):
        bloqueado = self.planificar(self.jnovoa, self.empresa_2, self.proveedor_2)
        self.assertEqual(bloqueado.status_code, 403)
        proveedor_ajeno = self.planificar(self.jnovoa, self.empresa_1, self.proveedor_2)
        self.assertEqual(proveedor_ajeno.status_code, 400)
        self.assertEqual(RECEPCION_SERVICIO_DETALLE.objects.count(), 0)

    def test_estado_camion_encuentra_solo_proceso_vivo(self):
        detalle = self.crear_detalle_1('LIVE10')
        self.client.force_login(self.guardia)
        response = self.client.get(reverse('estado_camion_ajax'), {
            '_empresa_id': 1, 'patente': 'live-10',
        })
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload['tipo_resultado'], rs.RESULTADO_PLANIFICADA)
        self.assertEqual(payload['data']['candidatos'][0]['citacion_id'], detalle.CI_NID_id)
        detalle.CI_NID.CI_CESTADO = views.CIT_TERMINADO
        detalle.CI_NID.CI_FFECHATERMINO = timezone.now()
        detalle.CI_NID.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        terminado = self.client.get(reverse('estado_camion_ajax'), {
            '_empresa_id': 1, 'patente': 'LIVE10',
        })
        self.assertNotEqual(terminado.json().get('tipo_resultado'), rs.RESULTADO_PLANIFICADA)

    def test_guardia_confirma_ingreso_una_vez_y_habilita_operacion(self):
        detalle = self.crear_detalle_1('ENTRY10')
        primera = self.confirmar_ingreso(detalle)
        segunda = self.confirmar_ingreso(detalle)
        self.assertEqual((primera.status_code, segunda.status_code), (200, 200))
        self.assertTrue(segunda.json()['idempotent'])
        self.assertEqual(CAMION_PATIO.objects.filter(CI_NID_id=detalle.CI_NID_id).count(), 1)
        self.assertEqual(SYSLOGGER.objects.filter(
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(detalle.CI_NID_id),
        ).count(), 1)
        detalle.CI_NID.refresh_from_db()
        self.assertTrue(views.citacion_habilitada_operacion(detalle.CI_NID))
        self.assertEqual(NOTIFICACION.objects.filter(
            EP_NID=1, USER_RECEIVER_ID=self.encargado,
            NOT_CCONTENIDO__contains=f'#{detalle.CI_NID_id}',
        ).count(), 1)

    def test_empresa_2_sin_mantencion_no_inventa_destinatario(self):
        PERFIL_USUARIO.objects.filter(US_NID=self.mantencion).update(PE_BHABILITADO=False)
        detalle = self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2, patente='SBH200',
        )
        self.assertEqual(detalle.status_code, 302)
        registro = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='SBH200')
        response = self.confirmar_ingreso(registro)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['notificados_mantencion_servicio'], 0)

    def test_operacion_tiene_dos_pasos_y_ui_sin_sap_calidad_pesaje(self):
        detalle = self.crear_detalle_1('FLOW10')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        citacion = CITACION.objects.select_related('SC_NID').get(pk=detalle.CI_NID_id)
        nombre, pasos = views.obtener_pasos_operacion_citacion(citacion)
        self.assertEqual(nombre, 'RECEPCIÓN SERVICIO')
        self.assertEqual(list(pasos), list(rs.pasos_operacion(1)))
        self.client.force_login(self.encargado)
        response = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 1})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'Recepción Conforme')
        self.assertContains(response, 'Confirmar Salida')
        self.assertNotContains(response, 'operacion-sap-recepcion-preview-card')
        self.assertNotContains(response, 'Análisis y Calidad')
        self.assertNotContains(response, 'Finalizar Pesaje Entrada')
        self.assertNotContains(response, 'Finalizar Pesaje Salida')

    def test_recepcion_conforme_documentos_acumulativos_e_idempotencia(self):
        detalle = self.crear_detalle_1('DOCS10')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        self.client.force_login(self.encargado)
        with tempfile.TemporaryDirectory() as folder:
            original = views.EXPEDIENTE_CITACION_ROOT
            views.EXPEDIENTE_CITACION_ROOT = folder
            try:
                response = self.client.post(
                    reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]),
                    {
                        '_empresa_id': 1,
                        'recepcion_conforme': 'SI',
                        'observacion': 'Servicio recibido conforme.',
                        'documentos': [
                            SimpleUploadedFile('uno.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
                            SimpleUploadedFile('dos.png', b'png-test', content_type='image/png'),
                        ],
                    },
                )
                self.assertEqual(response.status_code, 302, response.content)
                documentos = CITACION_DOCUMENTO.objects.filter(
                    CI_NID_id=detalle.CI_NID_id,
                    CD_CTIPO=CITACION_DOCUMENTO.TIPO_RECEPCION_SERVICIO,
                )
                self.assertEqual(documentos.count(), 2)
                self.assertEqual(documentos.filter(CD_BACTIVO=True).count(), 2)
                repetida = self.client.post(
                    reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]),
                    {
                        '_empresa_id': 1,
                        'recepcion_conforme': 'SI',
                        'documentos': SimpleUploadedFile('tres.jpg', b'jpg-test', content_type='image/jpeg'),
                    },
                )
                self.assertEqual(repetida.status_code, 302)
                self.assertEqual(documentos.count(), 2)
                self.assertTrue(all(Path(doc.CD_CRUTA_ARCHIVO).is_file() for doc in documentos))
            finally:
                views.EXPEDIENTE_CITACION_ROOT = original
        citacion = CITACION.objects.get(pk=detalle.CI_NID_id)
        self.assertTrue(citacion.CI_BCONFORME)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=rs.PASO_RECEPCION_CONFORME,
        ).count(), 1)
        self.assertEqual(NOTIFICACION.objects.filter(
            EP_NID=1, USER_RECEIVER_ID=self.guardia,
            NOT_CCONTENIDO__contains=f'#{citacion.id}',
        ).count(), 2)

    def test_confirmar_salida_solo_guardia_cierra_citacion_y_camion(self):
        detalle = self.crear_detalle_1('EXIT10')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        self.client.force_login(self.encargado)
        conforme = self.client.post(
            reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'recepcion_conforme': 'NO', 'observacion': 'Recepción observada.'},
        )
        self.assertEqual(conforme.status_code, 302)
        indebido = self.client.post(
            reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'paso': rs.PASO_CONFIRMAR_SALIDA},
        )
        self.assertEqual(indebido.status_code, 403, indebido.content)
        self.client.force_login(self.guardia)
        salida = self.client.post(
            reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'paso': rs.PASO_CONFIRMAR_SALIDA, 'observacion': 'Salida física confirmada.'},
        )
        self.assertEqual(salida.status_code, 200, salida.content)
        citacion = CITACION.objects.get(pk=detalle.CI_NID_id)
        camion = CAMION_PATIO.objects.get(CI_NID=citacion)
        self.assertEqual(citacion.CI_CESTADO, views.CIT_TERMINADO)
        self.assertIsNotNone(citacion.CI_FFECHATERMINO)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=rs.PASO_CONFIRMAR_SALIDA,
        ).count(), 1)

    def test_encargado_bodega_responsable_y_asistente_cd_solo_lectura(self):
        detalle = self.crear_detalle_1('ROLRS1')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        citacion = detalle.CI_NID
        self.assertEqual(
            views.obtener_pasos_operacion_citacion(citacion)[1][0],
            (rs.PASO_RECEPCION_CONFORME, [rs.PERFIL_ENCARGADO_BODEGA]),
        )

        self.client.force_login(self.asistente_cd)
        lectura = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 1})
        self.assertEqual(lectura.status_code, 200)
        self.assertContains(lectura, 'Responsable: Encargado Bodega')
        self.assertContains(lectura, 'Solo lectura: este paso corresponde a Encargado Bodega')
        denegado = self.client.post(reverse('operacion_planta_recepcion_servicio_conforme', args=[citacion.id]), {
            '_empresa_id': 1, 'recepcion_conforme': 'SI',
        })
        self.assertEqual(denegado.status_code, 302)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=rs.PASO_RECEPCION_CONFORME).exists())
        observacion_denegada = self.client.post(reverse('ajax_operacion_planta_guardar_observacion', args=[citacion.id]), {
            '_empresa_id': 1, 'paso_operacion': rs.PASO_RECEPCION_CONFORME,
            'observacion': 'No autorizado.',
        })
        self.assertEqual(observacion_denegada.status_code, 403)

        self.client.force_login(self.encargado)
        operable = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 1})
        self.assertEqual(operable.status_code, 200)
        self.assertContains(operable, 'Registrar Recepción Conforme')
        self.assertNotContains(operable, 'Solo lectura: este paso corresponde a Encargado Bodega')
        observacion = self.client.post(reverse('ajax_operacion_planta_guardar_observacion', args=[citacion.id]), {
            '_empresa_id': 1, 'paso_operacion': rs.PASO_RECEPCION_CONFORME,
            'observacion': 'Servicio revisado por bodega.',
        })
        self.assertEqual(observacion.status_code, 200, observacion.content)
        self.assertTrue(observacion.json()['success'])

    def test_encargado_bodega_exige_empresa_perfil_y_asignacion_habilitados(self):
        detalle = self.crear_detalle_1('ROLRS2')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        url = reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id])
        perfil = PERFIL.objects.get(PR_CCODIGO=rs.PERFIL_ENCARGADO_BODEGA)
        asignacion = PERFIL_USUARIO.objects.get(US_NID=self.encargado, PR_NID=perfil)
        membresia = USERS_EMPRESA.objects.get(US_NID=self.encargado, EP_NID=self.empresa_1)
        for campo, objeto in (
            ('empresa', membresia),
            ('perfil', perfil),
            ('asignacion', asignacion),
        ):
            with self.subTest(campo=campo):
                if campo == 'empresa':
                    objeto.delete()
                elif campo == 'perfil':
                    objeto.PR_BHABILITADO = False
                    objeto.save(update_fields=['PR_BHABILITADO'])
                else:
                    objeto.PE_BHABILITADO = False
                    objeto.save(update_fields=['PE_BHABILITADO'])
                self.client.force_login(self.encargado)
                respuesta = self.client.post(url, {'_empresa_id': 1, 'recepcion_conforme': 'SI'})
                self.assertEqual(respuesta.status_code, 302)
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID_id=detalle.CI_NID_id, OPL_CPASO=rs.PASO_RECEPCION_CONFORME).exists())
                if campo == 'empresa':
                    USERS_EMPRESA.objects.create(US_NID=self.encargado, EP_NID=self.empresa_1)
                elif campo == 'perfil':
                    objeto.PR_BHABILITADO = True
                    objeto.save(update_fields=['PR_BHABILITADO'])
                else:
                    objeto.PE_BHABILITADO = True
                    objeto.save(update_fields=['PE_BHABILITADO'])

    def test_notificaciones_todos_encargados_y_cierre_hermanas(self):
        detalle = self.crear_detalle_1('ROLRS3')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        citacion = detalle.CI_NID
        avisos = NOTIFICACION.objects.filter(
            EP_NID_id=1, NOT_CCONTENIDO__contains=f'#{citacion.id}',
        ).filter(NOT_CCONTENIDO__contains='Recepción Conforme')
        self.assertEqual(set(avisos.values_list('USER_RECEIVER_ID_id', flat=True)), {self.encargado.id, self.encargado_segundo.id})
        self.assertEqual(avisos.filter(NOT_BREAD=False).count(), 2)
        self.assertFalse(avisos.filter(USER_RECEIVER_ID=self.asistente_cd).exists())
        self.client.force_login(self.encargado)
        url = reverse('operacion_planta_recepcion_servicio_conforme', args=[citacion.id])
        self.assertEqual(self.client.post(url, {'_empresa_id': 1, 'recepcion_conforme': 'SI'}).status_code, 302)
        self.assertEqual(avisos.filter(NOT_BREAD=True, NOT_FFECHALEIDO__isnull=False).count(), 2)
        self.client.force_login(self.encargado_segundo)
        self.assertEqual(self.client.post(url, {'_empresa_id': 1, 'recepcion_conforme': 'NO'}).status_code, 302)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=rs.PASO_RECEPCION_CONFORME).count(), 1)

    def test_sin_encargados_no_falla_y_asignacion_futura_funciona(self):
        PERFIL_USUARIO.objects.filter(PR_NID__PR_CCODIGO=rs.PERFIL_ENCARGADO_BODEGA).update(PE_BHABILITADO=False)
        detalle = self.crear_detalle_1('ROLRS4')
        with self.assertLogs('apps.home.recepcion_servicio', level='WARNING') as logs:
            respuesta = self.confirmar_ingreso(detalle)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('no hay usuarios activos', logs.output[0])
        self.assertEqual(views.obtener_paso_activo_operacion(detalle.CI_NID)[0], rs.PASO_RECEPCION_CONFORME)
        PERFIL_USUARIO.objects.filter(US_NID=self.encargado, PR_NID__PR_CCODIGO=rs.PERFIL_ENCARGADO_BODEGA).update(PE_BHABILITADO=True)
        self.client.force_login(self.encargado)
        self.assertTrue(views.usuario_es_encargado_bodega_servicio(self.encargado, 1))
        self.assertEqual(self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {'_empresa_id': 1}).status_code, 200)

    def test_empresa_2_asigna_recepcion_conforme_a_mantencion(self):
        self.assertEqual(list(rs.pasos_operacion(2)), list(rs.PASOS_OPERACION))
        USERS_EMPRESA.objects.create(US_NID=self.asistente_cd, EP_NID=self.empresa_2)
        respuesta = self.planificar(self.maesc, self.empresa_2, self.proveedor_2, patente='ROLRS5')
        self.assertEqual(respuesta.status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='ROLRS5')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        self.assertTrue(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.mantencion,
            NOT_CCONTENIDO__contains='Recepción Conforme', NOT_BREAD=False,
        ).exists())
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.asistente_cd,
            NOT_CCONTENIDO__contains='Recepción Conforme',
        ).exists())
        self.client.force_login(self.asistente_cd)
        operacion = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {'_empresa_id': 2})
        self.assertContains(operacion, 'Responsable: Mantención Servicio')
        self.assertEqual(self.client.post(reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]), {
            '_empresa_id': 2, 'recepcion_conforme': 'SI',
        }).status_code, 403)
        self.client.force_login(self.mantencion)
        operacion = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {'_empresa_id': 2})
        self.assertEqual(operacion.status_code, 200)
        self.assertContains(operacion, 'Registrar Recepción Conforme')
        self.assertEqual(self.client.post(reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]), {
            '_empresa_id': 2, 'recepcion_conforme': 'SI',
        }).status_code, 302)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.get(CI_NID_id=detalle.CI_NID_id, OPL_CPASO=rs.PASO_RECEPCION_CONFORME).OPL_CPERFIL_RESPONSABLE, rs.PERFIL_MANTENCION_SERVICIO_SBH)
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.mantencion,
            NOT_CCONTENIDO__contains='Recepción Conforme', NOT_BREAD=False,
        ).exists())

    def test_mantencion_planifica_solo_recepcion_servicio_sbh_y_ve_menus(self):
        self.assertTrue(views.usuario_es_mantencion_servicio_sbh(self.mantencion, 2))
        self.assertFalse(views.usuario_es_mantencion_servicio_sbh(self.mantencion, 1))
        self.assertFalse(views.usuario_es_planificador(self.mantencion))
        self.client.force_login(self.mantencion)
        pantalla = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        })
        self.assertEqual(pantalla.status_code, 200, pantalla.content)
        self.assertContains(pantalla, '<span class="pcoded-mtext">Servicios</span>')
        self.assertContains(pantalla, '<span class="pcoded-mtext">Operaci&oacute;n Planta</span>')
        self.assertContains(pantalla, 'Recepci&oacute;n</a>')
        self.assertNotContains(pantalla, 'despacho-servicio/registro/')
        self.assertFalse(pantalla.context['operacion_planta_tiene_pendiente'])
        self.assertEqual(self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
            '_empresa_id': 2, 'q': 'Proveedor Servicio SBH',
        }).status_code, 200)
        for indice, (tipo, _) in enumerate(RECEPCION_SERVICIO_DETALLE.TipoServicio.choices, start=1):
            with self.subTest(tipo=tipo):
                respuesta = self.planificar(
                    self.mantencion, self.empresa_2, self.proveedor_2,
                    patente=f'MANT{indice:03d}', tipo=tipo,
                )
                self.assertEqual(respuesta.status_code, 302, respuesta.content)
                self.assertTrue(RECEPCION_SERVICIO_DETALLE.objects.filter(
                    EP_NID_id=2, RSD_CPATENTE=f'MANT{indice:03d}',
                    RSD_CTIPO_SERVICIO=tipo,
                ).exists())
        self.assertEqual(self.client.get(reverse('despacho_servicio_registro'), {
            '_empresa_id': 2,
        }).status_code, 403)
        self.assertEqual(self.client.post(reverse('crear_planificacion_citacion'), {
            '_empresa_id': 2,
        }).status_code, 403)
        self.assertNotEqual(self.client.get(reverse('pla_addone'), {
            '_empresa_id': 2, 'tipo': 'RECEPCION',
        }).status_code, 200)
        self.assertEqual(self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion',
        }).status_code, 403)

    def test_mantencion_exige_perfil_habilitado_y_empresa(self):
        impostor = get_user_model().objects.create_user('MANTENCION', password='test')
        USERS_EMPRESA.objects.create(US_NID=impostor, EP_NID=self.empresa_2)
        self.assertFalse(views.usuario_es_mantencion_servicio_sbh(impostor, 2))
        self.client.force_login(impostor)
        self.assertEqual(self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        }).status_code, 403)
        PERFIL_USUARIO.objects.filter(US_NID=self.mantencion).update(PE_BHABILITADO=False)
        self.assertFalse(views.usuario_es_mantencion_servicio_sbh(self.mantencion, 2))
        self.client.force_login(self.mantencion)
        self.assertEqual(self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        }).status_code, 403)
        PERFIL_USUARIO.objects.filter(US_NID=self.mantencion).update(PE_BHABILITADO=True)
        PERFIL.objects.filter(PR_CCODIGO=rs.PERFIL_MANTENCION_SERVICIO_SBH).update(PR_BHABILITADO=False)
        self.assertFalse(views.usuario_es_mantencion_servicio_sbh(self.mantencion, 2))
        PERFIL.objects.filter(PR_CCODIGO=rs.PERFIL_MANTENCION_SERVICIO_SBH).update(PR_BHABILITADO=True)
        USERS_EMPRESA.objects.filter(US_NID=self.mantencion, EP_NID=self.empresa_2).delete()
        self.assertFalse(views.usuario_es_mantencion_servicio_sbh(self.mantencion, 2))
        self.assertFalse(views.usuario_puede_operar_operacion_planta(self.mantencion, 2))
        self.assertEqual(self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        }).status_code, 403)

    def test_menu_y_bandeja_del_encargado_solo_empresa_1_servicio(self):
        detalle = self.crear_detalle_1('ROLRS6')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        self.assertTrue(es_encargado_bodega_servicio_empresa(self.encargado, 1))
        self.assertFalse(es_encargado_bodega_servicio_empresa(self.encargado, 2))
        self.client.force_login(self.encargado)
        bandeja = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertEqual(bandeja.status_code, 200, bandeja.content)
        self.assertContains(bandeja, f'#{detalle.CI_NID_id}')
        self.assertContains(bandeja, 'Operaci&oacute;n Planta')
        self.assertContains(bandeja, 'tipo=SERVICIO')
        recepciones = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'RECEPCION',
        })
        self.assertEqual(recepciones.status_code, 200)
        self.assertNotIn(detalle.CI_NID_id, [item.id for item in recepciones.context['object_list']])
        self.assertEqual(self.client.get(reverse('cit_listall_recepciones'), {'_empresa_id': 1}).status_code, 403)
        despacho = self.client.get(reverse('cit_listall_despachos'), {'_empresa_id': 1})
        self.assertEqual(despacho.status_code, 403)

    def test_bandeja_operacion_categorias_excluyentes_y_destino_servicio(self):
        detalle = self.crear_detalle_1('TABS01')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        normal = self.crear_citacion_operacional_normal(
            tipo='RECEPCION', codigo='RECEPCION_TERRAMAR',
            planificacion=detalle.CI_NID.PL_NID,
        )
        despacho = self.crear_citacion_operacional_normal(
            tipo='DESPACHO', codigo='DESPACHO_TERRAMAR',
            planificacion=detalle.CI_NID.PL_NID,
        )
        USERS_EMPRESA.objects.create(US_NID=self.admin, EP_NID=self.empresa_1)
        self.client.force_login(self.admin)
        ids_por_tipo = {}
        for tipo in ('RECEPCION', 'DESPACHO', 'SERVICIO'):
            respuesta = self.client.get(reverse('cit_listall_recepciones'), {
                '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': tipo,
            })
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            ids_por_tipo[tipo] = {fila.id for fila in respuesta.context['object_list']}
            self.assertContains(respuesta, 'Operaci&oacute;n Planta')
        self.assertEqual(ids_por_tipo['RECEPCION'], {normal.id})
        self.assertEqual(ids_por_tipo['DESPACHO'], {despacho.id})
        self.assertEqual(ids_por_tipo['SERVICIO'], {detalle.CI_NID_id})
        servicio = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertContains(servicio, f'{reverse("operacion_planta_citacion", args=[detalle.CI_NID_id])}?_empresa_id=1')

    def test_bandeja_servicio_excluye_finalizados_y_otra_empresa(self):
        activo = self.crear_detalle_1('TABS02')
        self.assertEqual(self.confirmar_ingreso(activo).status_code, 200)
        terminado = self.crear_detalle_1('TABS03')
        self.assertEqual(self.confirmar_ingreso(terminado).status_code, 200)
        CITACION.objects.filter(pk=terminado.CI_NID_id).update(
            CI_CESTADO=views.CIT_TERMINADO, CI_FFECHATERMINO=timezone.now(),
        )
        self.assertEqual(self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2, patente='TABS04',
        ).status_code, 302)
        otra_empresa = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='TABS04')
        self.assertEqual(self.confirmar_ingreso(otra_empresa).status_code, 200)
        USERS_EMPRESA.objects.create(US_NID=self.admin, EP_NID=self.empresa_1)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            {fila.id for fila in respuesta.context['object_list']},
            {activo.CI_NID_id},
        )
        historial = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta_terminadas', 'tipo': 'SERVICIO',
        })
        self.assertEqual(historial.status_code, 200)
        self.assertEqual(
            {fila.id for fila in historial.context['object_list']},
            {terminado.CI_NID_id},
        )

    def test_tab_servicio_preserva_filtros_validos_y_es_visible_para_asistente_bodega(self):
        detalle = self.crear_detalle_1('TABS05')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        normal = self.crear_citacion_operacional_normal(
            tipo='RECEPCION', codigo='RECEPCION_TERRAMAR',
            planificacion=detalle.CI_NID.PL_NID,
        )
        USERS_EMPRESA.objects.create(US_NID=self.admin, EP_NID=self.empresa_1)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'RECEPCION',
            'fecha_desde': timezone.localdate().isoformat(),
            'proveedor': self.proveedor_1.id,
            'secuencia': normal.SC_NID_id,
        })
        self.assertEqual(respuesta.status_code, 200)
        url_servicio = respuesta.context['tab_urls']['SERVICIO']
        params = parse_qs(urlsplit(url_servicio).query)
        self.assertEqual(params['contexto'], ['operacion_planta'])
        self.assertEqual(params['tipo'], ['SERVICIO'])
        self.assertEqual(params['_empresa_id'], ['1'])
        self.assertEqual(params['fecha_desde'], [timezone.localdate().isoformat()])
        self.assertEqual(params['proveedor'], [str(self.proveedor_1.id)])
        self.assertNotIn('secuencia', params)

        User = get_user_model()
        bodega = User.objects.create_user('rs_asistente_bodega_tabs', password='test')
        perfil = PERFIL.objects.create(
            US_NID=self.admin, PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega', PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(US_NID=bodega, PR_NID=perfil, PE_BHABILITADO=True)
        USERS_EMPRESA.objects.create(US_NID=bodega, EP_NID=self.empresa_1)
        self.client.force_login(bodega)
        bandeja = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertEqual(bandeja.status_code, 200)
        self.assertContains(bandeja, 'tipo=SERVICIO')
        self.assertIn(detalle.CI_NID_id, [fila.id for fila in bandeja.context['object_list']])

        lector = User.objects.create_user('rs_lector_citaciones_tabs', password='test')
        perfil_lector = PERFIL.objects.create(
            US_NID=self.admin, PR_CCODIGO='LECTOR_CITACIONES_TABS',
            PR_CNOMBRE='Lector de citaciones', PR_BHABILITADO=True,
        )
        vista = VISTA.objects.create(
            US_NID=self.admin, VI_CCODIGO='cit_listall_tabs',
            VI_CNOMBRE='cit_listall', VI_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(US_NID=lector, PR_NID=perfil_lector, PE_BHABILITADO=True)
        PERMISO.objects.create(US_NID=self.admin, PR_NID=perfil_lector, VI_NID=vista, PE_BHABILITADO=True)
        USERS_EMPRESA.objects.create(US_NID=lector, EP_NID=self.empresa_1)
        self.client.force_login(lector)
        lectura = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'RECEPCION',
        })
        self.assertEqual(lectura.status_code, 200)
        self.assertNotContains(lectura, 'tipo=SERVICIO')
        prohibido = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertEqual(prohibido.status_code, 403)

    def test_nombre_usuario_no_sustituye_perfil_y_usuario_inactivo_no_recibe_aviso(self):
        User = get_user_model()
        impostor = User.objects.create_user('ENCARGADO_BODEGA', password='test')
        USERS_EMPRESA.objects.create(US_NID=impostor, EP_NID=self.empresa_1)
        self.assertFalse(views.usuario_es_encargado_bodega_servicio(impostor, 1))
        self.encargado_segundo.is_active = False
        self.encargado_segundo.save(update_fields=['is_active'])
        detalle = self.crear_detalle_1('ROLRS7')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        avisos = NOTIFICACION.objects.filter(
            EP_NID_id=1, NOT_CCONTENIDO__contains=f'#{detalle.CI_NID_id}',
        ).filter(NOT_CCONTENIDO__contains='Recepción Conforme')
        self.assertEqual(list(avisos.values_list('USER_RECEIVER_ID_id', flat=True)), [self.encargado.id])

    def test_aislamiento_y_regresion_codigos_existentes(self):
        uno = self.crear_detalle_1('ISO10')
        response = self.planificar(self.maesc, self.empresa_2, self.proveedor_2, patente='ISO20')
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.jnovoa)
        listado = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion', 'estado': 'TODOS',
        })
        self.assertContains(listado, 'ISO10')
        self.assertNotContains(listado, 'ISO20')
        for codigo in (
            views.SECUENCIA_RECEPCION_PROSESA_PISO_1,
            views.SECUENCIA_RECEPCION_NEW_JERSEY_P3,
        ):
            secuencia = SECUENCIA.objects.create(
                US_NID=self.admin, EP_NID=self.empresa_2, SE_CTIPO='RECEPCION',
                SE_CCODIGO=codigo, SE_CNOMBRE=codigo, SE_BHABILITADO=True,
            )
            citacion = CITACION(EP_NID=self.empresa_2, SC_NID=secuencia, CI_CTIPO='RECEPCION')
            self.assertFalse(rs.es_recepcion_servicio(citacion))
        self.assertEqual(uno.EP_NID_id, 1)

    def test_sidelifter_catalogo_planificacion_y_aislamiento_empresa(self):
        self.client.force_login(self.maesc)
        catalogo_sbh = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        })
        self.assertContains(catalogo_sbh, '<option value="SIDELIFTER"')
        self.client.force_login(self.jnovoa)
        catalogo_terramar = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion',
        })
        self.assertNotContains(catalogo_terramar, '<option value="SIDELIFTER"')
        rechazado = self.planificar(
            self.jnovoa, self.empresa_1, self.proveedor_1,
            patente='SIDE01', tipo='SIDELIFTER',
        )
        self.assertFalse(RECEPCION_SERVICIO_DETALLE.objects.filter(RSD_CPATENTE='SIDE01').exists())
        self.assertNotEqual(rechazado.status_code, 500)

        proveedor_sap = rs.consultar_proveedores_maestro_sap
        proveedor_sap.reset_mock()
        creado = self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='SIDE02', tipo='SIDELIFTER',
        )
        proveedor_sap.assert_called_once_with(2, cardcode=self.proveedor_2.SN_CCODIGO_SAP)
        self.client.force_login(self.maesc)
        busqueda = self.client.get(reverse('api_sap_recepcion_servicio_proveedores'), {
            '_empresa_id': 2, 'q': 'Proveedor Servicio SBH',
        })
        self.assertEqual(busqueda.status_code, 200, busqueda.content)
        self.assertEqual(busqueda.json()['results'][0]['id'], self.proveedor_2.SN_CCODIGO_SAP)
        proveedor_sap.assert_any_call(2, q='Proveedor Servicio SBH')
        self.assertEqual(creado.status_code, 302, creado.content)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='SIDE02')
        self.assertEqual(detalle.RSD_CTIPO_SERVICIO, 'SIDELIFTER')
        self.assertEqual(
            views.obtener_pasos_operacion_citacion(detalle.CI_NID)[1],
            rs.pasos_operacion(2, 'SIDELIFTER'),
        )
        self.assertEqual(len(views.obtener_pasos_operacion_citacion(detalle.CI_NID)[1]), 2)
        self.assertEqual(rs.pasos_operacion(2, 'SIDELIFTER')[0][1], [rs.PERFIL_MANTENCION_SERVICIO_SBH])
        self.assertEqual(rs.pasos_operacion(2, 'SIDELIFTER')[1][1], ['GUARDIA PORTERIA'])
        self.assertEqual(rs.pasos_operacion(2, 'GAS'), rs.PASOS_OPERACION)

    def test_sidelifter_guardia_movimiento_cierre_y_patente_libre(self):
        creado = self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='SIDE03', tipo='SIDELIFTER',
        )
        self.assertEqual(creado.status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='SIDE03')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        citacion = CITACION.objects.get(pk=detalle.CI_NID_id)
        camion = CAMION_PATIO.objects.get(CI_NID=citacion)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.guardia,
            NOT_CCONTENIDO__contains=f'#{citacion.id}', NOT_BREAD=False,
        ).exists())
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.asistente_recepcion,
            NOT_CCONTENIDO__contains='Movimiento de contenedor',
        ).exists())
        self.assertTrue(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.mantencion,
            NOT_CCONTENIDO__contains='Movimiento de contenedor',
        ).exists())
        self.client.force_login(self.mantencion)
        url = reverse('operacion_planta_guardar_paso', args=[citacion.id])
        pagina = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
        self.assertContains(pagina, 'Movimiento de contenedor')
        self.assertContains(pagina, 'Iniciar movimiento')
        self.assertContains(pagina, 'Responsable: Mantención Servicio')
        self.assertContains(pagina, 'Responsable</strong><br>')
        self.assertContains(pagina, 'GUARDIA PORTERIA')
        self.assertNotContains(pagina, 'Recepción Conforme')
        self.assertNotContains(pagina, 'Ticket de pesaje de entrada')
        self.assertTrue(views.requiere_accion_operacion_planta(citacion, self.mantencion, 2))
        self.assertFalse(views.requiere_accion_operacion_planta(citacion, self.asistente_recepcion, 2))
        self.assertFalse(views.requiere_accion_operacion_planta(citacion, self.guardia, 2))
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.mantencion, 2))
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.guardia, 2))
        bandeja_cd = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 2, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        fila_cd = next(item for item in bandeja_cd.context['object_list'] if item.id == citacion.id)
        self.assertTrue(fila_cd.requiere_accion_usuario)
        self.assertTrue(bandeja_cd.context['operacion_planta_tiene_pendiente'])
        self.assertContains(bandeja_cd, 'operacion-planta-global is-pending')
        self.assertContains(bandeja_cd, 'btn-operacion-alerta')
        self.assertContains(pagina, 'Guardar comentario')
        comentario = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR,
            'accion': 'guardar_comentario', 'observacion': 'Contenedor listo para traslado.',
        })
        self.assertEqual(comentario.status_code, 200, comentario.content)
        movimiento = views._payload_movimiento_sidelifter(citacion)
        self.assertEqual(movimiento['estado'], 'PENDIENTE')
        self.assertEqual(movimiento['observacion'], 'Contenedor listo para traslado.')
        self.assertEqual(movimiento['historial_observaciones'][0]['usuario'], self.mantencion.username)
        self.assertEqual(movimiento['historial_observaciones'][0]['paso'], rs.PASO_MOVIMIENTO_CONTENEDOR)
        self.assertTrue(movimiento['historial_observaciones'][0]['fecha_iso'])
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=rs.PASO_MOVIMIENTO_CONTENEDOR,
        ).exists())
        pagina_comentada = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
        self.assertContains(pagina_comentada, 'Contenedor listo para traslado.')
        self.assertContains(pagina_comentada, 'Historial de comentarios')
        self.client.force_login(self.asistente_recepcion)
        pagina_lectura = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
        self.assertNotContains(pagina_lectura, 'class="form-movimiento-sidelifter"')
        self.assertContains(pagina_lectura, 'Contenedor listo para traslado.')
        bandeja_recepcion = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 2, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        fila_recepcion = next(item for item in bandeja_recepcion.context['object_list'] if item.id == citacion.id)
        self.assertFalse(fila_recepcion.requiere_accion_usuario)
        self.assertFalse(bandeja_recepcion.context['operacion_planta_tiene_pendiente'])
        self.client.force_login(self.mantencion)
        with patch.object(rs, 'consultar_proveedores_maestro_sap', side_effect=AssertionError('SAP no debe llamarse')):
            inicio = self.client.post(url, {
                '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR,
                'accion': 'iniciar', 'observacion': 'Contenedor trasladado.',
            })
            self.assertEqual(inicio.status_code, 200, inicio.content)
            movimiento = views._payload_movimiento_sidelifter(citacion)
            self.assertEqual(movimiento['estado'], 'EN_PROCESO')
            self.assertEqual(len(movimiento['historial_observaciones']), 2)
            self.assertEqual(movimiento['observacion'], 'Contenedor trasladado.')
            comentario_en_proceso = self.client.post(url, {
                '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR,
                'accion': 'guardar_comentario', 'observacion': 'Contenedor en plataforma.',
            })
            self.assertEqual(comentario_en_proceso.status_code, 200, comentario_en_proceso.content)
            movimiento = views._payload_movimiento_sidelifter(citacion)
            self.assertEqual(movimiento['estado'], 'EN_PROCESO')
            self.assertEqual(len(movimiento['historial_observaciones']), 3)
            self.assertEqual(movimiento['observacion'], 'Contenedor en plataforma.')
            self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=citacion, OPL_CPASO=rs.PASO_MOVIMIENTO_CONTENEDOR,
            ).exists())
            pagina_iniciada = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
            self.assertContains(pagina_iniciada, 'Finalizar movimiento')
            fin = self.client.post(url, {
                '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR,
                'accion': 'finalizar',
            })
            self.assertEqual(fin.status_code, 200, fin.content)
            movimiento = views._payload_movimiento_sidelifter(citacion)
            self.assertEqual(movimiento['estado'], 'COMPLETADO')
            self.assertEqual(movimiento['observacion'], 'Contenedor en plataforma.')
            self.assertGreaterEqual(movimiento['duracion_segundos'], 0)
            log_movimiento = OPERACION_PLANTA_LOG.objects.get(
                CI_NID=citacion, OPL_CPASO=rs.PASO_MOVIMIENTO_CONTENEDOR,
            )
            self.assertEqual(log_movimiento.OPL_CPERFIL_RESPONSABLE, rs.PERFIL_MANTENCION_SERVICIO_SBH)
            paso_activo, responsables, _ = views.obtener_paso_activo_operacion(citacion)
            self.assertEqual(paso_activo, rs.PASO_CONFIRMAR_SALIDA)
            self.assertEqual(responsables, ['GUARDIA PORTERIA'])
            self.assertTrue(NOTIFICACION.objects.filter(
                EP_NID_id=2, USER_RECEIVER_ID=self.guardia,
                NOT_CCONTENIDO__contains=f'Sidelifter #{citacion.id}: Movimiento de contenedor finalizado',
                NOT_BREAD=False,
            ).exists())
            self.assertFalse(views.requiere_accion_operacion_planta(citacion, self.mantencion, 2))
            self.assertTrue(views.requiere_accion_operacion_planta(citacion, self.guardia, 2))
            self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.mantencion, 2))
            self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.guardia, 2))
            pagina_asistente = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
            self.assertNotContains(pagina_asistente, 'class="op-confirmar-salida-form"')
            self.assertContains(pagina_asistente, 'GUARDIA PORTERIA')
            bandeja_asistente = self.client.get(reverse('cit_listall_recepciones'), {
                '_empresa_id': 2, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
            })
            self.assertEqual(bandeja_asistente.status_code, 200, bandeja_asistente.content)
            fila_asistente = next(item for item in bandeja_asistente.context['object_list'] if item.id == citacion.id)
            self.assertFalse(fila_asistente.requiere_accion_usuario)
            self.assertFalse(bandeja_asistente.context['operacion_planta_tiene_pendiente'])
            salida_indebida = self.client.post(url, {
                '_empresa_id': 2, 'paso': rs.PASO_CONFIRMAR_SALIDA,
            })
            self.assertEqual(salida_indebida.status_code, 403, salida_indebida.content)
            self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=citacion, OPL_CPASO=rs.PASO_CONFIRMAR_SALIDA,
            ).exists())
            self.client.force_login(self.guardia)
            bandeja = self.client.get(reverse('cit_listall_recepciones'), {
                '_empresa_id': 2, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
            })
            self.assertEqual(bandeja.status_code, 200, bandeja.content)
            fila = next(item for item in bandeja.context['object_list'] if item.id == citacion.id)
            self.assertTrue(fila.requiere_accion_usuario)
            self.assertEqual(fila.nombre_paso_activo, rs.PASO_CONFIRMAR_SALIDA)
            self.assertTrue(bandeja.context['operacion_planta_tiene_pendiente'])
            pagina_guardia = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 2})
            self.assertContains(pagina_guardia, 'class="op-confirmar-salida-form"')
            salida = self.client.post(url, {'_empresa_id': 2, 'paso': rs.PASO_CONFIRMAR_SALIDA})
            self.assertEqual(salida.status_code, 200, salida.content)
        citacion.refresh_from_db()
        camion.refresh_from_db()
        self.assertEqual(citacion.CI_CESTADO, views.CIT_TERMINADO)
        self.assertIsNotNone(citacion.CI_FFECHATERMINO)
        self.assertTrue(views.operacion_planta_esta_terminada(citacion))
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
        self.assertIsNone(views._camion_patio_activo_por_patente('SIDE03', 2))
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=rs.PASO_CONFIRMAR_SALIDA,
        ).count(), 1)
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.mantencion,
            NOT_CCONTENIDO__contains='Movimiento de contenedor', NOT_BREAD=False,
        ).exists())
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=2, USER_RECEIVER_ID=self.guardia,
            NOT_CCONTENIDO__contains=f'Sidelifter #{citacion.id}: Movimiento de contenedor finalizado',
            NOT_BREAD=False,
        ).exists())
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.guardia, 2))

    def test_sidelifter_bloquea_orden_repeticiones_y_otro_perfil(self):
        self.assertEqual(self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='SIDE04', tipo='SIDELIFTER',
        ).status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='SIDE04')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        url = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
        USERS_EMPRESA.objects.create(US_NID=self.asistente_cd, EP_NID=self.empresa_2)
        self.client.force_login(self.asistente_cd)
        conforme_indebido = self.client.post(
            reverse('operacion_planta_recepcion_servicio_conforme', args=[detalle.CI_NID_id]),
            {'_empresa_id': 2, 'recepcion_conforme': 'SI'},
        )
        self.assertEqual(conforme_indebido.status_code, 403)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID_id=detalle.CI_NID_id, OPL_CPASO=rs.PASO_RECEPCION_CONFORME,
        ).exists())
        self.client.force_login(self.asistente_recepcion)
        denegado = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar',
        })
        self.assertEqual(denegado.status_code, 403, denegado.content)
        comentario_denegado = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR,
            'accion': 'guardar_comentario', 'observacion': 'No permitido',
        })
        self.assertEqual(comentario_denegado.status_code, 403, comentario_denegado.content)
        self.client.force_login(self.asistente_cd)
        antiguo_responsable = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar',
        })
        self.assertEqual(antiguo_responsable.status_code, 403, antiguo_responsable.content)
        self.client.force_login(self.mantencion)
        antes = self.client.post(url, {'_empresa_id': 2, 'paso': rs.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(antes.status_code, 409)
        sin_inicio = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'finalizar',
        })
        self.assertEqual(sin_inicio.status_code, 409)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID_id=detalle.CI_NID_id).exists())
        self.assertEqual(self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar',
        }).status_code, 200)
        self.assertEqual(self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar',
        }).status_code, 409)
        self.assertEqual(self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'finalizar',
        }).status_code, 200)
        self.assertEqual(self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'finalizar',
        }).status_code, 409)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID_id=detalle.CI_NID_id, OPL_CPASO=rs.PASO_MOVIMIENTO_CONTENEDOR,
        ).count(), 1)
        self.client.force_login(self.guardia)
        salida_guardia = self.client.post(url, {
            '_empresa_id': 2, 'paso': rs.PASO_CONFIRMAR_SALIDA,
        })
        self.assertEqual(salida_guardia.status_code, 200, salida_guardia.content)

    def test_maesc_ve_operacion_planta_sin_poder_operar_ni_enviar_sap(self):
        self.assertEqual(self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='MAESC1', tipo='SIDELIFTER',
        ).status_code, 302)
        detalle = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='MAESC1')
        self.assertEqual(self.confirmar_ingreso(detalle).status_code, 200)
        citacion = detalle.CI_NID
        documento = CITACION_DOCUMENTO.objects.create(
            CI_NID=citacion, EP_NID=self.empresa_2,
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_RECEPCION_SERVICIO,
            CD_CRUTA_ARCHIVO='expediente/maesc-consulta.pdf',
            CD_CNOMBRE_ARCHIVO='maesc-consulta.pdf', US_SUBE_NID=self.guardia,
        )
        self.assertTrue(views.usuario_puede_ver_operacion_planta(self.maesc, 2))
        self.assertFalse(views.usuario_puede_operar_operacion_planta(self.maesc, 2))
        self.assertFalse(views.usuario_puede_acceder_operacion_planta_empresa(self.maesc, 2))
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.maesc, 2))

        self.client.force_login(self.maesc)
        listado = self.client.get(reverse('cit_listall_recepciones'), {
            '_empresa_id': 2, 'contexto': 'operacion_planta', 'tipo': 'SERVICIO',
        })
        self.assertEqual(listado.status_code, 200, listado.content)
        fila = next(item for item in listado.context['object_list'] if item.id == citacion.id)
        self.assertFalse(fila.requiere_accion_usuario)
        self.assertTrue(listado.context['operacion_planta_indicador_visible'])
        self.assertFalse(listado.context['operacion_planta_tiene_pendiente'])
        self.assertContains(listado, 'operacion-planta-global')
        self.assertNotContains(listado, 'operacion-planta-global is-pending')
        self.assertContains(listado, '<span class="pcoded-mtext">Operaci&oacute;n Planta</span>')
        self.assertContains(
            listado,
            f'{reverse("cit_listall_recepciones")}?contexto=operacion_planta&tipo=RECEPCION&empresa_id=2&_empresa_id=2',
        )

        detalle_url = reverse('operacion_planta_citacion', args=[citacion.id])
        pagina = self.client.get(detalle_url, {'_empresa_id': 2})
        self.assertEqual(pagina.status_code, 200, pagina.content)
        self.assertTrue(pagina.context['modo_consulta_operacion'])
        self.assertContains(pagina, 'Solo lectura.')
        self.assertContains(pagina, 'Movimiento de contenedor')
        self.assertContains(pagina, 'GUARDIA PORTERIA')
        self.assertContains(pagina, 'maesc-consulta.pdf')
        self.assertContains(pagina, reverse('expediente_citacion_documento_descargar', args=[documento.id]))
        self.assertNotContains(pagina, 'class="form-movimiento-sidelifter"')
        self.assertNotContains(pagina, 'class="op-confirmar-salida-form"')
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=rs.PASO_MOVIMIENTO_CONTENEDOR,
        ).exists())
        denegado = self.client.post(reverse('operacion_planta_guardar_paso', args=[citacion.id]), {
            '_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar',
        })
        self.assertEqual(denegado.status_code, 403, denegado.content)
        sap = self.client.post(reverse('ajax_operacion_planta_borrador_sap_enviar', args=[citacion.id]), {
            '_empresa_id': 2,
        })
        self.assertEqual(sap.status_code, 403, sap.content)

    def test_menu_operacion_planta_respeta_consulta_y_empresa_activa(self):
        def render_menu(usuario, empresa_id):
            request = RequestFactory().get('/', {'_empresa_id': empresa_id})
            request.user = usuario
            request.session = {'empresa_id': empresa_id}
            request.resolver_match = SimpleNamespace(url_name='home')
            contexto = empresa_context(request)
            return contexto, render_to_string(
                'includes/component-navbar-inner.html', contexto, request=request,
            )

        contexto_maesc, menu_maesc = render_menu(self.maesc, 2)
        self.assertTrue(contexto_maesc['operacion_planta_indicador_visible'])
        self.assertEqual(menu_maesc.count('<span class="pcoded-mtext">Operaci&oacute;n Planta</span>'), 1)
        self.assertIn('empresa_id=2&_empresa_id=2', menu_maesc)

        contexto_sin_permiso, menu_sin_permiso = render_menu(self.jnovoa, 1)
        self.assertFalse(contexto_sin_permiso['operacion_planta_indicador_visible'])
        self.assertTrue(contexto_sin_permiso['operaciones_terminadas_visible'])
        self.assertEqual(menu_sin_permiso.count('<span class="pcoded-mtext">Operaci&oacute;n Planta</span>'), 1)
        self.assertIn('contexto=operacion_planta_terminadas', menu_sin_permiso)
        self.assertNotIn('contexto=operacion_planta&amp;tipo=RECEPCION', menu_sin_permiso)

        contexto_no_autorizado, menu_no_autorizado = render_menu(self.maesc, 1)
        self.assertEqual(contexto_no_autorizado['empresa_activa'].id, 2)
        self.assertNotIn('empresa_id=1&_empresa_id=1', menu_no_autorizado)

    def test_maesc_respeta_empresa_y_otro_perfil_operativo(self):
        detalle_1 = self.crear_detalle_1('MAESC2')
        self.assertEqual(self.confirmar_ingreso(detalle_1).status_code, 200)
        self.assertFalse(views.usuario_puede_ver_operacion_planta(self.maesc, 1))
        self.client.force_login(self.maesc)
        sin_empresa = self.client.get(
            reverse('operacion_planta_citacion', args=[detalle_1.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertNotEqual(sin_empresa.status_code, 200)
        USERS_EMPRESA.objects.create(US_NID=self.maesc, EP_NID=self.empresa_1)
        self.assertTrue(views.usuario_puede_ver_operacion_planta(self.maesc, 1))
        self.assertFalse(views.usuario_puede_operar_operacion_planta(self.maesc, 1))
        pagina = self.client.get(
            reverse('operacion_planta_citacion', args=[detalle_1.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(pagina.status_code, 200, pagina.content)
        self.assertTrue(pagina.context['modo_consulta_operacion'])

        perfil_operativo = PERFIL.objects.get(PR_CCODIGO='ASISTENTE_CD')
        PERFIL_USUARIO.objects.create(
            US_NID=self.maesc, PR_NID=perfil_operativo, PE_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=self.maesc,
            PR_NID=PERFIL.objects.get(PR_CCODIGO=rs.PERFIL_MANTENCION_SERVICIO_SBH),
            PE_BHABILITADO=True,
        )
        self.assertTrue(views.usuario_puede_operar_operacion_planta(self.maesc, 2))
        self.assertTrue(views.usuario_puede_paso_operacion(self.maesc, ['ASISTENTE CD']))
        self.assertFalse(views.usuario_puede_paso_operacion(self.maesc, ['GUARDIA PORTERIA']))
        self.assertEqual(self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='MAESC3', tipo='SIDELIFTER',
        ).status_code, 302)
        detalle_2 = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='MAESC3')
        self.assertEqual(self.confirmar_ingreso(detalle_2).status_code, 200)
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.maesc, 2))
        self.client.force_login(self.maesc)
        pagina_operativa = self.client.get(
            reverse('operacion_planta_citacion', args=[detalle_2.CI_NID_id]),
            {'_empresa_id': 2},
        )
        self.assertEqual(pagina_operativa.status_code, 200, pagina_operativa.content)
        self.assertFalse(pagina_operativa.context['modo_consulta_operacion'])
        self.assertContains(pagina_operativa, 'class="form-movimiento-sidelifter"')
        self.assertContains(pagina_operativa, '<span class="pcoded-mtext">Operaci&oacute;n Planta</span>')
        self.assertTrue(pagina_operativa.context['operacion_planta_tiene_pendiente'])
        inicio = self.client.post(
            reverse('operacion_planta_guardar_paso', args=[detalle_2.CI_NID_id]),
            {'_empresa_id': 2, 'paso': rs.PASO_MOVIMIENTO_CONTENEDOR, 'accion': 'iniciar'},
        )
        self.assertEqual(inicio.status_code, 200, inicio.content)

        perfil_maesc = PERFIL.objects.create(
            US_NID=self.admin, PR_CCODIGO='MAESC', PR_CNOMBRE='MAESC', PR_BHABILITADO=True,
        )
        supervisor = get_user_model().objects.create_user('supervisor_maesc', password='test')
        PERFIL_USUARIO.objects.create(
            US_NID=supervisor, PR_NID=perfil_maesc, PE_BHABILITADO=True,
        )
        USERS_EMPRESA.objects.create(US_NID=supervisor, EP_NID=self.empresa_1)
        self.assertTrue(views.usuario_puede_ver_operacion_planta(supervisor, 1))
        self.assertFalse(views.usuario_puede_ver_operacion_planta(supervisor, 2))
        self.assertFalse(views.usuario_puede_operar_operacion_planta(supervisor, 1))

    def test_maesc_listado_incluye_flujos_de_otros_responsables(self):
        servicio_1 = self.crear_detalle_1('MAESC4')
        self.assertEqual(self.confirmar_ingreso(servicio_1).status_code, 200)
        self.assertEqual(self.planificar(
            self.maesc, self.empresa_2, self.proveedor_2,
            patente='MAESC5', tipo='GAS',
        ).status_code, 302)
        servicio_2 = RECEPCION_SERVICIO_DETALLE.objects.get(RSD_CPATENTE='MAESC5')
        self.assertEqual(self.confirmar_ingreso(servicio_2).status_code, 200)
        plan_1 = servicio_1.CI_NID.PL_NID
        plan_2 = servicio_2.CI_NID.PL_NID
        terramar = [
            self.crear_citacion_operacional_normal(
                tipo='RECEPCION', codigo=codigo, planificacion=plan_1,
            ) for codigo in ('RECEPCION_TERRAMAR', 'RECEPCION_TERRAMAR_BODEGA_EXTERNA')
        ]
        despacho = self.crear_citacion_operacional_normal(
            tipo='DESPACHO', codigo='DESPACHO_TERRAMAR', planificacion=plan_1,
        )
        sbh = [
            self.crear_citacion_operacional_normal(
                tipo='RECEPCION', codigo=codigo, planificacion=plan_2, empresa=self.empresa_2,
            ) for codigo in (
                views.SECUENCIA_RECEPCION_ESTANQUE_SBH,
                views.SECUENCIA_RECEPCION_PROSESA_PISO_1,
                views.SECUENCIA_RECEPCION_NEW_JERSEY_P1_CON_CALIDAD,
            )
        ]
        cliente_2 = SOCIONEGOCIO.objects.create(
            EP_NID=self.empresa_2, SN_CCODIGO_SAP='CLI-MAESC',
            SN_CRAZONSOCIAL='Cliente Servicio MAESC', SN_CRUT='44444444-4',
            SN_CTIPO='C', SN_BHABILITADO=True,
        )
        secuencia_despacho_servicio = ds.asegurar_configuracion(self.empresa_2, self.admin)
        despacho_servicio = CITACION.objects.create(
            US_NID=self.admin, EP_NID=self.empresa_2, PL_NID=plan_2,
            SC_NID=secuencia_despacho_servicio, SN_NID=cliente_2,
            CI_FFECHACITACION=timezone.now(), CI_FFECHAINICIO=timezone.now(),
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO='EN PROCESO',
        )
        DESPACHO_SERVICIO_DETALLE.objects.create(
            EP_NID=self.empresa_2, CI_NID=despacho_servicio, CLI_NID=cliente_2,
            DSD_CTIPO_SERVICIO='DESPUNTE', DSD_CPATENTE='MAESC6',
            DSD_CNOMBRE_CHOFER='Chofer Servicio', US_NID=self.admin,
        )
        SYSLOGGER.objects.create(
            US_NID=self.guardia, EP_NID=self.empresa_2,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(despacho_servicio.id),
        )
        USERS_EMPRESA.objects.create(US_NID=self.maesc, EP_NID=self.empresa_1)
        self.client.force_login(self.maesc)
        for empresa_id, tipo, esperados, ausentes in (
            (1, 'RECEPCION', terramar, sbh),
            (1, 'DESPACHO', [despacho], sbh),
            (2, 'RECEPCION', sbh, terramar),
            (2, 'SERVICIO', [servicio_2.CI_NID, despacho_servicio], terramar),
        ):
            with self.subTest(empresa=empresa_id, tipo=tipo):
                listado = self.client.get(reverse('cit_listall_recepciones'), {
                    '_empresa_id': empresa_id, 'contexto': 'operacion_planta', 'tipo': tipo,
                })
                self.assertEqual(listado.status_code, 200, listado.content)
                filas = {item.id: item for item in listado.context['object_list']}
                for citacion in esperados:
                    self.assertIn(citacion.id, filas)
                    self.assertFalse(filas[citacion.id].requiere_accion_usuario)
                for citacion in ausentes:
                    self.assertNotIn(citacion.id, filas)
        listado_despacho_legacy = self.client.get(reverse('cit_listall_despachos'), {
            '_empresa_id': 1, 'contexto': 'operacion_planta',
        })
        self.assertEqual(listado_despacho_legacy.status_code, 200, listado_despacho_legacy.content)
        self.assertIn(despacho.id, {item.id for item in listado_despacho_legacy.context['object_list']})
        pagina_terramar = self.client.get(
            reverse('operacion_planta_citacion', args=[terramar[0].id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(pagina_terramar.status_code, 200, pagina_terramar.content)
        self.assertTrue(pagina_terramar.context['modo_consulta_operacion'])
        pagina_despacho_servicio = self.client.get(
            reverse('operacion_planta_citacion', args=[despacho_servicio.id]),
            {'_empresa_id': 2},
        )
        self.assertEqual(pagina_despacho_servicio.status_code, 200, pagina_despacho_servicio.content)
        self.assertTrue(pagina_despacho_servicio.context['modo_consulta_operacion'])


class ProveedoresMaestroSapQueryTests(SimpleTestCase):
    def test_busqueda_por_empresa_y_filtros_activos(self):
        for empresa_id, esquema in ((1, 'TESTTERRACHILE'), (2, 'SBO_TST_SBH_USD')):
            with self.subTest(empresa=empresa_id), patch.object(
                sap_di_api, 'get_sap_company_db', return_value=esquema,
            ) as config_mock, patch.object(sap_di_api, '_rows', return_value=[]) as rows_mock:
                sap_di_api.consultar_proveedores_maestro_sap(empresa_id, q='gasco')
                config_mock.assert_called_once_with(empresa_id)
                sql, parametros = rows_mock.call_args.args
                self.assertIn(f'FROM "{esquema}"."OCRD"', sql)
                self.assertIn('"CardType" = \'S\'', sql)
                self.assertIn('"validFor" = \'Y\'', sql)
                self.assertIn('"frozenFor" = \'N\'', sql)
                self.assertNotIn('U_Transporte', sql)
                self.assertEqual(parametros, ['%GASCO%'] * 3)

    def test_validacion_exacta_restringe_cardcode_y_empresa(self):
        with patch.object(sap_di_api, 'get_sap_company_db', return_value='TESTTERRACHILE'), patch.object(
            sap_di_api, '_rows', return_value=[],
        ) as rows_mock:
            sap_di_api.consultar_proveedores_maestro_sap(1, cardcode='P96568740')
            sql, parametros = rows_mock.call_args.args
            self.assertIn('"CardCode" = ?', sql)
            self.assertEqual(parametros, ['P96568740'])
