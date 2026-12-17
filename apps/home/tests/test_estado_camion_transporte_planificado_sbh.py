"""Transporte planificado SBH: SQLite sintetico; sin SAP ni avisos reales."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CITACION, CITACION_DESPACHO_DETALLE, CITACION_DETALLE_OPERACIONAL,
    EMPRESA, NOTIFICACION, PERFIL, PERFIL_USUARIO, PLANIFICACION,
    SECUENCIA, SOCIONEGOCIO, USERS_EMPRESA,
)


class TransportePlanificadoDespachoSbhTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.empresa = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='SBH sintetica', EP_CRUT='2-9',
            EP_CBASEDATOS='synthetic', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        self.guardia = get_user_model().objects.create_user('guardia_transporte_sintetico')
        self.asistente = get_user_model().objects.create_user('asistente_despacho_sintetico')
        for user, code in ((self.guardia, 'GUARDIA'), (self.asistente, 'ASISTENTE_DESPACHO')):
            USERS_EMPRESA.objects.create(US_NID=user, EP_NID=self.empresa)
            perfil = PERFIL.objects.create(US_NID=user, PR_CCODIGO=code, PR_CNOMBRE=code)
            PERFIL_USUARIO.objects.create(US_NID=user, PR_NID=perfil)
        calendario = CALENDARIO.objects.create(
            EP_NID=self.empresa, US_NID=self.guardia,
            CA_NDIA=16, CA_NMES=12, CA_NANO=2026, CA_NCANTIDADCUPOS=10,
        )
        self.plan = PLANIFICACION.objects.create(
            EP_NID=self.empresa, US_NID=self.guardia, CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO', PL_NCANTIDADCUPOS=10,
        )
        secuencia = SECUENCIA.objects.create(
            EP_NID=self.empresa, US_NID=self.guardia, SE_CTIPO='DESPACHO',
            SE_CCODIGO='EST_SBH_CLIENTE', SE_CNOMBRE='Despacho desde Estanque SBH',
        )
        self.citacion = CITACION.objects.create(
            EP_NID=self.empresa, US_NID=self.guardia, PL_NID=self.plan,
            SC_NID=secuencia, CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO='Despacho Programado',
        )
        SOCIONEGOCIO.objects.create(
            EP_NID=self.empresa, SN_CTIPO='S', SN_CRAZONSOCIAL='Transporte sintetico',
            SN_BHABILITADO=True,
        )

    def preparar(self, citacion=None, planificacion=None, condicion='Terramar'):
        CITACION_DESPACHO_DETALLE.objects.update_or_create(
            CI_NID=self.citacion, defaults={
                'EP_NID': self.empresa, 'CDD_CTRANSPORTE_A_CARGO': citacion,
                'CDD_CCONDICION_ENTREGA': condicion, 'CDD_CPATENTE': 'SINT98',
                'CDD_CEMPRESA_TRANSPORTE': 'Transporte sintetico',
            },
        )
        CITACION_DETALLE_OPERACIONAL.objects.update_or_create(
            CI_NID=self.citacion,
            defaults={'EP_NID': self.empresa, 'CDO_CINF_24HRS': planificacion},
        )
        self.citacion.refresh_from_db()

    def request(self, url, data=None, post=False):
        data = {'_empresa_id': 2, **(data or {})}
        request = (self.factory.post if post else self.factory.get)(url, data)
        request.user = self.guardia
        request.session = {'empresa_id': 2}
        return request

    def buscar(self):
        # La busqueda por patente usa SQL PostgreSQL; el candidato es nuestro
        # fixture SQLite. El payload, sus lecturas y los endpoints son reales.
        with patch.object(views, 'buscar_despachos_sbh_cercanos_sin_ingreso', return_value=[self.citacion]):
            response = views.estado_camion_ajax(self.request('/estado-camion/', {'patente': 'SINT98'}))
        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertEqual(payload['tipo_resultado'], 'PLANIFICACION_ENCONTRADA')
        return payload['data']['candidatos'][0]

    def registrar(self):
        with patch.object(views, 'buscar_despachos_sbh_cercanos_sin_ingreso', return_value=[self.citacion]):
            return views.estado_camion_registrar_ingreso_despacho_sbh(self.request(
                '/estado-camion/registrar-ingreso-despacho-sbh/',
                {'patente': 'SINT98', 'citacion_id': self.citacion.pk,
                 # Una entrada del navegador no puede sustituir la fuente.
                 'transporte_a_cargo': 'CLIENTE'}, post=True,
            ))

    def comprobar_modal_en_navegador(self, candidato, esperado):
        if os.environ.get('TV_TEST_MODAL_CHROME') != '1':
            return
        source = (Path(__file__).resolve().parents[2] / 'templates/includes/navigation.html').read_text(encoding='utf-8')
        escape = source[source.index('function escapeHtmlEstadoCamion('):source.index('function formatearEstadoCamionTimer(')]
        render = source[source.index('function mostrarModalPlanificacionEstadoCamion('):source.index('function mostrarModalPatente(')]
        payload = {'tipo_resultado': 'PLANIFICACION_ENCONTRADA', 'titulo': 'Planificacion encontrada',
                   'candidatos': [candidato], 'patente': 'SINT98', 'puede_registrar_ingreso': True}
        # Renderer real de navigation.html, con SweetAlert capturado. No se
        # confirma el boton ni se realizan peticiones desde el navegador.
        harness = """<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'none'">
