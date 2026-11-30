from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.test import SimpleTestCase


class NavigationEmpresaUrlTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = Path(
            'apps/templates/includes/navigation.html'
        ).read_text(encoding='utf-8')

    def setUp(self):
        self.assertIn(
            'if (!url.searchParams.has(EMPRESA_PARAM))',
            self.template,
        )
        self.assertIn(
            'if (!empresaId || ajaxTieneEmpresaExplicita(options))',
            self.template,
        )

    @staticmethod
    def aplicar_regla(url_original, empresa_ventana):
        partes = urlsplit(url_original)
        parametros = parse_qsl(partes.query, keep_blank_values=True)
        if '_empresa_id' not in {nombre for nombre, _ in parametros}:
            parametros.append(('_empresa_id', empresa_ventana))
        return urlunsplit((
            partes.scheme,
            partes.netloc,
            partes.path,
            urlencode(parametros),
            partes.fragment,
        ))

    def test_enlace_empresa_1_con_session_empresa_2_conserva_empresa_1(self):
        url = '/camiones-patio/?_empresa_id=1&camion_patio=159'

        self.assertEqual(self.aplicar_regla(url, '2'), url)

    def test_enlace_empresa_2_con_session_empresa_1_conserva_empresa_2(self):
        url = '/otra-vista/?_empresa_id=2'

        self.assertEqual(self.aplicar_regla(url, '1'), url)

    def test_enlace_sin_empresa_agrega_empresa_activa(self):
        self.assertEqual(
            self.aplicar_regla('/otra-vista/', '2'),
            '/otra-vista/?_empresa_id=2',
        )

    def test_notificacion_camion_patio_conserva_empresa_original(self):
        url = '/camiones-patio/?_empresa_id=1&camion_patio=159'

        self.assertEqual(self.aplicar_regla(url, '2'), url)

    def test_navegacion_normal_conserva_filtros_y_agrega_empresa(self):
        self.assertEqual(
            self.aplicar_regla('/otra-vista/?estado=pendiente#detalle', '2'),
            '/otra-vista/?estado=pendiente&_empresa_id=2#detalle',
        )

