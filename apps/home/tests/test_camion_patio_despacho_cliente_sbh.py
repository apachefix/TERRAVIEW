"""QA de Patio #1430 con datos sintéticos, sin PostgreSQL ni integraciones."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CITACION, CITACION_DESPACHO_DETALLE, CONDUCTOR, CONDUCTOR_EMPRESA,
    DATO_OPERACION, DETALLE_SECUENCIA, EMPRESA, ETAPA, ETAPA_LOG,
    NOTIFICACION, PERFIL, PERFIL_USUARIO, PLANIFICACION, SECUENCIA,
    SOCIONEGOCIO, SYSLOGGER, USERS_EMPRESA,
)


class DespachoClienteSbhTests(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_superuser('qa_patio_cliente', password='synthetic')
        self.empresa = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='SBH sintética', EP_CRUT='2-9',
            EP_CBASEDATOS='synthetic', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        USERS_EMPRESA.objects.create(EP_NID=self.empresa, US_NID=self.usuario)
        perfil = PERFIL.objects.create(US_NID=self.usuario, PR_CCODIGO='ASISTENTE_DESPACHO',
                                      PR_CNOMBRE='ASISTENTE DESPACHO')
        PERFIL_USUARIO.objects.create(US_NID=self.usuario, PR_NID=perfil)
        calendario = CALENDARIO.objects.create(
            EP_NID=self.empresa, US_NID=self.usuario, CA_NDIA=21, CA_NMES=12,
            CA_NANO=2026, CA_NCANTIDADCUPOS=10,
        )
        self.plan = PLANIFICACION.objects.create(
            EP_NID=self.empresa, US_NID=self.usuario, CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO', PL_NCANTIDADCUPOS=10,
        )
        secuencia = SECUENCIA.objects.create(
            EP_NID=self.empresa, US_NID=self.usuario, SE_CTIPO='DESPACHO',
            SE_CCODIGO='EST_SBH_CLIENTE', SE_CNOMBRE='Despacho desde Estanque SBH',
            SE_BHABILITADO=True,
        )
        for paso, codigo in ((1, 'INGRESO_QA'), (2, 'REVISION_QA')):
            etapa = ETAPA.objects.create(
                EP_NID=self.empresa, US_NID=self.usuario, ET_CTIPO='OPERACION',
                ET_CCODIGO=codigo, ET_CNOMBRE=codigo, ET_NCANTIDADMAXIMA=10,
                ET_BHABILITADO=True,
            )
            DETALLE_SECUENCIA.objects.create(
                EP_NID=self.empresa, US_NID=self.usuario, SC_NID=secuencia,
                ET_NID=etapa, SE_NPASO=paso, SE_BHABILITADO=True,
            )
        self.citacion = CITACION.objects.create(
            EP_NID=self.empresa, US_NID=self.usuario, PL_NID=self.plan, SC_NID=secuencia,
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1, CI_CTIPO='DESPACHO',
            CI_CESTADO='Despacho Programado',
        )
        self.detalle = CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, US_NID=self.usuario,
            CDD_CCONDUCTOR='Nombre anterior QA', CDD_CEMPRESA_TRANSPORTE='Transporte anterior QA',
            CDD_CCONDICION_ENTREGA='Cliente', CDD_CTRANSPORTE_A_CARGO='CLIENTE', CDD_CPATENTE='QACL18',
        )
        self.camion = CAMION_PATIO.objects.create(
            id=1430, EP_NID=self.empresa, US_GUARDIA_ID=self.usuario,
            transporte_a_cargo='CLIENTE', CPA_CPATENTE='QACL18',
            CPA_CNOMBRE_CONDUCTOR='Nombre anterior QA', CPA_CTRANSPORTISTA_DECLARADO='Transporte anterior QA',
            CPA_CRUT_CONDUCTOR='', CPA_CCODIGO_PAIS_TELEFONO='', CPA_CTELEFONO_CONDUCTOR='',
        )
        self.traza = CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
            CPA_NID=self.camion, CI_NID=self.citacion, PL_NID=self.plan, EP_NID=self.empresa,
            US_NID=self.usuario, CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH',
            CPTR_BCARGADO_DESDE_PLANIFICACION=True, CPTR_CPATENTE_CONSULTADA='QACL18',
            CPTR_CPATENTE_PLANIFICADA='QACL18', CPTR_CPATENTE_LLEGADA='QACL18',
            CPTR_FFECHACONSULTA=timezone.now(),
        )
        self.aviso = NOTIFICACION.objects.create(
            EP_NID=self.empresa, USER_SENDER_ID=self.usuario, USER_RECEIVER_ID=self.usuario,
            NOT_CCONTENIDO='Aviso sintético QA',
            NOT_CURL=views._url_notificacion_camion_patio_asistente_despacho(self.camion),
        )
        self.datos = {
            '_empresa_id': '2', 'transporte_a_cargo': 'CLIENTE', 'patente': 'QACL18',
            'transportista': 'Transportes Declarados QA Limitada',
            'conductor': 'Ana Prueba Sintética', 'conductor_id': '',
            'rut_conductor': '12.345.678-5', 'telefono_codigo_pais': '+56',
            'telefono_conductor': '912345678',
        }
        self.client.force_login(self.usuario)
        # La lista de sugerencias usa búsquedas ajenas a la regla de datos de este caso.
        parche = patch.object(views, '_citaciones_disponibles_para_patio', return_value=[])
        parche.start()
        self.addCleanup(parche.stop)

    def maestros(self):
        return [list(model.objects.order_by('pk').values())
                for model in (CONDUCTOR, CONDUCTOR_EMPRESA, SOCIONEGOCIO)]

    def guardar(self, **cambios):
        return self.client.post('/camiones-patio/1430/actualizar/', {**self.datos, **cambios})

    def reabrir(self):
        response = self.client.get('/camiones-patio/1430/detalle/', {'_empresa_id': 2})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def asociar(self):
        return self.client.post('/camiones-patio/1430/asociar/',
                                {'_empresa_id': 2, 'citacion_id': self.citacion.pk})

    def persistir_declarados(self):
        self.assertEqual(self.guardar().status_code, 200)
        self.camion.refresh_from_db()

    def crear_maestros(self):
        transportista = SOCIONEGOCIO.objects.create(
            EP_NID=self.empresa, SN_CTIPO='S', SN_CRAZONSOCIAL=self.datos['transportista'],
            SN_CRUT='76123456-7', SN_BHABILITADO=True,
        )
        conductor = CONDUCTOR.objects.create(
            EP_NID=self.empresa, SN_NID=transportista, CON_CNOMBRE=self.datos['conductor'],
            CON_CAPELLIDO='', CON_CRUT='12345678-5', CON_BHABILITADO=True,
        )
        return conductor, transportista

    def test_guardar_reabrir_asociar_sin_maestros_y_conservar_trazabilidad(self):
        inicial = self.maestros()
        with (
            patch.object(views, '_resolver_conductor_snapshot_camion_patio',
                         side_effect=AssertionError('CLIENTE no debe resolver conductor')),
            patch.object(views, '_resolver_conductor_maestro_por_identidad',
                         side_effect=AssertionError('CLIENTE no debe resolver identidad')),
            patch.object(views, '_resolver_transportista_snapshot_camion_patio',
                         side_effect=AssertionError('CLIENTE no debe resolver transportista')),
        ):
            response = self.guardar()
            self.assertEqual(response.status_code, 200, response.content)
            modal = self.reabrir()
            self.assertTrue(modal['validacion_asociacion']['valido'])
            self.assertEqual(modal['camion']['conductor_id'], '')
            self.assertEqual(modal['camion']['conductor'], self.datos['conductor'])
            self.assertEqual(modal['camion']['rut_conductor'], '12345678-5')
            self.assertEqual(modal['camion']['transportista'], self.datos['transportista'])
            self.assertEqual(modal['camion']['telefono_codigo_pais'], '+56')
            self.assertEqual(modal['camion']['telefono'], self.datos['telefono_conductor'])
            response = self.asociar()
            self.assertEqual(response.status_code, 200, response.content)
            self.assertTrue(self.reabrir()['validacion_asociacion']['valido'])
        self.camion.refresh_from_db()
        self.citacion.refresh_from_db()
        self.detalle.refresh_from_db()
        self.traza.refresh_from_db()
        self.aviso.refresh_from_db()
        self.assertEqual(self.camion.CI_NID_id, self.citacion.pk)
        self.assertEqual(self.camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertIsNone(self.camion.CON_NID_id)
        self.assertIsNone(self.citacion.CON_NID_id)
        self.assertEqual(self.traza.CI_NID_id, self.citacion.pk)
        self.assertEqual(self.traza.PL_NID_id, self.plan.pk)
        self.assertTrue(self.aviso.NOT_BREAD)
        self.assertEqual(self.detalle.CDD_CCONDUCTOR, self.datos['conductor'])
        self.assertEqual(self.detalle.CDD_CEMPRESA_TRANSPORTE, self.datos['transportista'])
        operacionales = dict(DATO_OPERACION.objects.filter(CI_NID=self.citacion)
                            .values_list('CAMP_NID__CA_CCODIGO', 'DO_CVALOR'))
        for codigo, valor in {
            'ING_NOMBRE_CONDUCTOR': self.datos['conductor'], 'ING_RUT_CONDUCTOR': '12345678-5',
            'ING_EMPRESA_TRANSPORTE': self.datos['transportista'],
            'ING_CODIGO_PAIS_TELEFONO': '+56', 'ING_TELEFONO_CONDUCTOR': self.datos['telefono_conductor'],
        }.items():
            self.assertEqual(operacionales[codigo], valor)
        valores = views.obtener_valores_ingreso_camion(self.citacion)
        resumen = views.construir_resumen_guardia_revision(
            self.citacion, contexto_ingreso={'camion': self.camion}, valores_ingreso=valores,
        )
        self.assertEqual(resumen['nombre_conductor'], self.datos['conductor'])
        self.assertEqual(resumen['rut_conductor'], '12345678-5')
        self.assertEqual(resumen['empresa_transporte'], self.datos['transportista'])
        self.assertEqual(views._datos_planificacion_despacho_sbh(self.citacion)['rut_conductor'], '12345678-5')
        self.assertFalse(views.requiere_ruta_transportista_revision(self.citacion))
        self.assertTrue(ETAPA_LOG.objects.filter(CI_NID=self.citacion, ET_NID__ET_CCODIGO='REVISION_QA',
                                               EL_FFECHAFIN=None).exists())
        for operacion in ('CAMION_PATIO_EDIT', 'CAMION_PATIO_ASOC', 'ING_CAMION', 'AVANZA_AR'):
            self.assertTrue(SYSLOGGER.objects.filter(LOG_COPERACION=operacion).exists(), operacion)
        self.assertEqual(self.maestros(), inicial)

    def test_cliente_conserva_codigo_y_telefono_internacional_en_consumidores(self):
        response = self.guardar(telefono_codigo_pais='+54', telefono_conductor='1123456789')
        self.assertEqual(response.status_code, 200, response.content)
        modal = self.reabrir()['camion']
        self.assertEqual(modal['telefono_codigo_pais'], '+54')
        self.assertEqual(modal['telefono'], '1123456789')
        response = self.asociar()
        self.assertEqual(response.status_code, 200, response.content)
        self.citacion.refresh_from_db()
        valores = views.obtener_valores_ingreso_camion(self.citacion)
        self.assertEqual(valores['telefono_codigo_pais'], '+54')
        self.assertEqual(valores['celular_conductor'], '+541123456789')

    def test_cliente_no_reutiliza_fk_historica_ni_precarga_maestros(self):
        conductor, _ = self.crear_maestros()
        conductor.CON_BHABILITADO = False
        conductor.save(update_fields=['CON_BHABILITADO'])
        CAMION_PATIO.objects.filter(pk=1430).update(CON_NID=conductor)
        CITACION.objects.filter(pk=self.citacion.pk).update(CON_NID=conductor)
        inicial = self.maestros()
        modal = self.reabrir()['camion']
        self.assertEqual(modal['conductor_id'], '')
        self.assertEqual(modal['rut_conductor'], '')
        self.assertEqual(self.guardar(conductor_id=str(conductor.pk)).status_code, 200)
        response = self.asociar()
        self.assertEqual(response.status_code, 200, response.content)
        self.camion.refresh_from_db()
        self.citacion.refresh_from_db()
        self.assertIsNone(self.camion.CON_NID_id)
        self.assertIsNone(self.citacion.CON_NID_id)
        self.assertEqual(self.maestros(), inicial)

    def test_cliente_con_coincidencias_habilitadas_tampoco_vincula_maestros(self):
        self.crear_maestros()
        inicial = self.maestros()
        self.persistir_declarados()
        response = self.asociar()
        self.assertEqual(response.status_code, 200, response.content)
        self.camion.refresh_from_db()
        self.citacion.refresh_from_db()
        self.assertIsNone(self.camion.CON_NID_id)
        self.assertIsNone(self.citacion.CON_NID_id)
        self.assertEqual(self.maestros(), inicial)

    def test_cliente_bloquea_guardado_por_campo_obligatorio_vacio(self):
        for campo, etiqueta in (
            ('transportista', 'Empresa transporte'), ('conductor', 'Nombre conductor'),
            ('rut_conductor', 'RUT del conductor'), ('telefono_codigo_pais', 'Codigo pais'),
            ('telefono_conductor', 'Celular conductor'), ('patente', 'Patente camion'),
        ):
            with self.subTest(campo=campo):
                response = self.guardar(**{campo: ''})
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(etiqueta, response.json()['message'])
                self.assertNotIn('maestro', response.json()['message'])
        self.camion.refresh_from_db()
        self.assertEqual(self.camion.CPA_CRUT_CONDUCTOR, '')

    def test_cliente_bloquea_rut_invalido_nombre_incompleto_y_modalidad_como_razon_social(self):
        for campo, valor, mensaje in (
            ('rut_conductor', '12.345.678-4', 'RUT del conductor inválido'),
            ('rut_conductor', '55555555-5', 'RUT del conductor inválido'),
            ('rut_conductor', 'texto arbitrario', 'RUT del conductor inválido'),
            ('conductor', 'Ana', 'nombre completo'),
            ('transportista', 'CLIENTE', 'razón social real'),
            ('telefono_codigo_pais', '+999', 'codigo de pais'),
            ('telefono_conductor', 'abc', 'telefono'),
        ):
            with self.subTest(campo=campo, valor=valor):
                response = self.guardar(**{campo: valor})
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(mensaje, response.json()['message'])

    def test_cliente_validacion_previa_y_post_directo_bloquean_datos_invalidos(self):
        self.persistir_declarados()
        for campo, valor, campo_modal in (
            ('CPA_CPATENTE', '', 'patente'),
            ('CPA_CNOMBRE_CONDUCTOR', '', 'conductor'),
            ('CPA_CNOMBRE_CONDUCTOR', 'Ana', 'conductor'),
            ('CPA_CRUT_CONDUCTOR', '12345678-4', 'rut_conductor'),
            ('CPA_CRUT_CONDUCTOR', '', 'rut_conductor'),
            ('CPA_CTRANSPORTISTA_DECLARADO', '', 'transportista'),
            ('CPA_CTRANSPORTISTA_DECLARADO', 'CLIENTE', 'transportista'),
            ('CPA_CCODIGO_PAIS_TELEFONO', '', 'telefono_codigo_pais'),
            ('CPA_CTELEFONO_CONDUCTOR', '', 'telefono_conductor'),
        ):
            with self.subTest(campo=campo, valor=valor):
                anterior = getattr(self.camion, campo)
                CAMION_PATIO.objects.filter(pk=1430).update(**{campo: valor})
                validacion = self.reabrir()['validacion_asociacion']
                self.assertFalse(validacion['valido'])
                self.assertIn(campo_modal, validacion['campos'])
                self.assertFalse(any('maestro' in error for error in validacion['errores']))
                response = self.asociar()
                self.assertEqual(response.status_code, 400, response.content)
                CAMION_PATIO.objects.filter(pk=1430).update(**{campo: anterior})
        self.camion.refresh_from_db()
        self.assertIsNone(self.camion.CI_NID_id)
        self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='CAMION_PATIO_ASOC').exists())

    def test_terramar_sigue_exigiendo_ambos_maestros_en_guardado_y_asociacion(self):
        response = self.guardar(transporte_a_cargo='TERRAMAR')
        self.assertEqual(response.status_code, 400)
        self.assertIn('conductor válido del maestro', response.json()['message'])
        self.persistir_declarados()
        CAMION_PATIO.objects.filter(pk=1430).update(transporte_a_cargo='TERRAMAR')
        response = self.asociar()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('conductor', response.json()['campos'])
        self.assertIn('transportista', response.json()['campos'])
        conductor, transportista = self.crear_maestros()
        response = self.guardar(transporte_a_cargo='TERRAMAR', conductor_id=conductor.pk)
        self.assertEqual(response.status_code, 200, response.content)
        response = self.asociar()
        self.assertEqual(response.status_code, 200, response.content)
        self.camion.refresh_from_db()
        self.citacion.refresh_from_db()
        self.assertEqual(self.camion.CON_NID_id, conductor.pk)
        self.assertEqual(self.citacion.CON_NID_id, conductor.pk)
        self.assertEqual(views._resolver_transportista_snapshot_camion_patio(self.camion).pk, transportista.pk)

    def test_terramar_rechaza_maestros_deshabilitados_o_de_otra_empresa(self):
        conductor, transportista = self.crear_maestros()
        self.persistir_declarados()
        CAMION_PATIO.objects.filter(pk=1430).update(transporte_a_cargo='TERRAMAR')
        conductor.CON_BHABILITADO = False
        conductor.save(update_fields=['CON_BHABILITADO'])
        self.assertEqual(self.asociar().status_code, 400)
        conductor.CON_BHABILITADO = True
        conductor.save(update_fields=['CON_BHABILITADO'])
        transportista.SN_BHABILITADO = False
        transportista.save(update_fields=['SN_BHABILITADO'])
        response = self.asociar()
        self.assertEqual(response.status_code, 400)
        self.assertIn('transportista', response.json()['campos'])
        otra = EMPRESA.objects.create(id=1, EP_CRAZONSOCIAL='Otra QA', EP_CRUT='1-9',
                                     EP_CBASEDATOS='synthetic', EP_CUSUARIOSBD='test', EP_CPORT='0')
        transportista.EP_NID = otra
        transportista.SN_BHABILITADO = True
        transportista.save(update_fields=['EP_NID', 'SN_BHABILITADO'])
        self.assertEqual(self.asociar().status_code, 400)

    def test_resolver_transportista_cliente_no_consulta_maestro(self):
        with patch.object(SOCIONEGOCIO.objects, 'filter', side_effect=AssertionError('consulta inesperada')):
            self.assertIsNone(views._resolver_transportista_snapshot_camion_patio(self.camion))

    def test_modal_chrome_serializa_declarados_reabre_y_muestra_error_rut(self):
        inicial = self.reabrir()
        response = self.guardar()
        self.assertEqual(response.status_code, 200, response.content)
        guardado = response.json()
        reabierto = self.reabrir()
        base = Path(__file__).resolve().parents[3]
        vendor = (base / 'apps/static/assets/js/vendor-all.js').read_text(encoding='utf-8')
        jquery = vendor[:vendor.index('/*==============================', 32)]
        modal_js = render_to_string('home/CAMION_PATIO/patio_modal_js.html', {'empresa_activa_id': 2})
        harness = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
        harness += 'content="default-src \'none\'; script-src \'unsafe-inline\'; connect-src \'none\'">'
        harness += '<div id="camionPatioModal"><div id="patioModalContent"></div></div>'
        harness += '<button id="btnEditarCamionPatio"></button><div id="patioModalAlert"></div><pre id="resultado"></pre>'
        harness += '<script>' + jquery + '</script><script>$.fn.modal=function(){return this;};'
        harness += 'let peticiones=0, envios=0, enviado="";'
        harness += 'const inicial=' + json.dumps(inicial) + ', guardado=' + json.dumps(guardado) + ', reabierto=' + json.dumps(reabierto) + ';'
        harness += '$.get=function(){return $.Deferred().resolve(peticiones++ ? reabierto : inicial).promise();};'
        harness += '$.ajax=function(options){envios++;enviado=options.data;return $.Deferred().resolve(guardado).promise();};</script>'
        harness += modal_js
        harness += """<script>
