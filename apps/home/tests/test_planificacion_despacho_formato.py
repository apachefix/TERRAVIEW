from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class PlanificacionDespachoFormatoTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        project_root = Path(settings.BASE_DIR).parent
        templates = project_root / "apps/templates/home/PLANIFICACION"
        cls.form = (templates / "_etapa0_despacho_form.html").read_text(
            encoding="utf-8"
        )
        cls.scripts = (templates / "_etapa0_recepcion_scripts.html").read_text(
            encoding="utf-8"
        )
        cls.addone = (templates / "pla_addone.html").read_text(encoding="utf-8")
        cls.listone = (templates / "pla_listone.html").read_text(encoding="utf-8")

    def test_etapa0_y_agregar_citaciones_comparten_formato_habilitado(self):
        select_start = self.form.index('id="despacho_formato"')
        select_end = self.form.index(">", select_start)
        select = self.form[select_start:select_end]

        self.assertNotIn("disabled", select)
        self.assertIn("required", select)
        self.assertIn(
            '{% include "home/PLANIFICACION/_etapa0_despacho_form.html" %}',
            self.addone,
        )
        self.assertIn(
            '{% include "home/PLANIFICACION/_etapa0_despacho_form.html" '
            'with secuencias=secuencias_etapa0 '
            'tipo_planificacion=planificacion.PL_CTIPOCUPO %}',
            self.listone,
        )

    def test_formato_conserva_catalogo_actual(self):
        opciones = ["Cisterna", "Contenedor", "Isotank", "IBC"]
        for opcion in opciones:
            self.assertIn(
                f'<option value="{opcion}">{opcion}</option>',
                self.form,
            )
        self.assertIn(
            "const FORMATOS_DESPACHO_PERMITIDOS = "
            "['Cisterna', 'Contenedor', 'Isotank', 'IBC'];",
            self.scripts,
        )

    def test_recalculo_por_contrato_no_bloquea_ni_borra_formato(self):
        start = self.scripts.index("function recalcularResumenDespachoSbh()")
        end = self.scripts.index("function formatearValorTarifaSbh", start)
        recalculo = self.scripts[start:end]

        self.assertNotIn("formato.prop('disabled'", recalculo)
        self.assertNotIn("formato.val('')", recalculo)
        self.assertIn("const capacidad = capacidadDespachoSbh();", recalculo)

        confirmar_start = self.scripts.index("function confirmarAsignacionSap(")
        confirmar_end = self.scripts.index("function reiniciarBloqueAsignacionSap", confirmar_start)
        self.assertIn(
            "recalcularResumenDespachoSbh();",
            self.scripts[confirmar_start:confirmar_end],
        )

    def test_cambio_direccion_no_bloquea_formato(self):
        start = self.scripts.index("$('#despacho_direccion_sap').on('change'")
        end = self.scripts.index("recalcularResumenDespachoSbh();", start) + len(
            "recalcularResumenDespachoSbh();"
        )
        direccion = self.scripts[start:end]

        self.assertNotIn("despacho_formato", direccion)
        self.assertNotIn("prop('disabled'", direccion)

