import html
import re
from datetime import datetime
from datetime import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import get_template
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMPO, CITACION, CITACION_DETALLE_OPERACIONAL, CITACION_ITEM, DATO_OPERACION,
    DETALLE_SECUENCIA, EMPRESA, ETAPA, ETAPA_LOG, ITEM, NOTIFICACION,
    PERFIL, PERFIL_USUARIO, PLANIFICACION, SECUENCIA, SOCIONEGOCIO, SYSLOGGER,
    USERS_EMPRESA,
)


class LayoutResumenAsistenteCdSbhTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(id=10, username='NLOUZAS')
        self.planificacion_recepcion = SimpleNamespace(PL_CTIPOCUPO='RECEPCION')

    def activo(
        self,
        *,
        empresa=2,
        tipo='RECEPCION',
        flujo='INGRESO_MERCADERIA',
        evento='',
        formulario='recepcion_sbh',
        es_asistente_cd=True,
    ):
        parametros = {}
        if tipo:
            parametros['tipo'] = tipo
        if flujo:
            parametros['flujo'] = flujo
        if evento:
            parametros['evento'] = evento
        request = self.factory.get('/pla_listone/1326', parametros)
        request.user = self.usuario
        with patch.object(
            views,
            'usuario_es_asistente_cd',
            return_value=es_asistente_cd,
        ), patch.object(
            views,
            'resolver_formulario_etapa0',
            return_value=formulario,
        ):
            return views.es_layout_resumen_asistente_cd_sbh(
                request,
                empresa,
                self.planificacion_recepcion,
            )

    def test_layout_solo_activa_con_empresa_flujo_real_y_perfil_requeridos(self):
        self.assertTrue(self.activo())
        self.assertFalse(self.activo(empresa=1))
        self.assertFalse(self.activo(flujo='TRANSFERENCIA'))
        self.assertFalse(self.activo(tipo='DESPACHO'))
        self.assertFalse(self.activo(formulario='transferencia_sbh'))
        self.assertFalse(self.activo(es_asistente_cd=False))

        request = self.factory.get('/pla_listone/1326', {'evento': 'asistente_cd'})
        request.user = self.usuario
        with patch.object(views, 'usuario_es_asistente_cd', return_value=True), patch.object(
            views, 'resolver_formulario_etapa0', return_value='recepcion_sbh'
        ):
            self.assertFalse(views.es_layout_resumen_asistente_cd_sbh(
                request,
                2,
                SimpleNamespace(PL_CTIPOCUPO='DESPACHO'),
            ))

    def test_evento_no_es_requisito_para_el_layout(self):
        self.assertTrue(self.activo(evento=''))
        self.assertTrue(self.activo(evento='asistente_cd'))

    def test_navegacion_directa_usa_flujo_autoritativo_de_la_planificacion(self):
        self.assertTrue(self.activo(tipo='', flujo=''))

    def test_fila_usa_cliente_planificacion_proveedor_sap_y_estanque_operacional(self):
        fecha = datetime(2026, 10, 22, 8, 30)
        citacion = SimpleNamespace(
            pk=38832,
            EP_NID_id=2, CI_CTIPO='RECEPCION',
            CI_FFECHACITACION=fecha,
            SC_NID=SimpleNamespace(SE_CNOMBRE='Recepción Estanque SBH'),
            PRO_NID=SimpleNamespace(SN_CRAZONSOCIAL='PROVEEDOR FALLBACK'),
        )
        with patch.object(
            views,
            'obtener_cliente_planificacion_citacion',
            return_value={'codigo': 'C01', 'nombre': 'ACEITES SBH SPA.'},
        ):
            fila = views._fila_resumen_asistente_cd_sbh(
                citacion,
                {'producto': 'ACIDOS GRASOS MARINOS EWOS'},
                {'proveedor_sap': 'EWOS CHILE ALIMENTOS LTDA'},
                'TK03',
                aprobado_asistente=True,
                aprobado_usuario='SCHAMBLAS',
                aprobado_fecha=datetime(2026, 10, 22, 10, 57),
            )

        self.assertEqual(fila, {
            'citacion_id': 38832,
            'estado_recepcion_aprobado': True,
            'estado_recepcion_usuario': 'SCHAMBLAS',
            'estado_recepcion_fecha': datetime(2026, 10, 22, 10, 57),
            'secuencia': 'Recepción Estanque SBH',
            'apertura_lote': '—',
            'producto': 'ACIDOS GRASOS MARINOS EWOS',
            'cliente': 'ACEITES SBH SPA.',
            'estanque_destino': 'TK03',
            'estanque_destino_confirmado': True,
            'proveedor': 'EWOS CHILE ALIMENTOS LTDA',
            'fecha_citacion': fecha,
        })

    def test_estanque_no_confirmado_muestra_pendiente_y_proveedor_tiene_fallback(self):
        citacion = SimpleNamespace(
            pk=38832,
            EP_NID_id=2, CI_CTIPO='RECEPCION', SC_NID=None,
            CI_FFECHACITACION=datetime(2026, 10, 22),
            PRO_NID=SimpleNamespace(SN_CRAZONSOCIAL='EWOS CHILE ALIMENTOS LTDA'),
        )
        with patch.object(
            views,
            'obtener_cliente_planificacion_citacion',
            return_value={'nombre': 'ACEITES SBH SPA.'},
        ):
            fila = views._fila_resumen_asistente_cd_sbh(
                citacion,
                {'producto': 'ACIDOS GRASOS MARINOS EWOS'},
                {},
                '',
                aprobado_asistente=True,
                aprobado_usuario='SCHAMBLAS',
                aprobado_fecha=datetime(2026, 10, 22, 10, 57),
            )
        self.assertEqual(fila['estanque_destino'], 'Pendiente')
        self.assertFalse(fila['estanque_destino_confirmado'])
        self.assertEqual(fila['proveedor'], 'EWOS CHILE ALIMENTOS LTDA')
        self.assertEqual(fila['secuencia'], 'Sin información')

    def test_citacion_38864_usa_nombre_legible_de_su_secuencia(self):
        citacion = SimpleNamespace(
            pk=38864,
            EP_NID_id=2, CI_CTIPO='RECEPCION',
            CI_FFECHACITACION=datetime(2026, 10, 27),
            SC_NID=SimpleNamespace(
                SE_CCODIGO='RECEPCION_PROSESA_PISO_1',
                SE_CNOMBRE='Prosesa - Contenedor a Piso 1',
            ),
            PRO_NID=None,
        )
        with patch.object(views, 'obtener_cliente_planificacion_citacion', return_value={'nombre': 'Cliente'}):
            fila = views._fila_resumen_asistente_cd_sbh(
                citacion, {'producto': 'Producto'}, {}, '',
                aprobado_asistente=False, aprobado_usuario='', aprobado_fecha=None,
            )
        self.assertEqual(fila['secuencia'], 'Prosesa - Contenedor a Piso 1')
        self.assertEqual(fila['apertura_lote'], '—')