$(function () {
    try {
        window.abrirCamionPatio(1430);
        $.each(__DATOS_QA__, function(k, v) { $('#patioEditForm [name="' + k + '"]').val(v); });
        $('#patioEditForm [name="rut_conductor"]').val('12345678-4');
        $('#patioEditForm').trigger('submit');
        const invalido = envios === 0 && $('#patioEditForm [name="rut_conductor"]').hasClass('is-invalid');
        $('#patioEditForm [name="rut_conductor"]').val('12.345.678-5');
        $('#patioEditForm').trigger('submit');
        window.abrirCamionPatio(1430);
        const payload = new URLSearchParams(enviado);
        $('#resultado').text(JSON.stringify({
            invalido, envios, conductor_id: payload.get('conductor_id'),
            transportista_id: payload.get('transportista_id'), conductor: payload.get('conductor'),
            transportista: payload.get('transportista'), rut: $('#patioEditForm [name="rut_conductor"]').val(),
            nombre: $('#patioEditForm [name="conductor"]').val(),
            razon: $('#patioEditForm [name="transportista"]').val()
        }));
    } catch(e) { $('#resultado').text('ERROR:' + e.stack); }
});
</script>""".replace('__DATOS_QA__', json.dumps(self.datos))
        with TemporaryDirectory(prefix='tv-patio-cliente-qa-') as temporary:
            page = Path(temporary) / 'modal.html'
            page.write_text(harness, encoding='utf-8')
            result = subprocess.run([
                os.environ.get('TV_TEST_CHROME', r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                '--headless=new', '--disable-gpu', '--disable-background-networking', '--disable-component-update',
                '--disable-sync', '--disable-extensions', '--no-first-run', '--no-default-browser-check',
                '--host-resolver-rules=MAP * ~NOTFOUND', '--virtual-time-budget=2000',
                '--user-data-dir=' + str(Path(temporary) / 'profile'), '--dump-dom', page.as_uri(),
            ], capture_output=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stderr[-1000:])
            from html import unescape
            import re
            dom = result.stdout.decode('utf-8', errors='replace')
            match = re.search(r'<pre id="resultado">(.*?)</pre>', dom, re.S)
            self.assertIsNotNone(match, dom[-1500:])
            contenido = unescape(match.group(1))
            self.assertTrue(contenido, dom[-2000:])
            self.assertFalse(contenido.startswith('ERROR:'), contenido)
            navegador = json.loads(contenido)
        self.assertTrue(navegador['invalido'])
        self.assertEqual(navegador['envios'], 1)
        self.assertEqual(navegador['conductor_id'], '')
        self.assertIsNone(navegador['transportista_id'])
        self.assertEqual(navegador['conductor'], self.datos['conductor'])
        self.assertEqual(navegador['nombre'], self.datos['conductor'])
        self.assertEqual(navegador['transportista'], self.datos['transportista'])
        self.assertEqual(navegador['razon'], self.datos['transportista'])
        self.assertEqual(navegador['rut'], '12345678-5')
