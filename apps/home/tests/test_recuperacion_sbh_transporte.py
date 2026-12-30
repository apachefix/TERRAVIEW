"""Transporte histórico de SBH. Sólo la comparación previa admite el nombre nulo."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.home.services import recuperacion_sbh as recuperacion, sbh_transporte


CAMPO_NOMBRE = 'U_NXNombreTransporte'
NOMBRE_CONFIRMADO = 'LOGISTICA & TRANSPORTE PASCAL LTDA'


class TransporteRecuperacionSBHTests(SimpleTestCase):
    def setUp(self):
        self.cabecera = {campo: 'VALOR-' + campo for campo in sbh_transporte.CAMPOS_SAP}
        self.cabecera[CAMPO_NOMBRE] = NOMBRE_CONFIRMADO
        self.inicial = {
            **self.cabecera,
            'DocumentLines': [{
                'BaseType': 22, 'BaseEntry': 7657, 'BaseLine': 1,
                'ItemCode': '800099', 'WarehouseCode': 'TK01',
            }],
        }
        self.registro = SimpleNamespace(
            pk=108, CI_NID_id=40397, CI_NID=SimpleNamespace(EP_NID_id=2),
            preparacion={
                'borrador_payload': self.inicial,
                'borrador_docentry': 3646,
                recuperacion.MARCA: {
                    'cita': 40397, 'intento': 108, 'empresa': 2, 'borrador': 3646,
                    'objetivo': 0, 'sap': {'linea': 1, 'base': 0},
                    'creacion': recuperacion.servicio.huella(self.inicial),
                },
            },
        )
        self.draft = {**self.cabecera, 'DocEntry': 3646, CAMPO_NOMBRE: None}
        vigente = patch.object(sbh_transporte, 'cabecera', return_value=self.cabecera)
        vigente.start()
        self.addCleanup(vigente.stop)

    def verificar_previo(self):
        campos = recuperacion.transporte_previo(self.registro, self.draft, self.cabecera)
        sbh_transporte.verificar_borrador(self.draft, campos)

    def test_null_previo_no_altera_el_patch_ni_relaja_la_relectura(self):
        antes = deepcopy(self.registro.preparacion)
        self.verificar_previo()
        self.assertIsNone(self.draft[CAMPO_NOMBRE])
        self.assertEqual(self.registro.preparacion, antes)
        self.assertEqual(self.cabecera[CAMPO_NOMBRE], NOMBRE_CONFIRMADO)
        with self.assertRaises(sbh_transporte.VerificacionTransporteError):
            sbh_transporte.verificar_borrador(self.draft, self.cabecera)
        self.draft[CAMPO_NOMBRE] = NOMBRE_CONFIRMADO
        sbh_transporte.verificar_borrador(self.draft, self.cabecera)

    def test_los_otros_campos_son_obligatorios_aunque_falte_el_nombre(self):
        for campo in sbh_transporte.CAMPOS_SAP:
            if campo == CAMPO_NOMBRE:
                continue
            with self.subTest(campo=campo), patch.dict(self.draft, {campo: 'OTRO'}):
                with self.assertRaises(sbh_transporte.VerificacionTransporteError) as error:
                    self.verificar_previo()
                self.assertEqual(error.exception.campos, [campo])

    def test_no_admite_un_nombre_ajeno_vacio_ni_un_get_incompleto(self):
        for nombre in ('OTRA EMPRESA', '', ' '):
            with self.subTest(nombre=nombre), patch.dict(self.draft, {CAMPO_NOMBRE: nombre}):
                with self.assertRaises(sbh_transporte.VerificacionTransporteError):
                    self.verificar_previo()
        self.draft.pop(CAMPO_NOMBRE)
        with self.assertRaises(sbh_transporte.VerificacionTransporteError):
            self.verificar_previo()

    def test_cambios_en_cualquiera_de_las_tres_fuentes_bloquean(self):
        for fuente in ('post', 'cabecera', 'cierre'):
            with self.subTest(fuente=fuente):
                registro = deepcopy(self.registro)
                operativa = self.cabecera.copy()
                cierre = self.cabecera.copy()
                original = registro.preparacion['borrador_payload']
                {'post': original, 'cabecera': operativa, 'cierre': cierre}[fuente][CAMPO_NOMBRE] = 'OTRA'
                registro.preparacion[recuperacion.MARCA]['creacion'] = recuperacion.servicio.huella(original)
                with patch.object(sbh_transporte, 'cabecera', return_value=operativa), self.assertRaises(ValueError):
                    recuperacion.transporte_previo(registro, self.draft, cierre)

    def test_no_se_extiende_a_otro_caso_intento_empresa_o_borrador(self):
        for campo, valor in (('CI_NID_id', 40395), ('pk', 107), ('CI_NID', SimpleNamespace(EP_NID_id=1))):
            with self.subTest(campo=campo), patch.object(self.registro, campo, valor), self.assertRaises(ValueError):
                self.verificar_previo()
        with patch.dict(self.draft, DocEntry=3642), self.assertRaises(ValueError):
            self.verificar_previo()
        del self.registro.preparacion[recuperacion.MARCA]
        with self.assertRaises(sbh_transporte.VerificacionTransporteError):
            self.verificar_previo()
