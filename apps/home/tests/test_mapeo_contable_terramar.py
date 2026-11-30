from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from apps.home.general_postgres import (
    descripcion_contable_flete, get_citacion_item_code,
)
from apps.home.models import CITACION_PROFORMA, PARAMETRO


class MapeoContableTerramarTests(SimpleTestCase):
    def test_empresa_1_clasifica_por_operacion_sin_sobrescribir_tipo_flete(self):
        casos = (
            ('DESPACHO', 'Plano', 'FLETE NACIONAL'),
            ('DESPACHO', 'Cortina', 'FLETE NACIONAL'),
            ('RECEPCION', None, 'FLETE NACIONAL POR COSTEAR'),
        )
        for operacion, tipo_flete, esperado in casos:
            with self.subTest(operacion=operacion, tipo_flete=tipo_flete):
                self.assertEqual(
                    descripcion_contable_flete(tipo_flete, 1, operacion),
                    esperado,
                )

    def test_empresa_2_conserva_resolucion_por_descripcion(self):
        self.assertEqual(
            descripcion_contable_flete('Flete con contrato', 2, 'DESPACHO'),
            'Flete con contrato',
        )

    def test_citacion_proforma_entrega_tipo_operacional_y_operacion_al_resolvedor(self):
        linea = SimpleNamespace(
            EP_NID_id=1,
            CIP_BREGLA_MENSUAL=True,
            CI_NID=SimpleNamespace(
                CI_CTIPO='DESPACHO',
                CI_CTIPO_FLETE='Plano',
            ),
        )
        with patch(
            'apps.home.models.get_citacion_item_code',
            return_value=('FLT002', '50102001'),
        ) as resolver:
            self.assertEqual(
                CITACION_PROFORMA.GET_ITEM_CODE(linea),
                ('FLT002', '50102001'),
            )

        resolver.assert_called_once_with('Plano', 1, 'DESPACHO')

    def test_resolvedor_consulta_parametro_y_retorna_cuentas_configuradas(self):
        casos = (
            ('Plano', 'DESPACHO', 'FLETE NACIONAL', ('FLT002', '50102001')),
            (None, 'RECEPCION', 'FLETE NACIONAL POR COSTEAR', ('FLT001', '10103005')),
        )
        for tipo_flete, operacion, concepto, esperado in casos:
            with self.subTest(operacion=operacion, tipo_flete=tipo_flete):
                queryset = MagicMock()
                queryset.annotate.return_value.filter.return_value.values_list.return_value.distinct.return_value.__getitem__.return_value = [esperado]
                with patch.object(
                    PARAMETRO.objects, 'filter', return_value=queryset,
                ) as filtro:
                    resultado = get_citacion_item_code(
                        tipo_flete, 1, operacion,
                    )

                self.assertEqual(resultado, esperado)
                filtro.assert_called_once_with(
                    PM_CGRUPO='TIPO_FLETE', PM_NVALOR1=1,
                )
                queryset.annotate.return_value.filter.assert_called_once_with(
                    descripcion_normalizada=concepto,
                )

    def test_linea_no_mensual_conserva_resolucion_legacy(self):
        linea = SimpleNamespace(
            EP_NID_id=1,
            CIP_BREGLA_MENSUAL=False,
            CI_NID=SimpleNamespace(
                CI_CTIPO='DESPACHO',
                CI_CTIPO_FLETE='Flete legado',
            ),
        )
        with patch(
            'apps.home.models.get_citacion_item_code',
            return_value=('LEGACY', 'CUENTA-LEGACY'),
        ) as resolver:
            CITACION_PROFORMA.GET_ITEM_CODE(linea)

        resolver.assert_called_once_with('Flete legado', 1, None)
