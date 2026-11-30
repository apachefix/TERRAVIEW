import json
import re
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.template import Context, Template

from apps.home import views


class RevisionDespachoTerramarBodegaExternaTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(
            id=1900,
            username='RGONZALEZ',
            is_superuser=False,
        )

    @staticmethod
    def citacion(*, empresa=1, codigo='DESPACHO_TERRAMAR_BODEGA_EXTERNA'):
        return SimpleNamespace(
            id=38808,
            EP_NID_id=empresa,
            EP_NID=SimpleNamespace(id=empresa, EP_CRAZONSOCIAL='TERRAMAR CHILE'),
            PL_NID_id=1311,
            PL_NID=SimpleNamespace(PL_CTIPOCUPO='DESPACHO'),
            SC_NID=SimpleNamespace(SE_CCODIGO=codigo),
            CI_CTIPO='DESPACHO',
            CI_CESTADO='EN PROCESO',
            ETAPA_ACTUAL=SimpleNamespace(ET_CCODIGO='INGRESO_PLANTA'),
            TAR_NID=None,
            RUT_NID=None,
        )

    def test_citacion_38808_muestra_despacho_y_bodega_sin_roles_sbh(self):
        estado = views.responsables_revision_despacho_terramar_bodega_externa(
            self.citacion(),
        )

        self.assertEqual(estado['Responsable actual'], 'Asistente de Despacho')
        self.assertEqual(estado['Próximo responsable'], 'Asistente de Bodega')
        self.assertNotIn('ASISTENTE_C_D', ' '.join(estado.values()))
        self.assertNotIn('Guardia Portería', ' '.join(estado.values()))

    def test_guardia_porteria_aparece_solo_despues_del_envio_real_a_guardia(self):
        pendiente_bodega = views.responsables_revision_despacho_terramar_bodega_externa(
            self.citacion(),
            aprobado_asistente=True,
        )
        enviado_guardia = views.responsables_revision_despacho_terramar_bodega_externa(
            self.citacion(),
            aprobado_asistente=True,
            enviado_guardia=True,
        )

        self.assertEqual(pendiente_bodega['Responsable actual'], 'Asistente de Bodega')
        self.assertEqual(pendiente_bodega['Próximo responsable'], 'Guardia')
        self.assertEqual(enviado_guardia['Responsable actual'], 'Guardia')
        self.assertEqual(enviado_guardia['Próximo responsable'], 'Guardia Portería')

    def test_regla_no_se_aplica_a_empresa_2_ni_despacho_terramar_normal(self):
        self.assertIsNone(
            views.responsables_revision_despacho_terramar_bodega_externa(
                self.citacion(empresa=2),
            )
        )
        self.assertIsNone(
            views.responsables_revision_despacho_terramar_bodega_externa(
                self.citacion(codigo='DESPACHO_TERRAMAR'),
            )
        )

    def test_presentacion_listado_usa_bodega_para_todo_despacho_terramar(self):
        externa = views.presentacion_destino_revision_preoperacional(
            self.citacion(),
        )
        principal = views.presentacion_destino_revision_preoperacional(
            self.citacion(codigo='DESPACHO_TERRAMAR'),
        )
        sbh = views.presentacion_destino_revision_preoperacional(
            self.citacion(empresa=2, codigo='EST_SBH_CLIENTE'),
        )

        self.assertEqual(externa['destino_revision_display'], 'Asistente de Bodega')
        self.assertEqual(externa['accion_revision_display'], 'Enviar a Asistente de Bodega')
        self.assertNotIn('Asistente_C_D', ' '.join(externa.values()))
        self.assertEqual(principal['codigo_responsable'], 'ASISTENTE_BODEGA')
        self.assertEqual(principal['responsable_actual_label'], 'Asistente de Despacho')
        self.assertEqual(principal['siguiente_responsable_label'], 'Asistente de Bodega')
        self.assertNotIn('Asistente_C_D', ' '.join(principal.values()))
        self.assertEqual(sbh['codigo_responsable'], 'ASISTENTE_CD')
        self.assertEqual(sbh['destino_revision_display'], 'Asistente_C_D')
        self.assertEqual(sbh['accion_revision_display'], 'Enviar a Asistente_C_D')

    def test_render_accion_listado_externo_y_sbh(self):
        source = Path(
            'apps/templates/home/PLANIFICACION/pla_listone.html'
        ).read_text(encoding='utf-8')
        match = re.search(
            r'<div>{{ object\.53\.accion_revision_display\|default:\'Enviar a siguiente responsable\' }}</div>',
            source,
        )
        match_enviado = re.search(
            r'<span class="badge badge-success">Enviado a {{ object\.53\.destino_revision_display\|default:\'siguiente responsable\' }}</span>',
            source,
        )
        self.assertIsNotNone(match)
        self.assertIsNotNone(match_enviado)
        fragmento = Template(match.group(0))
        fragmento_enviado = Template(match_enviado.group(0))

        def render(citacion):
            fila = [''] * 54
            fila[53] = views.presentacion_destino_revision_preoperacional(citacion)
            return fragmento.render(Context({'object': fila}))

        html_externo = render(self.citacion(codigo='DESPACHO_TERRAMAR'))
        html_sbh = render(self.citacion(empresa=2, codigo='EST_SBH_CLIENTE'))
        fila_externa = [''] * 54
        fila_externa[53] = views.presentacion_destino_revision_preoperacional(
            self.citacion(codigo='DESPACHO_TERRAMAR')
        )
        html_enviado_externo = fragmento_enviado.render(Context({'object': fila_externa}))

        self.assertIn('Enviar a Asistente de Bodega', html_externo)
        self.assertNotIn('Asistente_C_D', html_externo)
        self.assertIn('Enviado a Asistente de Bodega', html_enviado_externo)
        self.assertNotIn('Asistente_C_D', html_enviado_externo)
        self.assertIn('Enviar a Asistente_C_D', html_sbh)

    def _aprobar(self, *, paso=2, es_asistente_despacho=True, codigo='DESPACHO_TERRAMAR_BODEGA_EXTERNA'):
        citacion = self.citacion(codigo=codigo)
        camion = SimpleNamespace(id=161)
        request = self.factory.post(
            '/pla-citacion-aprobar-asistente/38808/',
            {'datos_validados': 'true'},
        )
        request.user = self.usuario
        destinatarios = [
            SimpleNamespace(id=1897, username='RPEÑA'),
            SimpleNamespace(id=1899, username='CVALENZUELA'),
        ]
        notificaciones = [
            SimpleNamespace(USER_RECEIVER_ID=destinatario)
            for destinatario in destinatarios
        ]
        with ExitStack() as stack:
            stack.enter_context(patch.object(views, 'Verificar_empresa', return_value=1))
            stack.enter_context(patch.object(views, 'usuario_es_asistente_recepcion', return_value=not es_asistente_despacho))
            stack.enter_context(patch.object(views, 'usuario_es_asistente_despacho_empresa', return_value=es_asistente_despacho))
            stack.enter_context(patch.object(views.transaction, 'atomic', return_value=nullcontext()))
            stack.enter_context(patch.object(views, 'es_recepcion_prosesa_piso_2', return_value=False))
            stack.enter_context(patch.object(views, 'es_recepcion_new_jersey_p3', return_value=False))
            stack.enter_context(patch.object(views, 'unidad_peso_guia_revision_recepcion', return_value=''))
            stack.enter_context(patch.object(views, 'es_flujo_preoperacional_terramar', return_value=True))
            stack.enter_context(patch.object(views, 'es_flujo_recepcion_estanque_sbh', return_value=False))
            stack.enter_context(patch.object(views, 'es_flujo_recepcion_new_jersey_sin_calidad', return_value=False))
            stack.enter_context(patch.object(views, 'es_recepcion_new_jersey_p1_con_calidad', return_value=False))
            stack.enter_context(patch.object(views, 'es_citacion_despacho', return_value=True))
            stack.enter_context(patch.object(views, '_contexto_ingreso_camion_patio', return_value={
                'camion': camion,
                'requiere_ruta_transportista': False,
            }))
            stack.enter_context(patch.object(views, 'requiere_ruta_transportista_revision', return_value=False))
            stack.enter_context(patch.object(views, 'guardar_dato_operacion_codigo'))
            stack.enter_context(patch.object(views, 'registrar_log_camion_no_planificado'))
            avance = stack.enter_context(patch.object(
                views,
                'avanzar_citacion_a_siguiente_etapa',
                return_value=(
                    citacion.ETAPA_ACTUAL,
                    SimpleNamespace(ET_CCODIGO='AUTORIZACION_INGRESO'),
                ),
            ))
            stack.enter_context(patch.object(views, 'obtener_datos_operacion_citacion', return_value=({}, [])))
            stack.enter_context(patch.object(views, 'obtener_almacen_planificacion', return_value='BODEGA EXTERNA'))
            notificar = stack.enter_context(patch.object(
                views,
                'notificar_asistentes_bodega_citacion',
                return_value=notificaciones,
            ))
            resolver = stack.enter_context(patch.object(
                views,
                'resolver_notificaciones_camion_patio_asistente_despacho',
                return_value=2,
            ))
            citaciones = stack.enter_context(patch.object(views.CITACION.objects, 'select_for_update'))
            citaciones.return_value.select_related.return_value.get.return_value = citacion
            detalles = stack.enter_context(patch.object(views.DETALLE_SECUENCIA.objects, 'filter'))
            detalles.return_value.first.return_value = SimpleNamespace(SE_NPASO=paso)
            etapas = stack.enter_context(patch.object(views.ETAPA_LOG.objects, 'filter'))
            etapas.return_value.exists.return_value = True

            response = views.APROBAR_CAMION_ASISTENTE(request, citacion.id)

        return response, avance, notificar, resolver

    def test_asistente_despacho_aprueba_y_deriva_a_todos_los_asistentes_bodega(self):
        response, avance, notificar, resolver = self._aprobar()

        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertEqual(data['proximo_responsable'], 'ASISTENTE_BODEGA')
        self.assertEqual(data['notificados_bodega'], 2)
        self.assertEqual(data['notificados_cd'], 0)
        self.assertEqual(data['notificaciones_asistente_despacho_resueltas'], 2)
        self.assertEqual(avance.call_args.kwargs['accion'], 'ENVIA_ASISTENTE_BODEGA')
        mensaje = notificar.call_args.args[2]
        self.assertIn('Asistente Despacho', mensaje)
        self.assertIn('Asistente de Bodega', mensaje)
        resolver.assert_called_once()

    def test_despacho_terramar_principal_notifica_bodega_y_no_asistente_cd(self):
        response, _avance, notificar, _resolver = self._aprobar(
            codigo='DESPACHO_TERRAMAR',
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertEqual(data['proximo_responsable'], 'ASISTENTE_BODEGA')
        self.assertEqual(data['notificados_bodega'], 2)
        self.assertEqual(data['notificados_cd'], 0)
        self.assertIn('Asistente_bodega', data['message'])
        notificar.assert_called_once()

    def test_asistente_recepcion_no_puede_aprobar_el_flujo_externo(self):
        response, avance, notificar, resolver = self._aprobar(
            es_asistente_despacho=False,
        )

        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(avance.called)
        self.assertFalse(notificar.called)
        self.assertFalse(resolver.called)

    def test_segunda_aprobacion_se_bloquea_por_estado_actual(self):
        response, avance, notificar, resolver = self._aprobar(paso=3)

        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('Asistente de Despacho', response.content.decode('utf-8'))
        self.assertFalse(avance.called)
        self.assertFalse(notificar.called)
        self.assertFalse(resolver.called)

    def test_template_usa_banderas_del_backend_para_aislar_el_modal(self):
        template = Path(
            'apps/templates/home/PLANIFICACION/pla_listone.html'
        ).read_text(encoding='utf-8')

        self.assertIn(
            "response.es_despacho_terramar_bodega_externa ? renderRevisionSection('Flujo de responsables'",
            template,
        )
        self.assertIn('response.mostrar_responsable_preoperacional', template)
        self.assertIn('response.responsable_preoperacional_label', template)
        self.assertIn('response.responsable_preoperacional || {}', template)
        self.assertNotIn("renderRevisionSection('Asistente C_D', response.asistente_cd)", template)
        self.assertIn(
            "response.mostrar_guardia_porteria ? renderRevisionSection('Guardia Portería'",
            template,
        )

