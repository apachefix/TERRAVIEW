import re
from pathlib import Path

from django.template import Context, Template
from django.test import SimpleTestCase, override_settings


class ReemplazoTicketEntradaRenderTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        plantilla = (
            Path(__file__).resolve().parents[2]
            / 'templates' / 'home' / 'CITACION' / 'operacion_planta.html'
        ).read_text(encoding='utf-8')
        cls.plantilla = plantilla
        inicio = plantilla.index('<div class="operacion-ticket-actions">')
        fin = plantilla.index('<div class="operacion-ticket-info', inicio)
        cls.acciones = Template(plantilla[inicio:fin])

    def _boton(self, ticket=None, puede_editar=True, activo=True, tipo='ENT', datos_panel=True):
        html = self.acciones.render(Context({
            'paso': {
                'tipo_ticket_pesaje': tipo, 'nombre': 'Pesaje Entrada' if tipo == 'ENT' else 'Pesaje Salida',
                'ticket_pesaje': ticket, 'activo': activo,
                'puede_editar': puede_editar, 'puede_obtener_ticket_pesaje': puede_editar,
            },
            'datos_sistema_pesaje': [{'label': 'Cliente', 'value': 'Cliente'}] if datos_panel else [],
            'citacion': {'id': 38764},
            'empresa_activa_id': 2,
        }))
        coincidencia = re.search(r'<button[^>]*btn-reemplazar-ticket-entrada[^>]*>', html, re.S)
        return coincidencia.group(0) if coincidencia else ''

    def test_sin_ticket_el_boton_existe_oculto(self):
        boton = self._boton()
        self.assertIn('d-none', boton)
        self.assertIn('data-dato-id=""', boton)

    def test_con_ticket_persistido_el_boton_es_visible_y_tiene_id(self):
        boton = self._boton({'dato_id': 275966})
        self.assertTrue(boton)
        self.assertNotIn('d-none', boton)
        self.assertIn('data-dato-id="275966"', boton)

    def test_sin_permiso_o_etapa_inactiva_no_se_renderiza(self):
        self.assertEqual(self._boton(puede_editar=False), '')
        self.assertEqual(self._boton(activo=False), '')

    def test_salida_no_muestra_reemplazo_y_entrada_no_depende_del_panel(self):
        self.assertEqual(self._boton({'dato_id': 1}, tipo='SAL'), '')
        self.assertTrue(self._boton({'dato_id': 1}, datos_panel=False))

    @override_settings(QA_PESAJE=False)
    def test_entrada_y_salida_muestran_reemplazar_y_eliminar_con_permiso(self):
        for tipo in ('ENT', 'SAL'):
            with self.subTest(tipo=tipo):
                html = self.acciones.render(Context({
                    'paso': {
                        'tipo_ticket_pesaje': tipo,
                        'nombre': 'Pesaje Entrada' if tipo == 'ENT' else 'Pesaje Salida',
                        'ticket_pesaje': {'dato_id': 27},
                        'activo': True,
                        'puede_editar': True,
                    },
                    'qa_habilitado': False,
                    'citacion': {'id': 38764},
                    'empresa_activa_id': 1,
                }))
                sufijo = 'entrada' if tipo == 'ENT' else 'salida'
                for accion in ('reemplazar', 'eliminar'):
                    self.assertIsNotNone(re.search(
                        rf'<button[^>]*btn-{accion}-ticket-{sufijo}[^>]*data-dato-id="27"',
                        html, re.S,
                    ))

    @override_settings(QA_PESAJE=False)
    def test_sin_permiso_no_hay_acciones_de_tickets(self):
        for tipo in ('ENT', 'SAL'):
            with self.subTest(tipo=tipo):
                html = self.acciones.render(Context({
                    'paso': {
                        'tipo_ticket_pesaje': tipo,
                        'ticket_pesaje': {'dato_id': 27},
                        'activo': True,
                        'puede_editar': False,
                    },
                    'qa_habilitado': False,
                }))
                self.assertNotIn('btn-reemplazar-ticket-', html)
                self.assertNotIn('btn-eliminar-ticket-', html)

    def test_obtener_muestra_reemplazo_y_oculta_obtener_sin_recargar(self):
        self.assertIn(
            'mostrarReemplazoTicketEntrada(ticketBox, response)',
            self.plantilla,
        )
        self.assertIn('mostrarReemplazoTicketSalida(ticketBox, response)', self.plantilla)
        self.assertIn(
            "boton.prop('disabled', false).html(textoOriginal).addClass('d-none');",
            self.plantilla,
        )
        self.assertIn(
            "reemplazar.attr('data-dato-id', datoId).toggleClass('d-none', !datoId);",
            self.plantilla,
        )
