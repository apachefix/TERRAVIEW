import re
from datetime import datetime
from html import unescape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.template import Context, Template
from django.test import SimpleTestCase

from apps.home import views


class PatentePrimeraOperacionPlantaTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ruta = Path(views.__file__).resolve().parents[1] / 'templates' / 'home' / 'CITACION' / 'cit_listall.html'
        cls.fuente = ruta.read_text(encoding='utf-8')
        tabla = cls.fuente[cls.fuente.index('<table id="basic-btn"'):]
        tabla = tabla[:tabla.index('</table>') + len('</table>')]
        cls.tabla = Template('{% load permission_filters humanize formats %}' + tabla)

    def render_tabla(self, empresa, tipo, *, especializado=False, operacional=True, patente='BDDS10'):
        objeto = SimpleNamespace(
            pk=38848, EP_NID_id=empresa,
            EP_NID=SimpleNamespace(EP_CRAZONSOCIAL='Empresa'),
            PL_NID=SimpleNamespace(id=1335),
            SC_NID=SimpleNamespace(SE_CCODIGO='SECUENCIA', SE_CNOMBRE='Secuencia'),
            ETAPA_ACTUAL=SimpleNamespace(ET_CCODIGO='ETAPA'),
            operacion_planta_habilitada=True, requiere_accion_usuario=True,
            nombre_paso_activo='Pesaje Entrada',
            patente_operacional=patente or 'Sin información',
            operacion_patente=patente,
            ingrediente_operacional='Producto', estanque_destino='TK10',
            CI_FFECHACITACION=datetime(2026, 10, 27),
            CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO='27401',
            numero_documento_listado=None, valor_campo_38=None, CI_NCUPO=1,
            operacion_estado_visible='Pendiente', operacion_conductor='Conductor',
            operacion_transportista='Transportista',
            SN_NID=SimpleNamespace(SN_CRAZONSOCIAL='Cliente'),
        )
        contexto = Context({
            'request': SimpleNamespace(user=AnonymousUser()),
            'object_list': [objeto], 'empresa_activa_id': empresa,
            'contexto_operacion_planta': operacional,
            'contexto_operacion_terminadas': False,
            'listado_operacional_sbh': especializado,
            'tipo_citacion_actual': tipo,
            'ocultar_cliente_operacion_recepcion': tipo == 'RECEPCION',
            'guardia_ingreso': False, 'acceso_operacion_planta': False,
            'permiso_borrar': False,
        })
        with patch('apps.home.services.archivo_citacion.usuario_puede_archivar_citacion', return_value=False):
            html = self.tabla.render(contexto)
        encabezados = [unescape(re.sub('<[^>]+>', '', th)).strip() for th in re.findall(r'<th[^>]*>(.*?)</th>', html, re.S)]
        celdas = re.findall(r'<td[^>]*>(.*?)</td>', html, re.S)
        return html, encabezados, celdas

    def test_cuatro_listados_generales_patente_segunda_y_fallback(self):
        for empresa in (1, 2):
            for tipo in ('RECEPCION', 'DESPACHO'):
                with self.subTest(empresa=empresa, tipo=tipo):
                    html, encabezados, celdas = self.render_tabla(empresa, tipo)
                    self.assertEqual(encabezados[:4], ['ACCIONES', 'PATENTE', 'NÚMERO CITACION', 'NÚMERO PLANIFICACION'])
                    self.assertEqual(encabezados.count('PATENTE'), 1)
                    self.assertIn('BDDS10', celdas[1])
                    self.assertIn('38848', celdas[2])
                    self.assertIn('1335', celdas[3])
                    self.assertIn('btn-operacion-alerta', celdas[0])
                    self.assertIn('Operaci&oacute;n', celdas[0])
                    _, _, sin_patente = self.render_tabla(empresa, tipo, patente='')
                    self.assertIn('Sin información', sin_patente[1])

    def test_tabla_sbh_orden_solicitado_sin_planificacion(self):
        for tipo in ('RECEPCION', 'DESPACHO'):
            _, encabezados, celdas = self.render_tabla(2, tipo, especializado=True)
            self.assertEqual(encabezados, ['ACCIONES', 'FECHA CITACIÓN', 'CLIENTE', 'INGREDIENTE', 'N° GUÍA', 'PATENTE',
                'NOMBRE CONDUCTOR', 'ESTANQUE DESTINO', 'ESTADO / ETAPA ACTUAL', 'NÚMERO CITACIÓN'])
            self.assertEqual(len(celdas), len(encabezados))
            self.assertIn('BDDS10', celdas[5])
            self.assertIn('btn-operacion-alerta', celdas[0])

    def test_servicio_ambas_empresas_patente_segunda_y_listado_normal_intacto(self):
        for empresa in (1, 2):
            with self.subTest(empresa=empresa):
                html, encabezados, celdas = self.render_tabla(empresa, 'SERVICIO')
                self.assertEqual(encabezados[:4], ['ACCIONES', 'PATENTE', 'NÚMERO CITACION', 'NÚMERO PLANIFICACION'])
                self.assertEqual(encabezados.count('PATENTE'), 1)
                self.assertIn('BDDS10', celdas[1])
                self.assertIn('38848', celdas[2])
                self.assertIn('1335', celdas[3])
                self.assertIn('btn-operacion-alerta', celdas[0])
                self.assertIn('Operaci&oacute;n', celdas[0])
                _, _, sin_patente = self.render_tabla(empresa, 'SERVICIO', patente='')
                self.assertIn('Sin información', sin_patente[1])
        _, encabezados, celdas = self.render_tabla(2, 'RECEPCION', operacional=False)
        self.assertEqual(encabezados[:3], ['ACCIONES', 'NÚMERO CITACION', 'NÚMERO PLANIFICACION'])
        self.assertNotIn('BDDS10', celdas[1])
        self.assertEqual(encabezados.count('PATENTE'), 1)

    def test_datatables_operacional_no_tiene_indices_viejos_ni_exporta_acciones(self):
        script_operacional = self.fuente[self.fuente.index('{% if contexto_operacion_planta %}', self.fuente.index('{% block javascripts %}')):]
        script_operacional = script_operacional[:script_operacional.index('data-export-custom.js')]
        self.assertIn("dom: 'frtip'", script_operacional)
        self.assertIn("dom: 'Bfrtip'", script_operacional)
        self.assertIn('aaSorting: []', script_operacional)
        self.assertIn('targets: 0, orderable: false, searchable: false', script_operacional)
        self.assertIn("['copyHtml5', 'csvHtml5', 'excelHtml5', 'print']", script_operacional)
        self.assertIn('columns: function (indice) { return indice !== 0; }', script_operacional)