class PresentacionResumenAsistenteCdSbhTests(SimpleTestCase):
    def setUp(self):
        self.template = get_template(
            'home/PLANIFICACION/_pla_listone_asistente_cd_resumen.html'
        )
        self.fila = {
            'citacion_id': 38832,
            'estado_recepcion_aprobado': True,
            'estado_recepcion_usuario': 'SCHAMBLAS',
            'estado_recepcion_fecha': datetime(2026, 10, 22, 10, 57),
            'secuencia': 'Recepción Estanque SBH',
            'apertura_lote': 'Sí',
            'producto': 'ACIDOS GRASOS MARINOS EWOS',
            'cliente': 'ACEITES SBH SPA.',
            'estanque_destino': 'TK03',
            'estanque_destino_confirmado': True,
            'proveedor': 'EWOS CHILE ALIMENTOS LTDA',
            'fecha_citacion': datetime(2026, 10, 22),
        }

    def test_columnas_y_orden_del_resumen(self):
        resultado = self.template.render({
            'recepciones_resumen_asistente_cd_sbh': [self.fila],
        })
        encabezados = [
            html.unescape(re.sub(r'<[^>]+>', '', encabezado)).strip()
            for encabezado in re.findall(r'<th[^>]*>(.*?)</th>', resultado, re.DOTALL)
        ]
        self.assertEqual(encabezados, [
            'VER', 'ESTADO RECEPCIÓN', 'SECUENCIA', 'PRODUCTO', 'CLIENTE', 'ESTANQUE DESTINO', 'PROVEEDOR',
            'FECHA CITACIÓN',
        ])
        celdas = re.findall(r'<td\b[^>]*>(.*?)</td>', resultado, re.DOTALL)
        self.assertEqual(len(celdas), len(encabezados))
        self.assertIn('Recepción Estanque SBH', celdas[2])
        self.assertIn('Apertura de lote: Sí', celdas[2])
        self.assertIn('onclick="openEstanqueCamionModal(38832)"', resultado)
        self.assertIn('class="fas fa-eye"', resultado)
        self.assertIn(
            'data-export="Aprobado por recepción | 22/10/2026 10:57 | '
            'SCHAMBLAS | Estanque: TK03"',
            resultado,
        )
        for valor in (
            'ACIDOS GRASOS MARINOS EWOS', 'ACEITES SBH SPA.', 'TK03',
            'EWOS CHILE ALIMENTOS LTDA', '22/10/2026', 'Aprobado por recepción',
            'Fecha: 22/10/2026 10:57', 'Usuario: SCHAMBLAS', 'Estanque: TK03',
        ):
            self.assertIn(valor, resultado)
        for texto_oculto in (
            'ACCIONES', 'NUMERO CITACIÓN', 'TIPO DOCUMENTO', 'NUMERO DOCUMENTO',
            'openCitationSummaryModal', 'openEditModal', 'delete_citacion',
        ):
            self.assertNotIn(texto_oculto, resultado)

    def test_tabla_principal_activa_partial_solo_con_flag(self):
        ruta = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/PLANIFICACION/pla_listone.html'
        )
        contenido = ruta.read_text(encoding='utf-8')
        self.assertIn('{% if layout_resumen_asistente_cd_sbh %}', contenido)
        self.assertIn("{% include 'home/PLANIFICACION/_pla_listone_asistente_cd_resumen.html' %}", contenido)
        self.assertIn('asistente-cd-sbh-summary', contenido)

    def test_datatable_exporta_exclusivamente_las_siete_columnas_de_datos(self):
        ruta = (
            Path(__file__).resolve().parents[3]
            / 'apps/static/assets/js/pages/data-export-custom.js'
        )
        contenido = ruta.read_text(encoding='utf-8')
        self.assertIn("hasClass('asistente-cd-sbh-summary')", contenido)
        self.assertIn('var columnasResumenAsistenteCd = [1, 2, 3, 4, 5, 6, 7];', contenido)
        for extension in ('copyHtml5', 'csvHtml5', 'excelHtml5', 'print'):
            self.assertIn("extend: '" + extension + "'", contenido)
        self.assertIn('format: formatoExportacionResumenAsistenteCd', contenido)
        self.assertIn("$(node).attr('data-export')", contenido)
        self.assertIn('orderable: true', contenido)
        self.assertIn('searchable: true', contenido)
        self.assertRegex(
            contenido,
            r'targets:\s*0,\s*orderable:\s*false,\s*searchable:\s*false',
        )

    def test_modal_recepcion_sbh_muestra_solo_documentos_ingresados(self):
        ruta = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/PLANIFICACION/pla_listone.html'
        )
        contenido = ruta.read_text(encoding='utf-8')
        formulario_recepcion = contenido.split(
            'function renderFormularioEstanqueRecepcion(response)', 1
        )[1].split('function actualizarEstadoGuardarRecepcion()', 1)[0]
        carga_modal = contenido.split(
            'function openEstanqueCamionModal(citacionId)', 1
        )[1].split('function mostrarAlertaBorradorSapGuia', 1)[0]

        self.assertEqual(formulario_recepcion.count('Ver documentos adjuntos'), 1)
        self.assertIn("${datos.es_recepcion_sbh ? '' : `<div class=\"form-group\">", formulario_recepcion)
        self.assertIn("id=\"btn_acd_ver_documentos\"", formulario_recepcion)
        self.assertIn('renderRevisionDocuments(response.documentos, !!response.es_recepcion_sbh)', carga_modal)

        render_documentos = contenido.split('function renderRevisionDocuments(documentos, mostrarVacio)', 1)[1].split(
            'function renderRevisionConfirmacionDatos()', 1,
        )[0]
        self.assertIn('Documentos ingresados', render_documentos)
        self.assertIn('doc.label || doc.tipo', render_documentos)
        self.assertIn('doc.nombre_archivo || doc.nombre', render_documentos)
        self.assertIn('doc.download_url || doc.url', render_documentos)
        self.assertIn('href="${escapeHtml(url)}"', render_documentos)
        self.assertIn('>Ver</a>', render_documentos)
        self.assertIn('No hay documentos ingresados para esta citaci', render_documentos)

    def test_boton_documentos_restante_conserva_apertura_y_otros_flujos(self):
        ruta = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/PLANIFICACION/pla_listone.html'
        )
        contenido = ruta.read_text(encoding='utf-8')

        self.assertRegex(
            contenido,
            r"on\('click\.acd-documentos', '#btn_acd_ver_documentos', function \(\) \{\s*"
            r"\$\('#acd_documentos_adjuntos'\)\.toggle\(\);",
        )
        self.assertIn('renderRevisionDocuments(response.documentos, !!response.es_recepcion_sbh)', contenido)
        formulario_despacho = contenido.split(
            'function renderFormularioAsistenteCdDespacho(response, puedeEditar)', 1
        )[1].split('function renderFormularioSolicitudIngresoDescarga', 1)[0]
        self.assertIn('Ver documentos adjuntos', formulario_despacho)


class PlaListoneResumenAsistenteCdRegresionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_superuser(
            'pla_resumen_regresion', 'test@example.invalid', 'test-pass'
        )
        cls.empresa_1, cls.plan_1, cls.citacion_1 = cls._crear_flujo(1, 'TERRAMAR')
        cls.empresa_2, cls.plan_2, cls.citacion_2 = cls._crear_flujo(2, 'ACEITES SBH')

    @classmethod
    def _crear_flujo(cls, empresa_id, nombre):
        empresa = EMPRESA.objects.create(
            pk=empresa_id,
            EP_CRAZONSOCIAL=nombre,
            EP_CRUT=f'{empresa_id}-9',
            EP_CBASEDATOS=f'test_{empresa_id}',
            EP_CUSUARIOSBD='test',
            EP_CPORT='0',
        )
        calendario = CALENDARIO.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            CA_CNOMBRE='Planificación',
            CA_FHORA_APERTURA=time(8),
            CA_FHORA_CIERRE=time(18),
            CA_NDIA=22,
            CA_NMES=10,
            CA_NANO=2026,
            CA_NCANTIDADCUPOS=10,
        )
        secuencia = SECUENCIA.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            SE_CTIPO='RECEPCION',
            SE_CCODIGO=f'RECEPCION_TEST_{empresa_id}',
            SE_CNOMBRE='Recepción prueba',
            SE_BHABILITADO=True,
        )
        etapa = ETAPA.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO=f'ASISTENTE_CD_TEST_{empresa_id}',
            ET_CNOMBRE='Asistente CD',
            ET_NCANTIDADMAXIMA=10,
            ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            SC_NID=secuencia,
            ET_NID=etapa,
            SE_NPASO=3,
            SE_BHABILITADO=True,
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            CAL_NID=calendario,
            PL_CTIPOCUPO='RECEPCION',
            PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=10,
        )
        cliente = SOCIONEGOCIO.objects.create(
            EP_NID=empresa,
            SN_CCODIGO_SAP=f'C-{empresa_id}',
            SN_CRAZONSOCIAL='CLIENTE PLANIFICACION',
            SN_CRUT=f'10-{empresa_id}',
            SN_CTIPO='C',
        )
        proveedor = SOCIONEGOCIO.objects.create(
            EP_NID=empresa,
            SN_CCODIGO_SAP=f'P-{empresa_id}',
            SN_CRAZONSOCIAL='PROVEEDOR FALLBACK',
            SN_CRUT=f'20-{empresa_id}',
            SN_CTIPO='S',
        )
        citacion = CITACION.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            PL_NID=planificacion,
            SC_NID=secuencia,
            SN_NID=cliente,
            PRO_NID=proveedor,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=1,
            CI_CTIPO='RECEPCION',
            CI_CESTADO='PENDIENTE',
        )
        ETAPA_LOG.objects.create(
            CI_NID=citacion,
            EP_NID=empresa,
            SC_NID=secuencia,
            ET_NID=etapa,
            US_INICIO_ID=cls.usuario,
            EL_FFECHAINICIO=timezone.now(),
        )
        item = ITEM.objects.create(
            EP_NID=empresa,
            IT_CCODIGO=f'ITEM-{empresa_id}',
            IT_CNOMBRE='PRODUCTO SIN DETALLE',
        )
        CITACION_ITEM.objects.create(CI_NID=citacion, EP_NID=empresa, IT_NID=item)
        SYSLOGGER.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            LOG_FFECHAREGISTRO=timezone.make_aware(datetime(2026, 10, 22, 10, 57)),
            LOG_COPERACION='APRUEBA_AR',
            LOG_CADD1=str(citacion.pk),
        )
        return empresa, planificacion, citacion

    def _request_listone(
        self,
        planificacion,
        empresa_id,
        *,
        evento='',
        tipo='',
        flujo='',
        citacion_id=None,
        es_asistente_cd=False,
    ):
        parametros = {'_empresa_id': str(empresa_id)}
        if evento:
            parametros['evento'] = evento
        if tipo:
            parametros['tipo'] = tipo
        if flujo:
            parametros['flujo'] = flujo
        if citacion_id:
            parametros['citacion'] = str(citacion_id)
        request = RequestFactory().get(f'/pla_listone/{planificacion.pk}', parametros)
        request.user = self.usuario
        request.session = {'empresa_id': empresa_id}
        with patch.object(views, 'Verificar_empresa', return_value=empresa_id), patch.object(
            views, 'obtener_clientes_aceite', return_value=[]
        ), patch.object(
            views, 'usuario_es_asistente_cd', return_value=es_asistente_cd
        ):
            return views.PLANIFICACION_LISTONE(request, planificacion.pk)

    @staticmethod
    def _tabla_resumen(response):
        return response.content.decode().split(
            '<table id="basic-btn1"', 1
        )[1].split('</table>', 1)[0]

    @classmethod
    def _encabezados_resumen(cls, response):
        return [
            html.unescape(re.sub(r'<[^>]+>', '', encabezado)).strip()
            for encabezado in re.findall(
                r'<th[^>]*>(.*?)</th>', cls._tabla_resumen(response), re.DOTALL
            )
        ]

    def test_pla_listall_normal_responde_sin_nameerror(self):
        request = RequestFactory().get('/pla_listall/', {'_empresa_id': '2'})
        request.user = self.usuario
        request.session = {'empresa_id': 2}
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_LISTALL(request)
        self.assertEqual(response.status_code, 200)

    def test_pla_listone_normal_empresa_2_responde(self):
        response = self._request_listone(
            self.plan_2,
            2,
            tipo='RECEPCION',
            flujo='INGRESO_MERCADERIA',
            es_asistente_cd=False,
        )
        self.assertEqual(response.status_code, 200)
        apertura_tabla = response.content.decode().split(
            '<table id="basic-btn1"', 1
        )[1].split('>', 1)[0]
        self.assertNotIn('asistente-cd-sbh-summary', apertura_tabla)

    def test_url_tradicional_sin_evento_usa_layout_especializado(self):
        self.assertFalse(hasattr(self.citacion_2, 'detalle_operacional'))
        response = self._request_listone(
            self.plan_2,
            2,
            tipo='RECEPCION',
            flujo='INGRESO_MERCADERIA',
            es_asistente_cd=True,
        )
        self.assertEqual(response.status_code, 200)
        contenido = response.content.decode()
        tabla = self._tabla_resumen(response)
        self.assertIn('asistente-cd-sbh-summary', tabla)
        self.assertIn('PRODUCTO SIN DETALLE', tabla)
        self.assertIn(self.citacion_2.SC_NID.SE_CNOMBRE, tabla)
        self.assertIn('CLIENTE PLANIFICACION', tabla)
        self.assertIn('PROVEEDOR FALLBACK', tabla)
        self.assertIn('Pendiente', tabla)
        self.assertIn('Aprobado por recepción', tabla)
        self.assertIn('Fecha: 22/10/2026 10:57', tabla)
        self.assertIn('Usuario: pla_resumen_regresion', tabla)
        self.assertIn('Estanque pendiente', tabla)
        self.assertNotIn('ACCIONES', tabla)
        self.assertIn(
            f'onclick="openEstanqueCamionModal({self.citacion_2.pk})"',
            tabla,
        )
        self.assertNotIn('openEditModal', tabla)
        self.assertNotIn('delete_citacion', tabla)
        self.assertIn('Ingreso de camión - asignación de estanque', contenido)
        self.assertIn('Confirmar estanque', contenido)
        self.assertIn('Enviar siguiente etapa', contenido)

    def test_url_notificacion_conserva_evento_y_produce_mismas_columnas(self):
        response_notificacion = self._request_listone(
            self.plan_2,
            2,
            evento='asistente_cd',
            citacion_id=self.citacion_2.pk,
            es_asistente_cd=True,
        )
        response_tradicional = self._request_listone(
            self.plan_2,
            2,
            tipo='RECEPCION',
            flujo='INGRESO_MERCADERIA',
            es_asistente_cd=True,
        )
        self.assertEqual(response_notificacion.status_code, 200)
        self.assertIn(
            f'data-citacion-id="{self.citacion_2.pk}" class="citacion-sugerida-activa"',
            self._tabla_resumen(response_notificacion),
        )
        self.assertNotIn('citacion-sugerida-activa', self._tabla_resumen(response_tradicional))
        self.assertEqual(
            self._encabezados_resumen(response_notificacion),
            self._encabezados_resumen(response_tradicional),
        )
        self.assertEqual(self._encabezados_resumen(response_notificacion), [
            'VER', 'ESTADO RECEPCIÓN', 'SECUENCIA', 'PRODUCTO', 'CLIENTE', 'ESTANQUE DESTINO', 'PROVEEDOR',
            'FECHA CITACIÓN',
        ])
        for texto_trazabilidad in (
            'Aprobado por recepción',
            'Fecha: 22/10/2026 10:57',
            'Usuario: pla_resumen_regresion',
            'Estanque pendiente',
        ):
            self.assertIn(texto_trazabilidad, self._tabla_resumen(response_notificacion))
            self.assertIn(texto_trazabilidad, self._tabla_resumen(response_tradicional))

    def test_estanque_confirmado_usa_eta3_estanque_en_resumen_y_trazabilidad(self):
        campo_estanque = CAMPO.objects.create(
            US_NID=self.usuario,
            EP_NID=self.empresa_2,
            CA_CTIPO='LISTA',
            CA_CCODIGO='ETA3_ESTANQUE',
            CA_CETIQUETA='Estanque',
            CA_BHABILITADO=True,
        )
        etapa = ETAPA_LOG.objects.get(CI_NID=self.citacion_2).ET_NID
        DATO_OPERACION.objects.create(
            US_NID=self.usuario,
            EP_NID=self.empresa_2,
            SC_NID=self.citacion_2.SC_NID,
            ET_NID=etapa,
            CAMP_NID=campo_estanque,
            CI_NID=self.citacion_2,
            DO_FFECHAREGISTRO=timezone.now(),
            DO_CVALOR='TK10',
        )

        response = self._request_listone(
            self.plan_2,
            2,
            tipo='RECEPCION',
            flujo='INGRESO_MERCADERIA',
            es_asistente_cd=True,
        )

        self.assertEqual(response.status_code, 200)
        tabla = self._tabla_resumen(response)
        self.assertIn('<td>TK10</td>', tabla)
        self.assertIn('Estanque: TK10', tabla)
        self.assertNotIn('Estanque pendiente', tabla)

    def test_abrir_notificacion_no_la_resuelve_antes_de_enviar(self):
        notificacion = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.usuario,
            USER_RECEIVER_ID=self.usuario,
            EP_NID=self.empresa_2,
            NOT_CCONTENIDO='Pendiente de Asistente_C_D.',
            NOT_CURL=views._url_notificacion_asistente_cd(self.citacion_2),
        )

        response = self._request_listone(
            self.plan_2, 2,
            tipo='RECEPCION', flujo='INGRESO_MERCADERIA',
            evento='asistente_cd', citacion_id=self.citacion_2.pk,
            es_asistente_cd=True,
        )

        self.assertEqual(response.status_code, 200)
        notificacion.refresh_from_db()
        self.assertFalse(notificacion.NOT_BREAD)
        self.assertIsNone(notificacion.NOT_FFECHALEIDO)

    def test_citacion_notificada_aparece_en_primera_pagina_con_su_ojo(self):
        otra_citacion = CITACION.objects.create(
            US_NID=self.usuario,
            EP_NID=self.empresa_2,
            PL_NID=self.plan_2,
            SC_NID=self.citacion_2.SC_NID,
            SN_NID=self.citacion_2.SN_NID,
            PRO_NID=self.citacion_2.PRO_NID,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=2,
            CI_CTIPO='RECEPCION',
            CI_CESTADO='PENDIENTE',
        )
        ETAPA_LOG.objects.create(
            CI_NID=otra_citacion,
            EP_NID=self.empresa_2,
            SC_NID=otra_citacion.SC_NID,
            ET_NID=ETAPA_LOG.objects.get(CI_NID=self.citacion_2).ET_NID,
            US_INICIO_ID=self.usuario,
            EL_FFECHAINICIO=timezone.now(),
        )
        CITACION_ITEM.objects.create(
            CI_NID=otra_citacion,
            EP_NID=self.empresa_2,
            IT_NID=CITACION_ITEM.objects.get(CI_NID=self.citacion_2).IT_NID,
        )
        for citacion, apertura in ((self.citacion_2, True), (otra_citacion, False)):
            CITACION_DETALLE_OPERACIONAL.objects.create(
                CI_NID=citacion, EP_NID=self.empresa_2,
                CDO_BREQUIERE_APERTURA_LOTE=apertura,
            )

        response = self._request_listone(
            self.plan_2, 2,
            tipo='RECEPCION', flujo='INGRESO_MERCADERIA',
            evento='asistente_cd', citacion_id=otra_citacion.pk,
            es_asistente_cd=True,
        )

        self.assertEqual(response.status_code, 200)
        tabla = self._tabla_resumen(response)
        primera_fila = tabla.split('<tbody>', 1)[1].split('</tr>', 1)[0]
        self.assertIn(f'data-citacion-id="{otra_citacion.pk}"', primera_fila)
        self.assertIn('class="citacion-sugerida-activa"', primera_fila)
        self.assertIn(
            f'onclick="openEstanqueCamionModal({otra_citacion.pk})"',
            primera_fila,
        )
        self.assertIn('Apertura de lote: No', primera_fila)
        fila_original = tabla.split(f'data-citacion-id="{self.citacion_2.pk}"', 1)[1].split('</tr>', 1)[0]
        self.assertIn('Apertura de lote: Sí', fila_original)

    def test_navegacion_directa_sin_evento_ni_flujo_usa_planificacion_real(self):
        response = self._request_listone(
            self.plan_2,
            2,
            es_asistente_cd=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('asistente-cd-sbh-summary', self._tabla_resumen(response))

    def test_multiperfil_en_transferencia_no_activa_resumen(self):
        response = self._request_listone(
            self.plan_2,
            2,
            tipo='RECEPCION',
            flujo='TRANSFERENCIA',
            es_asistente_cd=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('asistente-cd-sbh-summary', self._tabla_resumen(response))

    def test_empresa_1_conserva_listado_normal(self):
        response = self._request_listone(
            self.plan_1,
            1,
            tipo='RECEPCION',
            flujo='INGRESO_MERCADERIA',
            es_asistente_cd=True,
        )
        self.assertEqual(response.status_code, 200)
        apertura_tabla = response.content.decode().split(
            '<table id="basic-btn1"', 1
        )[1].split('>', 1)[0]
        self.assertNotIn('asistente-cd-sbh-summary', apertura_tabla)

    def _preparar_indicadores_acciones(self, empresa_id, tipo, codigo):
        empresa = self.empresa_1 if empresa_id == 1 else self.empresa_2
        plan = self.plan_1 if empresa_id == 1 else self.plan_2
        citacion = self.citacion_1 if empresa_id == 1 else self.citacion_2
        plan.PL_CTIPOCUPO = tipo
        plan.save(update_fields=['PL_CTIPOCUPO'])
        citacion.CI_CTIPO = tipo
        citacion.save(update_fields=['CI_CTIPO'])
        citacion.SC_NID.SE_CTIPO = tipo
        citacion.SC_NID.SE_CCODIGO = codigo
        citacion.SC_NID.save(update_fields=['SE_CTIPO', 'SE_CCODIGO'])
        self.usuario.is_superuser = False
        self.usuario.save(update_fields=['is_superuser'])
        codigo_perfil = 'ASISTENTE_BODEGA' if empresa_id == 1 else 'ASISTENTE_C_D'
        perfil, _ = PERFIL.objects.get_or_create(
            PR_CCODIGO=codigo_perfil,
            defaults={
                'US_NID': self.usuario,
                'PR_CNOMBRE': codigo_perfil,
                'PR_BHABILITADO': True,
            },
        )
        PERFIL_USUARIO.objects.get_or_create(
            US_NID=self.usuario, PR_NID=perfil,
            defaults={'PE_BHABILITADO': True},
        )
        USERS_EMPRESA.objects.get_or_create(US_NID=self.usuario, EP_NID=empresa)
        return plan, citacion

    def _acciones_citacion(self, plan, citacion, empresa_id):
        response = self._request_listone(
            plan, empresa_id, evento='asistente_bodega', citacion_id=citacion.pk,
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode().split(
            f'<tr id="citacion-row-{citacion.pk}"', 1,
        )[1].split('</td>', 1)[0]

    def _asignar_estanque_indicadores(self, citacion):
        campo = CAMPO.objects.create(
            US_NID=self.usuario, EP_NID=citacion.EP_NID,
            CA_CTIPO='LISTA', CA_CCODIGO='ETA3_ESTANQUE',
            CA_CETIQUETA='Estanque', CA_BHABILITADO=True,
        )
        etapa = ETAPA_LOG.objects.get(CI_NID=citacion).ET_NID
        DATO_OPERACION.objects.create(
            US_NID=self.usuario, EP_NID=citacion.EP_NID,
            SC_NID=citacion.SC_NID, ET_NID=etapa, CAMP_NID=campo,
            CI_NID=citacion, DO_FFECHAREGISTRO=timezone.now(), DO_CVALOR='TK10',
        )

    def test_despacho_terramar_sin_estanque_conserva_aprobacion_y_modal(self):
        plan, citacion = self._preparar_indicadores_acciones(
            1, 'DESPACHO', 'DESPACHO_TERRAMAR',
        )
        acciones = self._acciones_citacion(plan, citacion, 1)
        self.assertNotIn('Estanque', re.sub(r'<[^>]+>', '', acciones))
        self.assertIn('Aprobado por recepción', acciones)
        self.assertIn('Fecha: 22/10/2026 10:57', acciones)
        self.assertIn('Usuario: pla_resumen_regresion', acciones)
        self.assertIn(f'openEstanqueCamionModal({citacion.pk})', acciones)

    def test_despacho_terramar_sin_log_no_inventa_fecha_ni_usuario(self):
        plan, citacion = self._preparar_indicadores_acciones(
            1, 'DESPACHO', 'DESPACHO_TERRAMAR',
        )
        SYSLOGGER.objects.filter(LOG_CADD1=str(citacion.pk)).delete()
        acciones = self._acciones_citacion(plan, citacion, 1)
        self.assertNotIn('Estanque', re.sub(r'<[^>]+>', '', acciones))
        self.assertIn('Aprobado por recepción', acciones)
        self.assertIn('No registrada', acciones)
        self.assertIn('No registrado', acciones)

    def test_despacho_terramar_oculta_tambien_estanque_informado_y_estilo(self):
        plan, citacion = self._preparar_indicadores_acciones(
            1, 'DESPACHO', 'DESPACHO_TERRAMAR',
        )
        self._asignar_estanque_indicadores(citacion)
        acciones = self._acciones_citacion(plan, citacion, 1)
        self.assertNotIn('Estanque', re.sub(r'<[^>]+>', '', acciones))
        self.assertNotIn('TK10', acciones)
        self.assertNotIn('citacion-estanque-asignado', acciones)
        # El dato persiste intacto: solo se cambia su presentación.
        self.assertEqual(DATO_OPERACION.objects.get(CI_NID=citacion).DO_CVALOR, 'TK10')

    def test_despacho_terramar_enviado_no_muestra_estanque(self):
        plan, citacion = self._preparar_indicadores_acciones(
            1, 'DESPACHO', 'DESPACHO_TERRAMAR',
        )
        self._asignar_estanque_indicadores(citacion)
        DETALLE_SECUENCIA.objects.filter(SC_NID=citacion.SC_NID).update(SE_NPASO=4)
        acciones = self._acciones_citacion(plan, citacion, 1)
        self.assertIn('Proceso enviado a siguiente etapa', acciones)
        self.assertNotIn('Estanque', re.sub(r'<[^>]+>', '', acciones))
        self.assertNotIn('TK10', acciones)
        self.assertIn(f'openEstanqueCamionModal({citacion.pk})', acciones)

    def test_indicadores_otros_tipos_empresas_y_secuencias_no_cambian(self):
        for empresa_id, tipo, codigo in (
            (1, 'RECEPCION', 'RECEPCION_TERRAMAR'),
            (2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH'),
            (2, 'DESPACHO', 'DESPACHO_SBH'),
            (1, 'DESPACHO', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
        ):
            with self.subTest(empresa_id=empresa_id, tipo=tipo, secuencia=codigo):
                plan, citacion = self._preparar_indicadores_acciones(empresa_id, tipo, codigo)
                acciones = self._acciones_citacion(plan, citacion, empresa_id)
                self.assertIn('Estanque pendiente', acciones)
                self.assertIn('Aprobado por recepción', acciones)

    def test_despacho_sbh_conserva_estanque_informado(self):
        plan, citacion = self._preparar_indicadores_acciones(2, 'DESPACHO', 'DESPACHO_SBH')
        self._asignar_estanque_indicadores(citacion)
        acciones = self._acciones_citacion(plan, citacion, 2)
        self.assertIn('Estanque: TK10', acciones)
        self.assertIn('citacion-estanque-asignado', acciones)