<h1 id="title"></h1><main id="modal"></main><script>
function $(value) { const el = document.createElement('div'); return {
    text: function(value) { el.textContent = value; return this; },
    html: function() { return el.innerHTML; }
}; }
const Swal = {fire: function(options) {
    document.getElementById('title').textContent = options.title;
    document.getElementById('modal').innerHTML = options.html;
    return Promise.resolve({isConfirmed: false});
}};
""" + escape + render + '\nmostrarModalEstadoCamion(' + json.dumps(payload) + ');</script>'
        with TemporaryDirectory(prefix='tv-modal-sbh-') as temporary:
            page = Path(temporary) / 'modal.html'
            page.write_text(harness, encoding='utf-8')
            result = subprocess.run([
                os.environ.get('TV_TEST_CHROME', r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                '--headless=new', '--disable-gpu', '--disable-background-networking',
                '--disable-component-update', '--disable-sync', '--disable-extensions',
                '--no-first-run', '--no-default-browser-check', '--host-resolver-rules=MAP * ~NOTFOUND',
                '--user-data-dir=' + str(Path(temporary) / 'profile'), '--dump-dom', page.as_uri(),
            ], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr[-1000:])
            dom = result.stdout.decode('utf-8', errors='replace')
        self.assertIn('Transporte a cargo: ' + esperado + ' | Producto:', dom)
        self.assertIn('Condicion entrega: ' + candidato['condicion_entrega'], dom)

    def comprobar_ingreso_y_derivacion(self, esperado):
        candidato = self.buscar()
        self.assertEqual(candidato['transporte_a_cargo'], esperado)
        self.assertEqual(candidato['planificacion_id'], self.plan.pk)
        self.comprobar_modal_en_navegador(candidato, esperado)
        response = self.registrar()
        self.assertEqual(response.status_code, 200, response.content)
        camion = CAMION_PATIO.objects.get(pk=json.loads(response.content)['camion_patio_id'])
        self.assertEqual(camion.transporte_a_cargo, candidato['transporte_a_cargo'])
        self.assertIsNone(camion.CI_NID_id)
        self.assertEqual(camion.trazabilidad_planificacion.CI_NID_id, self.citacion.pk)
        derivacion = views.CAMION_PATIO_DERIVAR(self.request(
            f'/camiones-patio/{camion.pk}/derivar/', post=True,
        ), camion.pk)
        self.assertEqual(derivacion.status_code, 200, derivacion.content)
        self.assertEqual(json.loads(derivacion.content)['responsable'], 'ASISTENTE_DESPACHO')
        aviso = NOTIFICACION.objects.get(USER_RECEIVER_ID=self.asistente)
        self.assertIn('SINT98', aviso.NOT_CCONTENIDO)
        camion.refresh_from_db()
        self.assertEqual(camion.transporte_a_cargo, esperado)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, 'Despacho Programado')
        self.assertFalse(self.citacion.CI_BARRIBADO)

    def test_guardado_copia_fuente_planificada_para_ambas_modalidades(self):
        for valor, esperado in [('Terramar', 'TERRAMAR'), ('Cliente', 'CLIENTE')]:
            with self.subTest(valor=valor):
                opuesta = 'Cliente' if esperado == 'TERRAMAR' else 'Terramar'
                self.preparar(planificacion=opuesta)
                # Cache anterior: el resolvedor debe consultar lo persistido.
                self.assertEqual(self.citacion.detalle_operacional.CDO_CINF_24HRS, opuesta)
                data = {'inf_24hrs': valor, 'condicion_entrega': opuesta}
                views.guardar_detalle_operacional_citacion(self.citacion, data, self.guardia)
                detalle = views.guardar_detalle_despacho_citacion(self.citacion, data, self.guardia)
                detalle.refresh_from_db()
                self.assertEqual(detalle.CDD_CTRANSPORTE_A_CARGO, esperado)
                self.assertNotEqual(detalle.CDD_CCONDICION_ENTREGA.upper(), esperado)

    def test_pendiente_vacia_recupera_terramar_y_registra_con_el_valor_del_modal(self):
        self.preparar(planificacion=' Terramar ', condicion='Cliente')
        self.comprobar_ingreso_y_derivacion('TERRAMAR')
        self.assertIsNone(CITACION_DESPACHO_DETALLE.objects.get(CI_NID=self.citacion).CDD_CTRANSPORTE_A_CARGO)

    def test_pendiente_vacia_recupera_cliente_y_registra_con_el_valor_del_modal(self):
        self.preparar(citacion='  ', planificacion='Cliente', condicion='Terramar')
        self.comprobar_ingreso_y_derivacion('CLIENTE')

    def test_citacion_terramar_valida_prevalece_sobre_planificacion_cliente(self):
        self.preparar(citacion='Terramar', planificacion='Cliente')
        self.comprobar_ingreso_y_derivacion('TERRAMAR')

    def test_citacion_cliente_valida_prevalece_sobre_planificacion_terramar(self):
        self.preparar(citacion='CLIENTE', planificacion='Terramar')
        self.comprobar_ingreso_y_derivacion('CLIENTE')

    def test_guardado_conserva_seleccion_valida_de_citacion(self):
        for actual, fuente in [('TERRAMAR', 'Cliente'), ('CLIENTE', 'Terramar')]:
            with self.subTest(actual=actual):
                self.preparar(citacion=actual, planificacion=fuente)
                detalle = views.guardar_detalle_despacho_citacion(self.citacion, {}, self.guardia)
                detalle.refresh_from_db()
                self.assertEqual(detalle.CDD_CTRANSPORTE_A_CARGO, actual)

    def test_sin_modalidad_en_ambas_fuentes_rechaza_aunque_exista_condicion_entrega(self):
        for valor in [None, '', '   ', 'OTRO']:
            with self.subTest(valor=valor):
                self.preparar(citacion=valor, planificacion=valor, condicion='Terramar')
                self.assertEqual(self.buscar()['transporte_a_cargo'], '')
                response = self.registrar()
                self.assertEqual(response.status_code, 409, response.content)
                self.assertEqual(json.loads(response.content)['code'], 'MODALIDAD_TRANSPORTE_INVALIDA')
                self.assertFalse(CAMION_PATIO.objects.exists())
                self.assertFalse(CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.exists())
                self.assertFalse(NOTIFICACION.objects.exists())

    def test_sin_detalle_planificado_no_infiere_desde_condicion_entrega(self):
        self.preparar(condicion='Cliente')
        CITACION_DETALLE_OPERACIONAL.objects.filter(CI_NID=self.citacion).delete()
        self.citacion.refresh_from_db()
        self.assertEqual(self.buscar()['transporte_a_cargo'], '')
        self.assertEqual(self.registrar().status_code, 409)
