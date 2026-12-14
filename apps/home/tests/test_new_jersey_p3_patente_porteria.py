"""Patente confirmada P3 en fila, modal y avisos ya pendientes."""
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.home import views
from apps.home.models import CAMION, CAMION_PATIO, CAMPO, CITACION, DATO_OPERACION, ETAPA_LOG, NOTIFICACION, SYSLOGGER
from apps.home.tests import test_new_jersey_p3_ingreso_guardia as fixture


class PatentePorteriaP3Tests(TestCase):
    setUpTestData = classmethod(fixture.CircuitoIngresoP3Tests.setUpTestData.__func__)
    _crear_operacion_lista_p3 = fixture.CircuitoIngresoP3Tests._crear_operacion_lista_p3
    _iniciar = fixture.CircuitoIngresoP3Tests._iniciar
    usuario_con_perfil = fixture.CircuitoIngresoP3Tests.usuario_con_perfil
    activar = fixture.CircuitoIngresoP3Tests.activar
    confirmar = fixture.CircuitoIngresoP3Tests.confirmar
    derivar = fixture.CircuitoIngresoP3Tests.derivar
    avisos = fixture.CircuitoIngresoP3Tests.avisos
    assert_pesaje_bloqueado = fixture.CircuitoIngresoP3Tests.assert_pesaje_bloqueado

    def setUp(self):
        fixture.CircuitoIngresoP3Tests.setUp(self)
        self.assertEqual(self.confirmar().status_code, 302)
        self.assertEqual(self.derivar(self.guardia).status_code, 200)
        self.camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        self.aviso = self.avisos().get(USER_RECEIVER_ID=self.porteria)
        self.assertIn(self.camion.CPA_CPATENTE, self.aviso.NOT_CCONTENIDO)
        # Simula el aviso guardado antes de la corrección; conserva ID y estado.
        self.aviso.NOT_CCONTENIDO = views.contenido_notificacion_ingreso_planta(
            self.citacion, 'Sin información', autorizar_ingreso=True,
        )
        self.aviso.save(update_fields=['NOT_CCONTENIDO'])
        self.activar(self.porteria)

    def filas_guardadas(self, usuario_id, empresa_id):
        return [tuple(fila) + ('Emisor de prueba', '2026-12-14 14:00') for fila in
                NOTIFICACION.objects.filter(
                    USER_RECEIVER_ID_id=usuario_id, EP_NID_id=empresa_id, NOT_BREAD=False,
                ).values_list('id', 'NOT_CCONTENIDO', 'NOT_CURL')]

    def consultar_aviso(self):
        # Sustituye solo el SQL específico de PostgreSQL; los avisos son reales en SQLite.
        with patch.object(views, 'get_notificaciones', side_effect=self.filas_guardadas):
            response = self.client.get(reverse('check_notifications'), {'_empresa_id': 2})
        self.assertEqual(response.status_code, 200)
        return next(fila for fila in response.json()['notificaciones'] if fila[0] == self.aviso.id)

    def estado_persistido(self):
        return (
            list(CITACION.objects.filter(pk=self.citacion.pk).values()),
            list(CAMION_PATIO.objects.filter(CI_NID=self.citacion).values()),
            list(ETAPA_LOG.objects.filter(CI_NID=self.citacion).values()),
            list(SYSLOGGER.objects.filter(LOG_CADD1=str(self.citacion.id)).exclude(LOG_COPERACION='REV_AR_OPEN').values()),
            list(self.avisos().order_by('pk').values()),
        )

    def test_aviso_existente_fila_y_modal_coinciden_sin_avanzar_ni_reescribir_aviso(self):
        antes = self.estado_persistido()
        for _ in range(2):
            aviso = self.consultar_aviso()
            self.assertIn(f'patente {self.camion.CPA_CPATENTE} debe ingresar', aviso[1])
            self.assertEqual(aviso[2], self.aviso.NOT_CURL)
        fila = self.client.get(reverse('pla_listone', args=[self.citacion.PL_NID_id]), {'citacion': self.citacion.id})
        self.assertEqual(fila.status_code, 200)
        datos = next(fila for fila in fila.context['recepciones'] if fila[0] == self.citacion.id)
        self.assertEqual(datos[8], self.camion.CPA_CPATENTE)
        html = fila.content.decode('utf-8')
        inicio = html.index(f'citacion-row-{self.citacion.id}')
        self.assertIn(self.camion.CPA_CPATENTE, html[inicio:html.index('</tr>', inicio)])
        modal = self.client.get(reverse('pla_citacion_revision_asistente', args=[self.citacion.id]))
        self.assertEqual(modal.json()['resumen_guardia']['patente'], self.camion.CPA_CPATENTE)
        self.assertEqual(self.estado_persistido(), antes)
        self.assert_pesaje_bloqueado()

    def test_no_hereda_p1_p2_ni_el_camion_sugerido(self):
        camion_legacy = CAMION.objects.create(EP_NID=self.empresa, CAM_CPATENTE='ANTIGUA11')
        self.citacion.CA_NID = camion_legacy
        self.citacion.save(update_fields=['CA_NID'])
        campo = CAMPO.objects.create(EP_NID=self.empresa, CA_CTIPO='TEXTO', CA_CCODIGO='ING_PATENTE', CA_CETIQUETA='Patente')
        DATO_OPERACION.objects.create(
            US_NID=self.ar, EP_NID=self.empresa, CI_NID=self.citacion,
            SC_NID=self.citacion.SC_NID, ET_NID=self.etapa_p3, CAMP_NID=campo, DO_CVALOR='ANTIGUA22',
        )
        self.assertEqual(views.obtener_valores_ingreso_camion(self.citacion)['patente'], self.camion.CPA_CPATENTE)
        self.camion.CI_NID = self.p1
        self.camion.save(update_fields=['CI_NID'])
        for fuente in (
            views.obtener_patente_operacional_vigente(self.citacion),
            views.obtener_valores_ingreso_camion(self.citacion)['patente'],
            views._datos_fila_planificacion_citacion(
                self.citacion, None, {'patente': 'ANTIGUA22'}, camion_patio_sugerido=self.camion,
            )['patente'],
        ):
            self.assertEqual(fuente, '')
        modal = views.construir_resumen_guardia_revision(
            self.citacion, contexto_ingreso={'camion': self.camion}, valores_ingreso={'patente': 'ANTIGUA22'},
        )
        self.assertEqual(modal['patente'], 'Sin información')
        self.assertIn('patente Sin información debe ingresar', self.consultar_aviso()[1])

    def test_camion_de_otra_empresa_no_es_fuente_confirmada(self):
        self.camion.EP_NID = self.empresa_catalogo
        self.camion.save(update_fields=['EP_NID'])
        self.assertEqual(views.obtener_patente_operacional_vigente(self.citacion), '')
        self.assertIn('patente Sin información debe ingresar', self.consultar_aviso()[1])

    def test_no_reescribe_presentacion_de_otros_flujos_o_referencias_ambiguas(self):
        base = list(self.filas_guardadas(self.porteria.id, 2)[0])
        for url in (
            f'/pla_listone/{self.citacion.PL_NID_id}?citacion={self.p1.id}',
            f'/pla_listone/{self.citacion.PL_NID_id + 1}?citacion={self.citacion.id}',
            f'/pla_listone/{self.citacion.PL_NID_id}?citacion={self.citacion.id}&citacion={self.p1.id}',
            f'https://example.invalid/pla_listone/{self.citacion.PL_NID_id}?citacion={self.citacion.id}',
            f'/pla_listone/{self.citacion.PL_NID_id}?citacion={self.citacion.id}&_empresa_id=1',
        ):
            with self.subTest(url=url):
                fila = [*base[:2], url, *base[3:]]
                self.assertEqual(views._presentar_notificaciones_ingreso_new_jersey_p3([fila], 2), [fila])
        self.assertEqual(views._presentar_notificaciones_ingreso_new_jersey_p3([base], 1), [base])
        self.assertEqual(views.obtener_valores_ingreso_camion(self.p1)['patente'], '')

    def test_aviso_azul_y_ver_autorizacion_con_el_javascript_real(self):
        aviso = self.consultar_aviso()
        root = Path(__file__).resolve().parents[3]
        template = (root / 'apps/templates/layouts/base.html').read_text(encoding='utf-8')
        funciones = template[template.index('        function parsePlantNotification('):template.index("        $(document).on('click', '#guardiaPlantAlertClose'")]
        click = template[template.index("        $(document).on('click', '#guardiaPlantAlertReview'"):template.index("        $(document).on('hidden.bs.modal', '#ModalRevisionAsistente'")]
        markup = template[template.index('    <div id="guardiaPlantAlert"'):template.index('    <script>', template.index('    <div id="guardiaPlantAlert"'))]
        setup = '''
const notificationUserIsGuardia=false, notificationUserIsGuardiaPorteria=true;
const dismissedPlantNotificationIds=new Set();
let reviewingPlantNotificationId=null, activePlantNotification=null, guardiaPlantAlertTimer=null;
let abierta=null;
window.openRevisionAsistenteModal=id=>{abierta=String(id);};
$.ajax=()=>{throw Error('No se permiten POST ni servicios externos');};
'''
        checks = f'''
try {{
 const aviso={json.dumps(aviso)};
 const anterior=[...aviso];anterior[1]={json.dumps(self.aviso.NOT_CCONTENIDO)};
 showGuardiaPlantAlert(parsePlantNotification(anterior));
 showGuardiaPlantAlert(parsePlantNotification(aviso));
 if(document.getElementById('guardiaPlantAlertMessage').textContent!=={json.dumps('Patente ' + self.camion.CPA_CPATENTE + ' debe ingresar a planta')}) throw Error('Patente incorrecta');
 if(document.getElementById('guardiaPlantAlertReview').textContent!=='Ver autorización') throw Error('Botón incorrecto');
 document.getElementById('guardiaPlantAlertReview').click();
 if(abierta!=={json.dumps(str(self.citacion.id))}) throw Error('Citación incorrecta');
 document.getElementById('result').textContent='OK';
}} catch(error) {{document.getElementById('result').textContent='FAIL '+error.stack;}}
'''
        with TemporaryDirectory(prefix='tv-p3-patente-') as directory:
            page = Path(directory) / 'aviso.html'
            vendor = (root / 'apps/static/assets/js/vendor-all.min.js').as_uri()
            page.write_text('<meta charset="utf-8">' + markup + '<pre id="result">PENDING</pre>'
                            + f'<script src="{vendor}"></script><script>' + setup + funciones + click + checks + '</script>', encoding='utf-8')
            chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
            result = subprocess.run([
                str(chrome), '--headless=new', '--disable-gpu', '--no-sandbox', '--disable-background-networking',
                '--no-first-run', '--no-default-browser-check', '--allow-file-access-from-files',
                '--virtual-time-budget=2000', '--user-data-dir=' + str(Path(directory) / 'profile'), '--dump-dom', page.as_uri(),
            ], capture_output=True, text=True, encoding='utf-8', timeout=45)
            match = re.search(r'<pre id="result">(.*?)</pre>', result.stdout, re.S)
            self.assertIsNotNone(match, result.stderr)
            self.assertEqual(match.group(1), 'OK')
        self.assertFalse(views.citacion_habilitada_operacion(self.citacion))
