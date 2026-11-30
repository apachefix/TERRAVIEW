from pathlib import Path
from types import SimpleNamespace

from django.template import Context, Template
from django.test import SimpleTestCase

from apps.home import views


class ListadoOperacionEstanqueSbhBackendTests(SimpleTestCase):
    def dato(self, codigo, valor):
        return SimpleNamespace(
            CAMP_NID=SimpleNamespace(CA_CCODIGO=codigo),
            DO_CVALOR=valor,
        )

    def citacion(self, *, detalle=True, patente_patio='VDDS10', estanque='TK03'):
        return SimpleNamespace(
            detalle_operacional=(
                SimpleNamespace(
                    CDO_CINSUMO='ACEITE DE CANOLA',
                    CDO_CESTANQUE_DESTINO='TK-PLANIFICADO',
                )
                if detalle else None
            ),
            CA_NID=SimpleNamespace(CAM_CPATENTE='PATENTE-MAESTRA'),
            items_listado_estanque_sbh=[
                SimpleNamespace(IT_NID=SimpleNamespace(IT_CNOMBRE='ACEITES Y GRASAS')),
            ],
            camiones_listado_estanque_sbh=[
                SimpleNamespace(
                    CPA_CPATENTE=patente_patio,
                    CPA_CINSUMO_DECLARADO_GUIA='ACEITE DECLARADO EN PATIO',
                ),
            ],
            datos_listado_estanque_sbh=[
                self.dato('ETA3_ESTANQUE', estanque),
                self.dato('ING_PATENTE', 'PATENTE-DATO'),
                self.dato('ING_INSUMO_DECLARADO_GUIA', 'ACEITE INGRESO'),
            ],
            reservas_listado_estanque_sbh=[
                SimpleNamespace(ER_CESTANQUE='TK-RESERVA'),
            ],
        )

    def test_resuelve_ingrediente_especifico_patente_patio_y_estanque_vigente(self):
        valores = views.resolver_valores_listado_operacion_estanque_sbh(
            self.citacion(),
        )

        self.assertEqual(valores['ingrediente_operacional'], 'ACEITE DE CANOLA')
        self.assertEqual(valores['patente_operacional'], 'VDDS10')
        self.assertEqual(valores['estanque_destino'], 'TK03')

    def test_sin_estanque_muestra_sin_asignar(self):
        citacion = self.citacion(estanque='')
        citacion.detalle_operacional.CDO_CESTANQUE_DESTINO = ''
        citacion.reservas_listado_estanque_sbh = []

        valores = views.resolver_valores_listado_operacion_estanque_sbh(citacion)

        self.assertEqual(valores['estanque_destino'], 'Sin asignar')

    def test_sin_patente_muestra_sin_registrar(self):
        citacion = self.citacion(patente_patio='')
        citacion.CA_NID = None
        citacion.datos_listado_estanque_sbh = [self.dato('ING_PATENTE', '')]

        valores = views.resolver_valores_listado_operacion_estanque_sbh(citacion)

        self.assertEqual(valores['patente_operacional'], 'Sin registrar')

    def test_fallback_ingrediente_item_ingreso_y_patio(self):
        citacion = self.citacion(detalle=False)
        valores = views.resolver_valores_listado_operacion_estanque_sbh(citacion)
        self.assertEqual(valores['ingrediente_operacional'], 'ACEITES Y GRASAS')

        citacion.items_listado_estanque_sbh = []
        valores = views.resolver_valores_listado_operacion_estanque_sbh(citacion)
        self.assertEqual(valores['ingrediente_operacional'], 'ACEITE INGRESO')

        citacion.datos_listado_estanque_sbh = []
        valores = views.resolver_valores_listado_operacion_estanque_sbh(citacion)
        self.assertEqual(valores['ingrediente_operacional'], 'ACEITE DECLARADO EN PATIO')

    def test_presentacion_esta_aislada_por_empresa_tipo_contexto_y_secuencia(self):
        argumentos = (2, 'RECEPCION', True, False, {'RECEPCION_ESTANQUE_SBH'})
        self.assertTrue(views.es_presentacion_listado_operacion_estanque_sbh(*argumentos))
        self.assertFalse(views.es_presentacion_listado_operacion_estanque_sbh(
            1, 'RECEPCION', True, False, {'RECEPCION_ESTANQUE_SBH'},
        ))
        self.assertFalse(views.es_presentacion_listado_operacion_estanque_sbh(
            2, 'DESPACHO', True, False, {'RECEPCION_ESTANQUE_SBH'},
        ))
        self.assertFalse(views.es_presentacion_listado_operacion_estanque_sbh(
            2, 'RECEPCION', True, False, {'RECEPCION_PROSESA_PISO_1'},
        ))
        self.assertFalse(views.es_presentacion_listado_operacion_estanque_sbh(
            2, 'RECEPCION', True, True, {'RECEPCION_ESTANQUE_SBH'},
        ))


class ListadoOperacionEstanqueSbhTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = Path(
            'apps/templates/home/CITACION/cit_listall.html'
        ).read_text(encoding='utf-8')
        inicio = cls.template.index('<thead>')
        fin = cls.template.index('</thead>', inicio) + len('</thead>')
        cls.encabezado = Template(cls.template[inicio:fin])

    def test_estanque_sbh_muestra_columnas_operacionales(self):
        html = self.encabezado.render(Context({
            'listado_operacional_estanque_sbh': True,
            'contexto_operacion_planta': True,
            'tipo_citacion_actual': 'RECEPCION',
        }))
        for columna in (
            'ACCIONES', 'NÚMERO CITACIÓN', 'INGREDIENTE', 'PATENTE',
            'ESTANQUE DESTINO', 'FECHA CITACIÓN', 'ESTADO / ETAPA ACTUAL',
        ):
            self.assertIn(columna, html)
        self.assertLess(html.index('ACCIONES'), html.index('PATENTE'))
        self.assertLess(html.index('PATENTE'), html.index('NÚMERO CITACIÓN'))
        for columna in (
            'NÚMERO PLANIFICACION', 'TIPO DOCUMENTO', 'NÚMERO DOCUMENTO',
            'NÚMERO CUPO', 'NOMBRE SECUENCIA',
        ):
            self.assertNotIn(columna, html)

    def test_otros_flujos_conservan_encabezado_anterior(self):
        html = self.encabezado.render(Context({
            'listado_operacional_estanque_sbh': False,
            'ocultar_cliente_operacion_recepcion': False,
        }))
        for columna in (
            'NÚMERO PLANIFICACION', 'TIPO DOCUMENTO', 'NÚMERO DOCUMENTO',
            'NÚMERO CUPO', 'NOMBRE SECUENCIA',
        ):
            self.assertIn(columna, html)
        self.assertNotIn('INGREDIENTE', html)

    def test_css_y_datatable_quedan_acotados_sin_indices_fijos(self):
        self.assertIn('.tabla-operacion-estanque-sbh .col-ingrediente', self.template)
        self.assertIn("$('#basic-btn').DataTable({", self.template)
        self.assertNotIn('columnDefs:', self.template)
        self.assertNotIn('exportOptions:', self.template)

