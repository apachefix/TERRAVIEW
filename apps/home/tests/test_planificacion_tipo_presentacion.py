from types import SimpleNamespace

from django.template import Context, Template
from django.test import SimpleTestCase

from apps.home.services.planificacion_presentacion import obtener_nombre_tipo_planificacion


def citacion_con_secuencia(codigo, nombre=''):
    return SimpleNamespace(SC_NID=SimpleNamespace(SE_CCODIGO=codigo, SE_CNOMBRE=nombre))


class TipoPlanificacionPresentacionTests(SimpleTestCase):
    def planificacion(self, *secuencias, empresa_id=2, tipo='RECEPCION'):
        return SimpleNamespace(
            PL_CTIPOCUPO=tipo,
            EP_NID_id=empresa_id,
            _citaciones_tipo_planificacion=[citacion_con_secuencia(codigo) for codigo in secuencias],
        )

    def test_subtipos_autoritativos_de_recepcion_sbh(self):
        casos = (
            (('RECEPCION_NEW_JERSEY_P1_CON_CALIDAD', 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA', 'RECEPCION_NEW_JERSEY_P3_RETIRO_VACIO'), 'RECEPCIÓN - NEW JERSEY'),
            (('RECEPCION_ESTANQUE_SBH',), 'RECEPCIÓN - ESTANQUE SBH'),
            (('RECEPCION_PROSESA_PISO_1',), 'RECEPCIÓN - PROSESA PISO 1'),
            (('RECEPCION_PROSESA_PISO_2',), 'RECEPCIÓN - PROSESA PISO 2'),
            (('RECEPCION_TRANSFERENCIA_SBH',), 'RECEPCIÓN - TRANSFERENCIA'),
            (('RECEPCION_SERVICIO',), 'RECEPCIÓN - SERVICIO'),
        )
        for codigos, esperado in casos:
            with self.subTest(codigos=codigos):
                planificacion = self.planificacion(*codigos)
                self.assertEqual(obtener_nombre_tipo_planificacion(planificacion), esperado)
                self.assertEqual(planificacion.PL_CTIPOCUPO, 'RECEPCION')

    def test_planificacion_mixta_no_oculta_ningun_flujo(self):
        planificacion = self.planificacion('RECEPCION_ESTANQUE_SBH', 'RECEPCION_PROSESA_PISO_1')
        self.assertEqual(
            obtener_nombre_tipo_planificacion(planificacion),
            'RECEPCIÓN - ESTANQUE SBH / PROSESA PISO 1',
        )

    def test_catalogo_historico_y_empresa_1_no_se_inventan(self):
        planificacion = self.planificacion()
        planificacion._citaciones_tipo_planificacion = [
            citacion_con_secuencia('ACEITES', 'PROSESA A SBH'),
        ]
        self.assertEqual(obtener_nombre_tipo_planificacion(planificacion), 'RECEPCIÓN - PROSESA A SBH')
        self.assertEqual(
            obtener_nombre_tipo_planificacion(self.planificacion('RECEPCION_TERRAMAR', empresa_id=1)),
            'RECEPCION',
        )

    def test_filtro_de_template_entrega_etiqueta_para_datatable_y_exportacion(self):
        planificacion = self.planificacion('RECEPCION_NEW_JERSEY_P1_CON_CALIDAD')
        celda = Template('{% load planificacion_presentacion %}<th>{{ p|tipo_planificacion_visible }}</th>').render(
            Context({'p': planificacion}),
        )
        self.assertEqual(celda, '<th>RECEPCIÓN - NEW JERSEY</th>')
