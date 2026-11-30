import json
import re
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.template import Context, Template
from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from apps.home import views


class AutorizarSalidaVisualTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = get_template(
            'home/CITACION/operacion_planta.html'
        ).template.source
        inicio_revision = '{# La autorizacion dentro de la revision se conserva solo para Recepcion. #}'
        inicio_final = '{# Despachos no Terramar autorizan desde un bloque final separado. #}'
        fin_final = '{# Fin autorizacion final despacho. #}'
        try:
            revision = cls.source.split(inicio_revision, 1)[1].split(inicio_final, 1)[0]
            final_generico = cls.source.split(inicio_final, 1)[1].split(fin_final, 1)[0]
        except IndexError as exc:
            raise AssertionError('No se encontraron los bloques de autorizacion.') from exc
        cls.actions_template = Template(revision + final_generico)
        inicio_transferencia = '{% if transferencia_sbh_v2 and paso.requiere_autorizar_salida and not paso.autorizar_salida.registrada %}'
        fin_transferencia = '{% if paso.requiere_inspeccion_inicio_carga %}'
        cls.transferencia_template = Template(
            cls.source[cls.source.index(inicio_transferencia):cls.source.index(fin_transferencia, cls.source.index(inicio_transferencia))]
        )
        inicio_documentos = '{% if paso.requiere_autorizar_salida_terramar %}'
        documentos = cls.source[cls.source.index(inicio_documentos):cls.source.index(inicio_transferencia)]
        cls.documentos_transferencia_template = Template(
            documentos.replace("{% include 'home/CITACION/documentos_timbrados_recepcion.html' %}", '')
        )
        final_terramar = re.search(
            r'(<button class="btn btn-success btn-autorizar-salida-despacho-terramar".*?</button>)',
            cls.source, flags=re.DOTALL,
        )
        if not final_terramar:
            raise AssertionError('No se encontro el boton final de Despacho Terramar.')
        cls.final_terramar_template = Template(final_terramar.group(1))

    def render_actions(
        self, *, es_despacho, requiere_autorizar_salida=True,
        requiere_final_terramar=False, es_sbh_recepcion=False,
        secuencia='DESPACHO_SBH', es_new_jersey_p1=False,
        es_new_jersey_p3=False, transferencia_sbh_v2=False,
    ):
        contexto = Context({
            'es_new_jersey_p1': es_new_jersey_p1,
            'transferencia_sbh_v2': transferencia_sbh_v2,
            'transferencia_sbh_final': {'created': True},
            'citacion': SimpleNamespace(
                CI_CTIPO='DESPACHO' if es_despacho else 'RECEPCION',
                SC_NID=SimpleNamespace(SE_CCODIGO=secuencia),
            ),
            'paso': {
                'activo': True,
                'puede_editar': True,
                'responsable': 'Asistente Despacho',
                'es_despacho': es_despacho,
                'requiere_autorizar_salida': requiere_autorizar_salida,
                'requiere_autorizar_salida_despacho_terramar': requiere_final_terramar,
                'es_sbh_recepcion': es_sbh_recepcion,
                'es_new_jersey_p3': es_new_jersey_p3,
                'autorizar_salida': {
                    'revision_conformidad': {'recepcion_conforme': 'SI'},
                },
                'drafts_sap_despacho_operacionales': {
                    'aplicable': False,
                    'documentacion_completa': True,
                    'todos_actualizados': True,
                    'completos': True,
                },
            },
        })
        html = self.actions_template.render(contexto)
        if requiere_final_terramar:
            html += self.final_terramar_template.render(contexto)
        return html

    def test_guardas_de_etapa_y_permiso_impiden_autorizar_en_documentacion(self):
        inicio = "{% if paso.nombre == 'Autorizar Salida' and paso.requiere_autorizar_salida_despacho_terramar %}"
        bloque = self.source.split(inicio, 1)[1].split('{% if paso.requiere_autorizar_salida_terramar %}', 1)[0]
        template = Template(inicio + bloque)
        for nombre, permiso, esperado in (
            ('Documentación', True, False),
            ('Autorizar Salida', False, False),
            ('Autorizar Salida', True, True),
        ):
            with self.subTest(nombre=nombre, permiso=permiso):
                html = template.render(Context({'paso': {
                    'nombre': nombre, 'requiere_autorizar_salida_despacho_terramar': True,
                    'activo': True, 'puede_editar': True,
                    'puede_autorizar_salida_despacho_terramar': permiso,
                }}))
                self.assertEqual('btn-autorizar-salida-despacho-terramar' in html, esperado)

    def assert_un_boton_final(self, html):
        total = (
            html.count('btn-autorizar-salida-operacion')
            + html.count('btn-autorizar-salida-despacho-terramar')
        )
        self.assertEqual(total, 1, html)

    def test_despacho_terramar_tiene_un_solo_boton_final(self):
        html = self.render_actions(
            es_despacho=True,
            secuencia='DESPACHO_TERRAMAR',
            requiere_final_terramar=True,
        )
        self.assertNotIn('btn-autorizar-salida-operacion', html)
        self.assert_un_boton_final(html)

    def test_despacho_terramar_bodega_externa_tiene_un_solo_boton_final(self):
        html = self.render_actions(
            es_despacho=True,
            secuencia='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            requiere_final_terramar=True,
        )
        self.assertNotIn('btn-autorizar-salida-operacion', html)
        self.assert_un_boton_final(html)

    def test_despacho_sbh_mueve_el_unico_boton_al_bloque_final(self):
        html = self.render_actions(es_despacho=True)
        self.assertIn('operacion-autorizar-final-despacho', html)
        self.assert_un_boton_final(html)

    def test_despacho_servicio_sin_etapa_autorizar_no_agrega_boton(self):
        html = self.render_actions(
            es_despacho=True,
            requiere_autorizar_salida=False,
            secuencia='DESPACHO_SERVICIO',
        )
        self.assertNotIn('btn-autorizar-salida-operacion', html)
        self.assertNotIn('btn-autorizar-salida-despacho-terramar', html)

    def test_sbh_recepcion_bodega_externa_oculta_boton_intermedio(self):
        html = self.render_actions(
            es_despacho=False,
            es_sbh_recepcion=True,
            secuencia='RECEPCION_BODEGA_EXTERNA',
        )

        self.assertNotIn('btn-autorizar-salida-operacion', html)

    def test_new_jersey_p1_oculta_boton_intermedio_en_ambas_modalidades(self):
        for secuencia in views.SECUENCIAS_RECEPCION_NEW_JERSEY_P1:
            with self.subTest(secuencia=secuencia):
                html = self.render_actions(
                    es_despacho=False,
                    es_sbh_recepcion=True,
                    secuencia=secuencia,
                    es_new_jersey_p1=True,
                )
                self.assertNotIn('btn-autorizar-salida-operacion', html)

    def test_new_jersey_p3_oculta_boton_intermedio_y_conserva_boton_final(self):
        html = self.render_actions(
            es_despacho=False,
            es_sbh_recepcion=True,
            secuencia=views.SECUENCIA_RECEPCION_NEW_JERSEY_P3,
            es_new_jersey_p3=True,
        )
        self.assertNotIn('btn-autorizar-salida-operacion', html)

    def test_recepcion_no_cambia_su_boton_existente(self):
        casos = (
            (True, 'RECEPCION_TRASVASIJE'),
            (True, 'RECEPCION_ESTANQUE_SBH'),
            (True, 'RECEPCION_PROSESA_PISO_1'),
            (True, 'RECEPCION_PROSESA_PISO_2'),
            (False, 'RECEPCION_BODEGA_EXTERNA'),
        )

        for es_sbh_recepcion, secuencia in casos:
            with self.subTest(
                es_sbh_recepcion=es_sbh_recepcion,
                secuencia=secuencia,
            ):
                html = self.render_actions(
                    es_despacho=False,
                    es_sbh_recepcion=es_sbh_recepcion,
                    secuencia=secuencia,
                )
                self.assertIn('btn-autorizar-salida-operacion', html)

    def test_transferencia_sbh_tiene_un_solo_boton_final_azul(self):
        html = self.transferencia_template.render(Context({
            'transferencia_sbh_v2': True,
            'transferencia_sbh_final': {'created': True},
            'citacion': SimpleNamespace(CI_CTIPO='DESPACHO'),
            'paso': {
                'nombre': 'Autorizar Salida', 'orden': 7,
                'requiere_autorizar_salida': True, 'activo': True, 'puede_editar': True,
                'puede_guardar_observacion': True, 'observacion': '',
                'autorizar_salida': {
                    'registrada': False, 'observacion_descarga': '',
                    'revision_conformidad': {'observacion': ''},
                },
            },
        }))
        self.assert_un_boton_final(html)
        self.assertEqual(html.count('Revision de descarga'), 1)
        self.assertEqual(html.count('DESPACHO CONFORME'), 1)
        self.assertNotIn('RECEPCIÓN CONFORME', html)
        self.assertIn('op-glass-button is-secondary btn-autorizar-salida-operacion', html)
        self.assertNotIn('op-glass-button is-success btn-autorizar-salida-operacion', html)

    def test_conformidad_documentacion_respeta_tipo_de_citacion(self):
        for tipo, titulo, excluido in (
            ('DESPACHO', 'DESPACHO CONFORME', 'RECEPCIÓN CONFORME'),
            ('RECEPCION', 'RECEPCIÓN CONFORME', 'DESPACHO CONFORME'),
        ):
            with self.subTest(tipo=tipo):
                html = render_to_string(
                    'home/CITACION/_documentacion_conforme_despacho_terramar.html',
                    {
                        'citacion': SimpleNamespace(CI_CTIPO=tipo),
                        'paso': {'documentacion_despacho_terramar': {
                            'revision_conformidad': {'recepcion_conforme': 'SI'},
                        }},
                    },
                )
                self.assertIn(titulo, html)
                self.assertNotIn(excluido, html)
                self.assertIn('conforme: SÍ', html)

    def test_transferencia_sbh_card_sap_antes_del_card_conforme(self):
        inicio = self.source.index('{% elif paso.requiere_autorizar_salida %}')
        fin = self.source.index('{% if paso.requiere_inspeccion_inicio_carga %}', inicio)
        etapa = self.source[inicio:fin]
        include_sap = "{% include 'home/CITACION/_transferencia_sbh_final.html' %}"
        self.assertEqual(etapa.count(include_sap), 1)
        self.assertEqual(etapa.count('op-transferencia-sbh-conforme-card'), 1)
        self.assertEqual(etapa.count('op-transferencia-sbh-revision-final'), 1)
        paquete = etapa.index('Paquete documental de salida')
        antecedentes = etapa.index('Antecedentes no incluidos en salida', paquete)
        timbrados = etapa.index("{% include 'home/CITACION/documentos_timbrados_recepcion.html' %}", paquete)
        revision = etapa.index('op-transferencia-sbh-revision-final')
        self.assertLess(etapa.index(include_sap), paquete)
        self.assertLess(paquete, antecedentes)
        self.assertLess(antecedentes, timbrados)
        self.assertLess(timbrados, revision)
        self.assertLess(revision, etapa.index('op-transferencia-sbh-conforme-card'))
        self.assertLess(etapa.index('op-transferencia-sbh-conforme-card'), etapa.index('op-authorize-final-actions', revision))
        self.assertIn('{% if paso.activo and paso.puede_editar and not transferencia_sbh_v2 %}', etapa)

    def test_transferencia_sbh_documentos_no_agrega_segundo_boton(self):
        paso = {
            'activo': True, 'puede_editar': True,
            'requiere_autorizar_salida_terramar': True,
            'documentacion_terramar': {'originales': [], 'tickets': [], 'antecedentes': []},
        }
        html = self.documentos_transferencia_template.render(Context({
            'paso': paso, 'transferencia_sbh_v2': True,
        }))
        self.assertNotIn('btn-autorizar-salida-terramar', html)
        self.assertIn('Paquete documental de salida', html)

    def test_controles_independientes_y_boton_final_permanecen(self):
        self.assertIn('autorizacion-observacion-descarga', self.source)
        self.assertIn('data-observacion-target="autorizar_salida"', self.source)
        self.assertIn('op-conforme-option op-conforme-si', self.source)
        self.assertIn('op-conforme-option op-conforme-no', self.source)
        self.assertIn('btn-autorizar-salida-despacho-terramar', self.source)
        self.assertIn('btn-timbrar-documentos-terramar', self.source)

    def test_handlers_sin_doble_submit_permanecen(self):
        self.assertEqual(
            self.source.count("$(document).on('click', '.btn-autorizar-salida-operacion'"),
            1,
        )
        self.assertIn("accion: 'guardar_conformidad'", self.source)
        self.assertEqual(
            self.source.count("$(document).on('submit', '.form-autorizar-salida-despacho-terramar'"),
            1,
        )
        self.assertGreaterEqual(
            self.source.count("{% url 'ajax_operacion_planta_autorizar_salida' citacion.id %}"),
            2,
        )


class RevisionConformidadDespachoBackendTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(
            id=91,
            username='Asistente_Despacho',
            is_superuser=False,
        )
        self.citacion = SimpleNamespace(
            id=38831,
            pk=38831,
            CI_CTIPO='DESPACHO',
            EP_NID_id=1,
            EP_NID=SimpleNamespace(id=1, EP_CRAZONSOCIAL='TERRAMAR CHILE'),
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR'),
            PL_NID=None,
        )

    def guardar_revision(self, valor):
        request = self.factory.post('/operacion-planta/38831/autorizar-salida/', {
            'accion': 'guardar_conformidad',
            'recepcion_conforme': valor,
            'observacion_descarga': f'Revision {valor}',
        })
        request.user = self.user
        queryset = Mock()
        queryset.order_by.return_value.first.return_value = None
        metadata = {'recepcion_conforme': valor, 'observacion': f'Revision {valor}'}
        patches = (
            patch.object(views, 'usuario_es_operacion_planta', return_value=True),
            patch.object(
                views, '_obtener_citacion_operacion_planta_ajax',
                return_value=(self.citacion, None),
            ),
            patch.object(views, 'es_recepcion_prosesa_piso_2', return_value=False),
            patch.object(views, 'es_citacion_recepcion_terramar', return_value=False),
            patch.object(views, '_empresa_timbre_recepcion', return_value='TERRAMAR'),
            patch.object(views, 'es_recepcion_new_jersey_p3', return_value=False),
            patch.object(
                views.OPERACION_PLANTA_LOG.objects, 'filter',
                return_value=queryset,
            ),
            patch.object(
                views, 'obtener_pasos_operacion_citacion',
                return_value=('DESPACHO TERRAMAR', []),
            ),
            patch.object(
                views, 'obtener_paso_activo_operacion',
                return_value=(views.PASO_AUTORIZAR_SALIDA, ['ASISTENTE DESPACHO'], set()),
            ),
            patch.object(views, 'usuario_puede_paso_operacion', return_value=True),
            patch.object(views, 'es_despacho_sbh_operacion', return_value=False),
            patch.object(views, '_leer_revision_conformidad_sbh', return_value={}),
            patch.object(
                views, '_recargar_citacion_bloqueada_operacion',
                return_value=self.citacion,
            ),
            patch.object(views.transaction, 'atomic', return_value=nullcontext()),
        )
        with ExitStack() as stack:
            for current_patch in patches:
                stack.enter_context(current_patch)
            completar_documentacion = stack.enter_context(patch.object(
                views, 'ajax_operacion_planta_documentacion_despacho_terramar_completar',
                return_value=views.JsonResponse({'ok': True}),
            ))
            guardar = stack.enter_context(
                patch.object(views, '_guardar_revision_conformidad_sbh', return_value=metadata)
            )
            autorizar = stack.enter_context(patch.object(views, '_registrar_autorizar_salida'))
            crear_log = stack.enter_context(patch.object(views.OPERACION_PLANTA_LOG.objects, 'create'))
            response = views.ajax_operacion_planta_autorizar_salida(request, self.citacion.id)
        self.assertEqual(response.status_code, 200, response.content)
        completar_documentacion.assert_called_once_with(request, self.citacion.id)
        guardar.assert_not_called()
        autorizar.assert_not_called()
        crear_log.assert_not_called()

    def test_marcar_si_delega_cierre_a_documentacion(self):
        self.guardar_revision('SI')

    def test_marcar_no_delega_revision_a_documentacion(self):
        self.guardar_revision('NO')

    def test_post_generico_sin_accion_no_autoriza_despacho_terramar(self):
        request = self.factory.post(
            '/operacion-planta/38831/autorizar-salida/',
            {'recepcion_conforme': 'SI', 'observacion_descarga': ''},
        )
        request.user = self.user

        with patch.object(
            views,
            'usuario_es_operacion_planta',
            return_value=True,
        ), patch.object(
            views,
            '_obtener_citacion_operacion_planta_ajax',
            return_value=(self.citacion, None),
        ), patch.object(
            views,
            '_registrar_autorizar_salida',
        ) as autorizar, patch.object(
            views.OPERACION_PLANTA_LOG.objects,
            'create',
        ) as crear_log, patch.object(
            views,
            'obtener_paso_activo_operacion',
        ) as obtener_paso:
            response = views.ajax_operacion_planta_autorizar_salida(
                request,
                self.citacion.id,
            )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            json.loads(response.content)['message'],
            'Para Despacho Terramar, la autorización final debe realizarse '
            'desde el botón final de Autorizar Salida.',
        )
        autorizar.assert_not_called()
        crear_log.assert_not_called()
        obtener_paso.assert_not_called()


class AutorizarSalidaDespachoTerramarBackendTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(id=91, username='Guardia_Porteria', is_authenticated=True, is_active=True)
        self.citacion = SimpleNamespace(
            id=38831,
            pk=38831,
            CI_CTIPO='DESPACHO',
            EP_NID_id=1,
            EP_NID=SimpleNamespace(id=1, EP_CRAZONSOCIAL='TERRAMAR CHILE'),
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR'),
            PL_NID=None,
        )

    def test_endpoint_especifico_autoriza_y_completa(self):
        request = self.factory.post(
            '/operacion-planta/38831/despacho-terramar/autorizar-salida/',
            {'documentacion_validada': '1', 'observacion': ''},
        )
        request.user = self.user
        log_queryset = Mock()
        log_queryset.exists.return_value = False
        log = SimpleNamespace(OPL_FFECHAREGISTRO=timezone.now())

        with patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True), patch.object(
            views, '_resolver_notificaciones_relleno',
        ), patch.object(views, '_notificar_transicion_relleno'), patch.object(
            views,
            '_obtener_citacion_operacion_planta_ajax',
            return_value=(self.citacion, None),
        ), patch.object(
            views,
            'usuario_puede_paso_operacion',
            return_value=True,
        ), patch.object(
            views,
            '_recargar_citacion_bloqueada_operacion',
            return_value=self.citacion,
        ), patch.object(
            views.OPERACION_PLANTA_LOG.objects,
            'filter',
            return_value=log_queryset,
        ), patch.object(
            views,
            '_paso_activo_es',
            return_value=True,
        ), patch.object(
            views,
            '_validar_dependencias_autorizacion_despacho_terramar',
            return_value='',
        ), patch.object(
            views,
            '_guardar_metadata_documentacion_despacho_terramar',
        ) as guardar_metadata, patch.object(
            views.OPERACION_PLANTA_LOG.objects,
            'create',
            return_value=log,
        ) as crear_log, patch.object(
            views,
            'es_despacho_terramar_bodega_externa_con_relleno',
            return_value=False,
        ), patch.object(
            views.transaction,
            'atomic',
            return_value=nullcontext(),
        ):
            response = views.ajax_operacion_planta_autorizar_salida_despacho_terramar(
                request,
                self.citacion.id,
            )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('Confirmar Salida', json.loads(response.content)['mensaje'])
        guardar_metadata.assert_called_once()
        self.assertEqual(
            guardar_metadata.call_args.args[2],
            views.CAMPO_DESP_TERR_AUTORIZACION_SALIDA,
        )
        crear_log.assert_called_once()
        self.assertEqual(
            crear_log.call_args.kwargs['OPL_CPASO'],
            views.PASO_AUTORIZAR_SALIDA,
        )
        self.assertEqual(
            crear_log.call_args.kwargs['OPL_CESTADO'],
            views.OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )


class AutorizarSalidaSbhBackendContractTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(
            username='Asistente_Recepcion',
            is_superuser=False,
        )
        self.citacion = SimpleNamespace(
            id=38722,
            CI_CTIPO='RECEPCION',
            EP_NID_id=2,
            EP_NID=SimpleNamespace(id=2, EP_CRAZONSOCIAL='ACEITES SBH'),
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
            PL_NID=None,
        )

    def request(self, **data):
        request = self.factory.post(
            '/operacion-planta/38722/autorizar-salida/',
            data,
        )
        request.user = self.user
        return request

    def common_patches(self, *, documentos_completos=True, draft_actualizado=True):
        log_queryset = Mock()
        log_queryset.order_by.return_value.first.return_value = None
        log = SimpleNamespace(OPL_FFECHAREGISTRO=timezone.now())
        return (
            patch.object(views, 'usuario_es_operacion_planta', return_value=True),
            patch.object(
                views,
                '_obtener_citacion_operacion_planta_ajax',
                return_value=(self.citacion, None),
            ),
            patch.object(
                views,
                'es_citacion_recepcion_terramar',
                return_value=False,
            ),
            patch.object(
                views,
                '_empresa_timbre_recepcion',
                return_value='SBH',
            ),
            patch.object(
                views,
                'obtener_pasos_operacion_citacion',
                return_value=('RECEPCION BODEGA EXTERNA', []),
            ),
            patch.object(
                views,
                'obtener_paso_activo_operacion',
                return_value=(
                    views.PASO_AUTORIZAR_SALIDA,
                    ['ASISTENTE DE RECEPCION'],
                    set(),
                ),
            ),
            patch.object(
                views,
                'usuario_puede_paso_operacion',
                return_value=True,
            ),
            patch.object(
                views,
                'es_despacho_sbh_operacion',
                return_value=False,
            ),
            patch.object(
                views,
                'es_despacho_bodega_externa_operacion',
                return_value=False,
            ),
            patch.object(
                views,
                '_leer_revision_conformidad_sbh',
                return_value={
                    'recepcion_conforme': 'SI',
                    'observacion': 'Duracion descarga: 01:04:36',
                },
            ),
            patch.object(
                views,
                'aplica_timbraje_recepcion',
                return_value=True,
            ),
            patch.object(
                views,
                '_estado_timbrado_documentos_terramar',
                return_value={'completo': documentos_completos},
            ),
            patch.object(
                views,
                'get_goods_receipt_draft_update_status',
                return_value={
                    'updated': draft_actualizado,
                    'is_error': False,
                },
            ),
            patch.object(
                views,
                'get_goods_receipt_draft_guide_status',
                return_value={'sent': True, 'docentry': 3543},
            ),
            patch.object(
                views.OPERACION_PLANTA_LOG.objects,
                'filter',
                return_value=log_queryset,
            ),
            patch.object(
                views.OPERACION_PLANTA_LOG.objects,
                'create',
                return_value=log,
            ),
            patch.object(views.transaction, 'atomic', return_value=nullcontext()),
        )

    def run_final(self, *, documentos_completos=True, draft_actualizado=True):
        patches = self.common_patches(
            documentos_completos=documentos_completos,
            draft_actualizado=draft_actualizado,
        )
        registrar = patch.object(
            views,
            '_registrar_autorizar_salida',
            return_value={
                'recepcion_conforme': 'SI',
                'observacion_descarga': 'Duracion descarga: 01:04:36',
            },
        )
        with ExitStack() as stack:
            for current_patch in patches:
                stack.enter_context(current_patch)
            registrar_mock = stack.enter_context(registrar)
            response = views.ajax_operacion_planta_autorizar_salida(
                self.request(),
                self.citacion.id,
            )
        return response, registrar_mock

    def test_conformidad_se_guarda_sin_autorizar_salida(self):
        metadata = {
            'recepcion_conforme': 'SI',
            'observacion': 'Duracion descarga: 01:04:36',
        }
        with patch.object(
            views,
            'usuario_es_operacion_planta',
            return_value=True,
        ), patch.object(
            views,
            '_obtener_citacion_operacion_planta_ajax',
            return_value=(self.citacion, None),
        ), patch.object(
            views,
            'es_citacion_recepcion_terramar',
            return_value=False,
        ), patch.object(
            views,
            '_empresa_timbre_recepcion',
            return_value='SBH',
        ), patch.object(
            views,
            'usuario_es_asistente_recepcion',
            return_value=True,
        ), patch.object(
            views,
            '_paso_activo_es',
            return_value=True,
        ), patch.object(
            views,
            '_leer_revision_conformidad_sbh',
            return_value={},
        ), patch.object(
            views,
            '_recargar_citacion_bloqueada_operacion',
            return_value=self.citacion,
        ), patch.object(
            views,
            '_guardar_revision_conformidad_sbh',
            return_value=metadata,
        ) as guardar, patch.object(
            views,
            '_registrar_autorizar_salida',
        ) as autorizar, patch.object(
            views.transaction,
            'atomic',
            return_value=nullcontext(),
        ):
            response = views.ajax_operacion_planta_autorizar_salida(
                self.request(
                    accion='guardar_conformidad',
                    recepcion_conforme='SI',
                    observacion_descarga='Duracion descarga: 01:04:36',
                ),
                self.citacion.id,
            )

        self.assertEqual(response.status_code, 200)
        guardar.assert_called_once()
        autorizar.assert_not_called()

    def test_documentacion_pendiente_bloquea_autorizacion(self):
        response, registrar = self.run_final(documentos_completos=False)

        self.assertEqual(response.status_code, 409)
        self.assertIn('timbrar todos los documentos', response.content.decode())
        registrar.assert_not_called()

    def test_draft_pendiente_bloquea_autorizacion(self):
        response, registrar = self.run_final(draft_actualizado=False)

        self.assertEqual(response.status_code, 400)
        self.assertIn('actualizar el Borrador SAP', response.content.decode())
        registrar.assert_not_called()

    def test_condiciones_completas_autorizan_y_avanzan(self):
        with patch.object(views, 'obtener_lote_recepcion_sap') as obtener_lote:
            response, registrar = self.run_final()

        self.assertEqual(response.status_code, 200)
        self.assertIn('avanzo a Confirmar Salida', response.content.decode())
        obtener_lote.assert_not_called()
        registrar.assert_called_once_with(
            self.citacion,
            self.user,
            'SI',
            'Duracion descarga: 01:04:36',
        )
