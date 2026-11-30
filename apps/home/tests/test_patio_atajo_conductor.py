from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase

from apps.home import views


class AtajoConductorPatioTests(SimpleTestCase):
    def test_enlace_utiliza_empresa_activa(self):
        contenido = Path('apps/templates/home/CAMION_PATIO/registrar.html').read_text(encoding='utf-8')
        inicio = contenido.index('<a id="patio_registrar_conductor"')
        fin = contenido.index('</a>', inicio) + len('</a>')
        enlace = Template(contenido[inicio:fin])
        for empresa in (1, 2):
            with self.subTest(empresa=empresa):
                html = enlace.render(Context({'empresa_activa_id': empresa}))
                self.assertIn(f'href="/con_addone/?_empresa_id={empresa}"', html)
                self.assertIn('d-none', html)

    def test_visibilidad_depende_de_transporte_y_seleccion_manual(self):
        contenido = Path('apps/templates/home/CAMION_PATIO/registrar.html').read_text(encoding='utf-8')
        self.assertIn("$('#patio_registrar_conductor').toggleClass('d-none', !(terramar && manual));", contenido)
        self.assertIn("const manual = terramar && $('#patio_conductor_manual_check').is(':checked');", contenido)
        self.assertIn('const mostrarManual = !terramar || manualRecepcionTerramar;', contenido)
        self.assertIn("$('#patio_conductor_pendiente_aviso').toggleClass('d-none', !(terramar && manual && !manualRecepcionTerramar));", contenido)

    def test_alta_sin_permiso_redirige(self):
        request = RequestFactory().get('/con_addone/', {'_empresa_id': 1})
        request.user = SimpleNamespace(is_superuser=False, id=42)
        request.session = {}
        request._messages = FallbackStorage(request)
        with patch.object(views, 'validar_perfiles_activos', return_value=False), patch.object(
            views, '_asistente_recepcion_puede_control_flota', return_value=False
        ):
            response = views.CONDUCTOR_ADDONE(request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')
