from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase

from apps.home import views
from apps.home.models import PERFIL, PERFIL_USUARIO


class ResumenGuardiaRevisionTests(SimpleTestCase):
    def _citacion(self, empresa_id, tipo):
        return SimpleNamespace(
            id=38817,
            EP_NID_id=empresa_id,
            CI_CTIPO=tipo,
            PL_NID=SimpleNamespace(PL_CTIPOCUPO=tipo),
            CON_NID=None,
            CA_NID=None,
        )

    def _camion(self, **cambios):
        datos = {
            'CON_NID': None,
            'CPA_CNOMBRE_CONDUCTOR': 'VICTOR ALVARADO',
            'CPA_CRUT_CONDUCTOR': '13525911-K',
            'CPA_CTELEFONO_CONDUCTOR': '963050241',
            'CPA_CCODIGO_PAIS_TELEFONO': '+56',
            'CPA_CTRANSPORTISTA_DECLARADO': 'OCEAN TRUCKS',
            'CPA_CPATENTE': 'VDDS10',
            'CPA_CPRODUCTO_DECLARADO': 'ACEITE DE CANOLA',
            'CPA_CINSUMO_DECLARADO_GUIA': '',
        }
        datos.update(cambios)
        return SimpleNamespace(**datos)

    def _resumen(self, empresa_id, tipo=views.CIT_RECEPCION, **kwargs):
        camion = kwargs.pop('camion', self._camion())
        with patch.object(
            views,
            'obtener_patente_operacional_vigente',
            return_value=camion.CPA_CPATENTE,
        ):
            return views.construir_resumen_guardia_revision(
                self._citacion(empresa_id, tipo),
                contexto_ingreso={'camion': camion},
                valores_ingreso=kwargs.pop('valores_ingreso', {}),
                detalle_operacional=kwargs.pop('detalle_operacional', {}),
                detalle_despacho=kwargs.pop('detalle_despacho', {}),
                citacion_item=kwargs.pop('citacion_item', None),
                detalle_recepcion_terramar=kwargs.pop(
                    'detalle_recepcion_terramar', None
                ),
            )

    def test_recepcion_guardia_empresa_1_y_2_usa_mismo_resumen_fisico(self):
        for empresa_id in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            with self.subTest(empresa_id=empresa_id):
                resumen = self._resumen(empresa_id)
                self.assertEqual(resumen, {
                    'citacion': 38817,
                    'tipo': 'RECEPCIÓN',
                    'nombre_conductor': 'VICTOR ALVARADO',
                    'rut_conductor': '13525911-K',
                    'telefono_conductor': '963050241',
                    'empresa_transporte': 'OCEAN TRUCKS',
                    'patente': 'VDDS10',
                    'producto': 'ACEITE DE CANOLA',
                })

    def test_despacho_muestra_producto_sap_del_flujo(self):
        resumen = self._resumen(
            views.ID_ACEITES_SBH,
            views.CIT_DESPACHO,
            camion=self._camion(CPA_CPRODUCTO_DECLARADO='Declaración antigua'),
            detalle_despacho={
                'sap_nombre_producto': 'ACEITE TERMINADO 900',
                'empresa_transporte': 'TRANSPORTES SUR',
            },
        )

        self.assertEqual(resumen['tipo'], 'DESPACHO')
        self.assertEqual(resumen['producto'], 'ACEITE TERMINADO 900')

    def test_datos_camion_patio_tienen_prioridad_sobre_planificacion(self):
        resumen = self._resumen(
            views.ID_TERRAMAR,
            valores_ingreso={
                'conductor': 'CONDUCTOR ANTIGUO',
                'celular_conductor': '111111111',
                'transportista': 'TRANSPORTISTA ANTIGUO',
                'patente': 'AAAA11',
            },
        )

        self.assertEqual(resumen['nombre_conductor'], 'VICTOR ALVARADO')
        self.assertEqual(resumen['telefono_conductor'], '963050241')
        self.assertEqual(resumen['empresa_transporte'], 'OCEAN TRUCKS')
        self.assertEqual(resumen['patente'], 'VDDS10')

    def test_modalidad_cliente_no_reemplaza_transportista_real(self):
        resumen = self._resumen(
            views.ID_ACEITES_SBH,
            views.CIT_DESPACHO,
            camion=self._camion(CPA_CTRANSPORTISTA_DECLARADO='CLIENTE'),
            valores_ingreso={'transportista': 'CLIENTE'},
            detalle_despacho={
                'empresa_transporte': 'OCEAN TRUCKS',
                'sap_nombre_producto': 'ACEITE DE CANOLA',
            },
        )

        self.assertEqual(resumen['empresa_transporte'], 'OCEAN TRUCKS')

    def test_valores_ausentes_se_presentan_sin_informacion(self):
        camion = self._camion(
            CPA_CNOMBRE_CONDUCTOR='',
            CPA_CRUT_CONDUCTOR=None,
            CPA_CTELEFONO_CONDUCTOR='',
            CPA_CTRANSPORTISTA_DECLARADO='',
            CPA_CPATENTE='',
            CPA_CPRODUCTO_DECLARADO='',
        )
        with patch.object(
            views, 'obtener_patente_operacional_vigente', return_value=''
        ):
            resumen = views.construir_resumen_guardia_revision(
                self._citacion(views.ID_TERRAMAR, views.CIT_RECEPCION),
                contexto_ingreso={'camion': camion},
            )

        for campo in (
            'nombre_conductor', 'rut_conductor', 'telefono_conductor',
            'empresa_transporte', 'patente', 'producto',
        ):
            self.assertEqual(resumen[campo], 'Sin información')


class PerfilRevisionGuardiaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.creador = get_user_model().objects.create_user('creador_perfiles_guardia')
        cls.guardia = get_user_model().objects.create_user('operador_patio_qa')
        cls.porteria = get_user_model().objects.create_user('operador_acceso_qa')
        cls.otro = get_user_model().objects.create_user('planificador_qa')
        for usuario, codigo in (
            (cls.guardia, 'GUARDIA'),
            (cls.porteria, 'GUARDIA_PORTERIA'),
            (cls.otro, 'PLAN'),
        ):
            perfil = PERFIL.objects.create(
                US_NID=cls.creador,
                PR_CCODIGO=codigo,
                PR_CNOMBRE=codigo.replace('_', ' '),
                PR_BHABILITADO=True,
            )
            PERFIL_USUARIO.objects.create(
                US_NID=usuario,
                PR_NID=perfil,
                PE_BHABILITADO=True,
            )

    def test_guardia_y_guardia_porteria_se_resuelven_por_perfil_no_username(self):
        self.assertTrue(views.usuario_usa_revision_guardia_resumida(self.guardia))
        self.assertTrue(views.usuario_usa_revision_guardia_resumida(self.porteria))
        self.assertFalse(views.usuario_usa_revision_guardia_resumida(self.otro))

    def test_guardia_porteria_con_perfil_formal_conserva_post_operacional(self):
        request = RequestFactory().post('/pla-citacion-enviar-guardia-porteria/38817/')
        request.user = self.porteria
        consulta = MagicMock()
        consulta.get.side_effect = views.CITACION.DoesNotExist
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views.CITACION.objects,
            'select_for_update',
            return_value=consulta,
        ):
            response = views.ENVIAR_GUARDIA_PORTERIA(request, 38817)

        self.assertEqual(response.status_code, 404, response.content)
        self.assertNotEqual(response.status_code, 403)


class PresentacionRevisionGuardiaTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ruta = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/PLANIFICACION/pla_listone.html'
        )
        cls.template = ruta.read_text(encoding='utf-8')

    def test_guardia_renderiza_solo_resumen_y_otro_perfil_conserva_detalle(self):
        bloque = self.template[
            self.template.index('const esVistaGuardia ='):
            self.template.index("$('#revision_asistente_contenido').html", self.template.index('const esVistaGuardia ='))
        ]
        self.assertIn('renderRevisionGuardiaResumen(response.resumen_guardia)', bloque)
        self.assertIn("renderRevisionSection('Datos planificación'", bloque)
        self.assertIn("renderRevisionSection('Datos SAP'", bloque)
        self.assertIn("renderRevisionSection('Datos operacionales'", bloque)
        self.assertIn('renderRevisionDocuments(', bloque)

    def test_css_esta_acotado_al_modal_y_es_responsive(self):
        inicio = self.template.index(
            '#ModalRevisionAsistente.revision-guardia-resumida .modal-dialog'
        )
        fin = self.template.index(
            '#ModalEstanqueCamion .sbh-lotes-table th',
            inicio,
        )
        css = self.template[inicio:fin]

        self.assertIn('max-width: 860px;', css)
        self.assertIn('grid-template-columns: repeat(3, minmax(0, 1fr));', css)
        self.assertIn('@media (max-width: 1199.98px)', css)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr));', css)
        self.assertIn('@media (max-width: 575.98px)', css)
        self.assertIn('grid-template-columns: 1fr;', css)
        self.assertIn(
            '#ModalRevisionAsistente.revision-guardia-resumida #revision_asistente_alert',
            css,
        )
        self.assertIn(
            '#ModalRevisionAsistente.revision-guardia-resumida .modal-footer .btn',
            css,
        )
        self.assertNotIn('#ModalRevisionAsistente .revision-guardia-', css)

    def test_accion_operacional_y_botones_se_mantienen(self):
        self.assertIn('onclick="enviarRevisionGuardiaPorteria()"', self.template)
        self.assertIn('/pla-citacion-enviar-guardia-porteria/', self.template)
        self.assertIn('Autorizar ingreso a planta', self.template)
        self.assertIn('data-dismiss="modal">Cerrar</button>', self.template)
        self.assertIn(
            '{% if request.user|es_guardia or request.user|es_guardia_porteria %}',
            self.template,
        )
