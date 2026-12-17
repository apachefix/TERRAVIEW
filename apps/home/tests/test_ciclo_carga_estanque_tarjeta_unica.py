"""Render completo y avance de Despacho Estanque SBH con datos sinteticos."""
from html.parser import HTMLParser
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.tests.test_carga_por_estanque_sbh import CargaEstanqueFixture


class Elementos(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.items = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.items.append((tag, dict(attrs)))

    def con_clase(self, clase):
        return [(tag, attrs) for tag, attrs in self.items if clase in attrs.get('class', '').split()]


class TarjetaUnicaEstanqueSbhTests(CargaEstanqueFixture, TestCase):
    def setUp(self):
        self.preparar_carga()
        self.acuerdo.numero_acuerdo = '412'
        self.acuerdo.save(update_fields=['numero_acuerdo'])

    def render_ciclo(self, puede=True):
        request = RequestFactory().get('/')
        request.user = self.usuario
        request.session = {'empresa_id': self.citacion.EP_NID_id}
        paso = {
            'nombre': views.PASO_CICLO_DESCARGA, 'orden': 3, 'activo': True,
            'puede_editar': puede, 'estado': 'EN PROCESO',
            'requiere_ciclo_descarga': True, 'es_ciclo_carga_despacho': True,
            'es_inspeccion_estanque_sbh': views.aplica_inspeccion_inicio_carga(self.citacion),
            'ciclo_carga_despacho': self.payload(),
            'resumen_carga_operacional': views._resumen_carga_operacional_despacho(self.citacion),
        }
        return render_to_string('home/CITACION/operacion_planta.html', {
            'citacion': self.citacion, 'pasos': [paso], 'patente': 'SINT55',
            'nombre_flujo': self.citacion.SC_NID.SE_CNOMBRE,
        }, request=request)

    def siguiente(self, html):
        return next(attrs for _, attrs in Elementos(html).con_clase('btn-guardar-operacion')
                    if attrs.get('data-paso') == views.PASO_CICLO_DESCARGA)

    def test_estanque_real_renderiza_solo_carga_y_conserva_resumen_y_controles(self):
        self.estanque('TK05')
        # El alcance depende de EST_SBH_CLIENTE, no del nombre presentado.
        self.citacion.SC_NID.SE_CNOMBRE = 'Etiqueta visual alternativa'
        html = self.render_ciclo()
        cards = Elementos(html).con_clase('op-dispatch-process-card')
        self.assertEqual([(a.get('data-proceso'), a.get('data-warehouse')) for _, a in cards], [('carga', 'TK05')])
        self.assertIn('CARGA DESDE TK05', html)
        self.assertIn('Resumen de carga operacional', html)
        self.assertIn('Acuerdo SAP 412', html)
        self.assertEqual(len(Elementos(html).con_clase('despacho-punto-carga')), 1)
        self.assertEqual(len(Elementos(html).con_clase('btn-iniciar-proceso-despacho')), 1)
        self.assertIn('Enviar siguiente etapa', html)
        self.assertIn('disabled', self.siguiente(html))

    def test_titulo_toma_el_tk_del_acuerdo_sin_fijar_tk05(self):
        self.estanque('TKMX01')
        html = self.render_ciclo()
        self.assertIn('CARGA DESDE TKMX01', html)
        self.assertNotIn('CARGA DESDE TK05', html)
        self.assertEqual(len(Elementos(html).con_clase('op-dispatch-process-card')), 1)

    def test_avanza_con_carga_finalizada_sin_finalizar_procesos_genericos(self):
        self.estanque('TK05')
        self.assertEqual(self.avanzar().status_code, 409)
        for key in ('trasvasije', 'patio_linea_ferrea'):
            response = self.request(views.ajax_operacion_planta_iniciar_ciclo_descarga, proceso=key)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.iniciar('TK05', 'L2').status_code, 200)
        html = self.render_ciclo()
        self.assertEqual(len(Elementos(html).con_clase('btn-finalizar-proceso-despacho')), 1)
        self.assertIn('Finalizar carga de TK05', html)
        self.assertIn('disabled', self.siguiente(html))
        self.assertEqual(self.finalizar('TK05').status_code, 200)
        payload = self.payload()
        self.assertTrue(payload['finalizada'])
        self.assertTrue(all(not p['finalizado'] for p in payload['procesos']))
        html = self.render_ciclo()
        self.assertNotIn('disabled', self.siguiente(html))
        self.assertEqual(len(Elementos(html).con_clase('op-dispatch-process-card')), 1)
        response = self.avanzar()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Pesaje Salida')

    def test_genericos_finalizados_no_sustituyen_la_carga_del_estanque(self):
        self.estanque('TK05')
        for key in ('trasvasije', 'patio_linea_ferrea'):
            self.assertEqual(self.request(views.ajax_operacion_planta_iniciar_ciclo_descarga, proceso=key).status_code, 200)
            self.assertEqual(self.request(views.ajax_operacion_planta_finalizar_proceso_despacho, proceso=key).status_code, 200)
        self.assertFalse(self.payload()['finalizada'])
        self.assertIn('disabled', self.siguiente(self.render_ciclo()))
        self.assertEqual(self.avanzar().status_code, 409)

    def test_otros_codigos_y_empresas_conservan_tarjetas_aunque_el_nombre_coincida(self):
        for empresa, codigo in ((2, 'TRASVASIJE_CLIENTE'), (2, 'BODEGA_PATIO_CLIENTE'), (1, 'EST_SBH_CLIENTE')):
            with self.subTest(empresa=empresa, codigo=codigo):
                self.citacion.refresh_from_db()
                self.citacion.EP_NID_id = empresa
                self.citacion.SC_NID.SE_CCODIGO = codigo
                self.citacion.SC_NID.SE_CNOMBRE = 'Despacho desde Estanque SBH'
                self.assertFalse(views.aplica_inspeccion_inicio_carga(self.citacion))
                keys = [a.get('data-proceso') for _, a in Elementos(self.render_ciclo()).con_clase('op-dispatch-process-card')]
                self.assertIn('trasvasije', keys)
                self.assertIn('patio_linea_ferrea', keys)

    def test_modo_lectura_conserva_carga_sin_botones_de_accion(self):
        self.estanque('TK05')
        html = self.render_ciclo(puede=False)
        self.assertEqual(len(Elementos(html).con_clase('op-dispatch-process-card')), 1)
        self.assertFalse(Elementos(html).con_clase('btn-iniciar-proceso-despacho'))
        self.assertFalse(Elementos(html).con_clase('btn-finalizar-proceso-despacho'))
