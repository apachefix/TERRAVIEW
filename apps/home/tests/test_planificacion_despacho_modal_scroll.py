from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class PlanificacionDespachoModalScrollTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        project_root = Path(settings.BASE_DIR).parent
        cls.form = (
            project_root
            / "apps/templates/home/PLANIFICACION/_etapa0_despacho_form.html"
        ).read_text(encoding="utf-8")
        cls.styles = (
            project_root / "apps/static/assets/css/etapa0-recepcion-modal.css"
        ).read_text(encoding="utf-8")
        cls.scripts = (
            project_root
            / "apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html"
        ).read_text(encoding="utf-8")
        cls.listone = (
            project_root / "apps/templates/home/PLANIFICACION/pla_listone.html"
        ).read_text(encoding="utf-8")

    def test_modal_reuses_shared_etapa0_scroll_layout(self):
        self.assertIn(
            'class="modal fade modal-despacho-etapa0 etapa0-modal" '
            'id="ModalCrearDespacho"',
            self.form,
        )
        self.assertIn("modal-dialog modal-dialog-scrollable modal-xl", self.form)
        self.assertIn('<form id="form_crear_despacho"', self.form)
        self.assertIn('<div class="modal-body">', self.form)
        self.assertIn('<div class="modal-footer modal-footer-custom">', self.form)
        self.assertLess(
            self.form.index('<div class="modal-body">'),
            self.form.index('<div class="modal-footer modal-footer-custom">'),
        )

    def test_existing_plan_dispatcher_opens_the_scrollable_modal(self):
        dispatcher_start = self.listone.index(
            "function abrirModalEtapa0Planificacion()"
        )
        dispatcher_end = self.listone.index(
            "function reabrirModalEtapa0Planificacion()", dispatcher_start
        )
        dispatcher = self.listone[dispatcher_start:dispatcher_end]
        self.assertIn("formulario_etapa0 == 'despacho_sbh'", dispatcher)
        self.assertIn("const modalId = 'ModalCrearDespacho';", dispatcher)
        self.assertIn("abrirModalDespacho();", dispatcher)
        self.assertIn(
            '<link rel="stylesheet" '
            'href="/static/assets/css/etapa0-recepcion-modal.css">',
            self.listone,
        )
        self.assertIn(
            ".select2-container--open {\n    z-index: 20001 !important;",
            self.listone,
        )

    def test_shared_layout_limits_viewport_and_scrolls_only_body(self):
        self.assertIn("max-height: calc(100dvh - 30px);", self.styles)
        self.assertIn(".etapa0-modal .modal-content > form {", self.styles)
        self.assertIn("flex-direction: column;", self.styles)
        self.assertIn("min-height: 0;", self.styles)
        self.assertIn(".etapa0-modal .modal-header,", self.styles)
        self.assertIn(".etapa0-modal .modal-footer {", self.styles)
        self.assertIn(".etapa0-modal .modal-body {", self.styles)
        self.assertIn("overflow-x: hidden;", self.styles)
        self.assertIn("overflow-y: auto !important;", self.styles)

    def test_cliente_and_acuerdo_sap_keep_modal_as_dropdown_parent(self):
        cliente_start = self.scripts.index("const despachoSelects = [")
        cliente_end = self.scripts.index("initDespachoTransporteSelect2();", cliente_start)
        cliente_config = self.scripts[cliente_start:cliente_end]
        self.assertIn("'#despacho_cliente'", cliente_config)
        self.assertIn("dropdownParent: $('#ModalCrearDespacho')", cliente_config)

        acuerdo_start = self.scripts.index("function configuracionSelectSapDespacho()")
        acuerdo_end = self.scripts.index("function ", acuerdo_start + 10)
        acuerdo_config = self.scripts[acuerdo_start:acuerdo_end]
        self.assertIn("dropdownParent: $('#ModalCrearDespacho')", acuerdo_config)

