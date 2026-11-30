from pathlib import Path
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.home import views
from apps.home.models import CAMION_PATIO, CAMION_PATIO_NO_PLANIFICADO, EMPRESA


TEMPLATE_PATH = Path('apps/templates/home/PLANIFICACION/pla_listone.html')
DATATABLE_PATH = Path('apps/static/assets/js/pages/data-export-custom.js')


class CamionesPatioElegiblesPlanificacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user('guardia_acciones_sbh')
        cls.empresa_sbh = EMPRESA.objects.create(
            id=2,
            EP_CRAZONSOCIAL='ACEITES SBH',
            EP_CRUT='99-9',
            EP_CBASEDATOS='TEST_SBH',
            EP_CUSUARIOSBD='test',
            EP_CPORT='0',
        )
        cls.empresa_terramar = EMPRESA.objects.create(
            id=1,
            EP_CRAZONSOCIAL='TERRAMAR',
            EP_CRUT='88-8',
            EP_CBASEDATOS='TEST_TERRAMAR',
            EP_CUSUARIOSBD='test',
            EP_CPORT='0',
        )
        cls.citacion_sbh = SimpleNamespace(
            id=38794,
            EP_NID_id=2,
            PL_NID_id=1309,
            CI_CTIPO=views.CIT_DESPACHO,
        )

    @classmethod
    def crear_camion(cls, *, patente, estado=None, empresa=None):
        return CAMION_PATIO.objects.create(
            EP_NID=empresa or cls.empresa_sbh,
            CPA_CPATENTE=patente,
            CPA_CNOMBRE_CONDUCTOR='CONDUCTOR PRUEBA',
            CPA_CTIPO_DOCUMENTO=CAMION_PATIO.TIPO_DOCUMENTO_GUIA_DESPACHO,
            CPA_CESTADO=estado or CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            US_GUARDIA_ID=cls.usuario,
        )

    def elegibles(self):
        return views.camiones_patio_elegibles_para_citacion(
            self.citacion_sbh,
            es_asistente_despacho=False,
        )

    def test_sin_camiones_pendientes_no_hay_candidatos(self):
        self.crear_camion(
            patente='SVZS76',
            estado=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        self.assertEqual(self.elegibles(), [])

    def test_camion_pendiente_de_empresa_correcta_es_candidato(self):
        pendiente = self.crear_camion(patente='PEND01')
        self.assertEqual([camion.id for camion in self.elegibles()], [pendiente.id])

    def test_camiones_asociados_y_de_otra_empresa_no_son_candidatos(self):
        self.crear_camion(
            patente='RVTZ27',
            estado=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        self.crear_camion(patente='OTRA01', empresa=self.empresa_terramar)
        self.assertEqual(self.elegibles(), [])

    def test_solicitud_no_planificada_pendiente_no_es_candidata(self):
        camion = self.crear_camion(patente='NOPLAN1')
        CAMION_PATIO_NO_PLANIFICADO.objects.create(
            CPA_NID=camion,
            EP_NID=self.empresa_sbh,
            US_SOLICITA_ID=self.usuario,
            CPNP_CESTADO=CAMION_PATIO_NO_PLANIFICADO.ESTADO_PENDIENTE,
        )
        self.assertEqual(self.elegibles(), [])

    def test_misma_patente_se_evalua_por_registro_individual(self):
        asociado = self.crear_camion(
            patente='DUPL01',
            estado=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        )
        pendiente = self.crear_camion(patente='DUPL01')

        ids = [camion.id for camion in self.elegibles()]

        self.assertIn(pendiente.id, ids)
        self.assertNotIn(asociado.id, ids)


class AccionesDespachoSbhTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = TEMPLATE_PATH.read_text(encoding='utf-8')
        cls.despachos = cls.source.split('{% for object in despachos %}', 1)[1].split(
            '{% for object in recepciones %}', 1
        )[0]

    def test_asociar_depende_de_candidato_real_y_no_de_object_46(self):
        self.assertIn('object.53.mostrar_asociar_camion_patio', self.despachos)
        self.assertNotIn('object.54.', self.despachos)
        self.assertNotIn('request.user.is_superuser and object.46', self.despachos)

    def test_asociar_es_accion_primaria_visible_y_no_un_icono_ambiguo(self):
        self.assertIn('class="btn btn-info btn-sm citacion-actions-primary', self.despachos)
        self.assertIn('Asociar cami', self.despachos)
        self.assertIn(
            'aria-label="Asociar camión en patio con la citación {{ object.0 }}"',
            self.despachos,
        )

    def test_ojo_es_boton_independiente_con_citacion_id(self):
        self.assertIn('{% if puede_ver_detalle_citacion %}', self.despachos)
        self.assertIn('class="btn btn-outline-secondary btn-sm citacion-actions-secondary js-citacion-summary"', self.despachos)
        self.assertIn('data-citacion-id="{{ object.0 }}"', self.despachos)
        self.assertIn('onclick="openCitationSummaryModal({{ object.0 }})"', self.despachos)
        self.assertNotIn('<a class="pulse-button" href="#" onclick="openCitationSummaryModal', self.despachos)

    def test_detalle_usa_get_y_empresa_activa_sin_mutar(self):
        funcion = self.source.split('function openCitationSummaryModal', 1)[1].split(
            "$(document).on('click', '#citationSummaryModal", 1
        )[0]
        self.assertIn("type: 'GET'", funcion)
        self.assertIn('data: { _empresa_id: empresaIdActiva() }', funcion)
        self.assertNotIn("type: 'POST'", funcion)

    def test_asociar_editar_y_eliminar_conservan_handlers(self):
        self.assertIn('openAsociarCamionPatioModal({{ object.0 }})', self.despachos)
        self.assertIn('openEditModal({{ object.0 }})', self.despachos)
        self.assertIn("{% url 'cit_delete' object.0 %}", self.despachos)
        self.assertIn('title="Ver detalle"', self.despachos)
        self.assertIn('title="Editar"', self.despachos)
        self.assertIn('title="Eliminar"', self.despachos)

    def test_css_esta_limitado_a_tabla_despacho_sbh(self):
        self.assertIn('despacho-sbh-citations', self.source)
        self.assertIn('.despacho-sbh-citations .citacion-actions-primary', self.source)
        self.assertIn('.despacho-sbh-citations .citacion-actions-secondary', self.source)
        self.assertIn('width: 148px;', self.source)
        self.assertNotIn('\n    .btn {', self.source)

    def test_columna_acciones_configura_ancho_real_en_datatables(self):
        datatable_source = DATATABLE_PATH.read_text(encoding='utf-8')
        self.assertIn('<th class="citacion-actions-column">ACCIONES</th>', self.source)
        self.assertIn('<td class="citacion-actions-column">', self.despachos)
        self.assertIn('.despacho-sbh-citations th.citacion-actions-column', self.source)
        self.assertIn("hasClass('despacho-sbh-citations')", datatable_source)
        self.assertIn("targets: 0", datatable_source)
        self.assertIn("width: '220px'", datatable_source)

    def test_tarjeta_asociada_muestra_patente_usuario_y_fecha_correctos(self):
        self.assertIn('<strong>Patente patio:</strong> {{ object.48', self.despachos)
        self.assertIn("{% if object.50 %}{{ object.50|date:'d/m/Y H:i' }}", self.despachos)
        self.assertIn('<strong>Usuario:</strong> {% if object.49 %}{{ object.49 }}', self.despachos)
        self.assertNotIn('<strong>Patente patio:</strong> {{ object.49', self.despachos)
        self.assertNotIn('<strong>Usuario:</strong> {% if object.50 %}', self.despachos)

    def test_modal_y_endpoint_de_resumen_se_conservan(self):
        self.assertIn('id="citationSummaryModal"', self.source)
        self.assertIn('url: `/pla-citacion-resumen/${citacionId}/`', self.source)

