from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import CITACION, CITACION_EXTRA, EXTRA, PROFORMA
from apps.home.services.extras_combustible import (
    MENSAJE_EXTRA_COMBUSTIBLE_NO_PERMITIDO,
    debe_bloquear_extra_combustible,
    filtrar_extras_permitidos,
)
from apps.home.services.proforma_mensual import acumular_extras_pendientes


class QueryList(list):
    def exists(self):
        return bool(self)


class BloqueoExtrasCombustibleTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @staticmethod
    def citacion(fecha, empresa_id=1):
        return SimpleNamespace(
            id=9001,
            EP_NID_id=empresa_id,
            EP_NID=SimpleNamespace(id=empresa_id),
            CI_FFECHACITACION=timezone.make_aware(fecha),
            CI_CTIPO='DESPACHO',
        )

    @staticmethod
    def extra(nombre):
        return SimpleNamespace(id=17, EXT_CNOMBRE=nombre, EXT_BINGRESO=True)

    def test_empresa_1_desde_corte_bloquea_ambos_conceptos(self):
        citacion = self.citacion(datetime(2026, 11, 12, 0, 0))
        for nombre in (
            'AJUSTE POR VARIACION PRECIO PETROLEO',
            'ASIGNACION VARIACION COMBUSTIBLE',
        ):
            with self.subTest(nombre=nombre):
                self.assertTrue(
                    debe_bloquear_extra_combustible(citacion, self.extra(nombre))
                )

    def test_historico_empresa_2_y_extra_normal_conservan_comportamiento(self):
        combustible = self.extra('ASIGNACION VARIACION COMBUSTIBLE')
        historica = self.citacion(datetime(2026, 11, 11, 23, 59))
        empresa_2 = self.citacion(datetime(2026, 11, 12, 0, 0), empresa_id=2)
        normal = self.extra('SOBRESTADIA')

        self.assertFalse(debe_bloquear_extra_combustible(historica, combustible))
        self.assertFalse(debe_bloquear_extra_combustible(empresa_2, combustible))
        self.assertFalse(debe_bloquear_extra_combustible(
            self.citacion(datetime(2026, 11, 12, 0, 0)), normal,
        ))

    def test_selector_legacy_oculta_solo_combustible_bloqueado(self):
        citacion = self.citacion(datetime(2026, 11, 12, 8, 0))
        combustible = self.extra('  asignacion   variacion combustible ')
        sobrestadia = self.extra('SOBRESTADIA')

        self.assertEqual(
            filtrar_extras_permitidos(citacion, [combustible, sobrestadia]),
            [sobrestadia],
        )

    def test_endpoint_legacy_no_crea_citacion_extra_combustible(self):
        citacion = self.citacion(datetime(2026, 11, 12, 8, 0))
        request = self.factory.post('/ajax_addone_extra/9001', {
            'EXT_NID': '17', 'CIE_NVALOR': '1000', 'CIE_CCOMENTARIO': '',
        })
        request.user = SimpleNamespace(id=10)

        for nombre in (
            'AJUSTE POR VARIACION PRECIO PETROLEO',
            'ASIGNACION VARIACION COMBUSTIBLE',
        ):
            with self.subTest(nombre=nombre), patch.object(
                views.CITACION.objects, 'get', return_value=citacion,
            ), patch.object(
                views.EXTRA.objects, 'get', return_value=self.extra(nombre),
            ), patch.object(
                views.CITACION_EXTRA.objects, 'create',
            ) as crear, patch.object(views.messages, 'error') as error:
                respuesta = views.ajax_addone_extra(request, citacion.id)

            self.assertEqual(respuesta.status_code, 302)
            crear.assert_not_called()
            error.assert_called_once_with(
                request, MENSAJE_EXTRA_COMBUSTIBLE_NO_PERMITIDO,
            )

    def test_endpoint_legacy_mantiene_sobrestadia(self):
        citacion = self.citacion(datetime(2026, 11, 12, 8, 0))
        request = self.factory.post('/ajax_addone_extra/9001', {
            'EXT_NID': '2', 'CIE_NVALOR': '1000', 'CIE_CCOMENTARIO': '',
        })
        request.user = SimpleNamespace(id=10)

        with patch.object(
            views.CITACION.objects, 'get', return_value=citacion,
        ), patch.object(
            views.EXTRA.objects, 'get', return_value=self.extra('SOBRESTADIA'),
        ), patch.object(
            views.CITACION_EXTRA.objects, 'create',
        ) as crear, patch.object(views.messages, 'success'):
            respuesta = views.ajax_addone_extra(request, citacion.id)

        self.assertEqual(respuesta.status_code, 302)
        crear.assert_called_once()

    def test_acumulacion_mensual_no_promueve_combustible_productivo(self):
        citacion = CITACION(
            id=9001, EP_NID_id=1,
            CI_FFECHACITACION=timezone.make_aware(datetime(2026, 11, 12, 8, 0)),
            CI_CTIPO='DESPACHO',
        )
        concepto = EXTRA(
            id=17, EP_NID_id=1,
            EXT_CNOMBRE='ASIGNACION VARIACION COMBUSTIBLE',
        )
        pendiente = CITACION_EXTRA(
            id=3101, EP_NID_id=1, CI_NID=citacion, EXT_NID=concepto,
            CIE_NVALOR=1000, CIE_BINGRESO=True,
        )
        raiz = MagicMock()
        raiz.filter.return_value.select_related.return_value.annotate.return_value.filter.return_value.order_by.return_value = [pendiente]

        with patch.object(
            CITACION_EXTRA.objects, 'select_for_update', return_value=raiz,
        ), patch(
            'apps.home.services.proforma_mensual.obtener_o_crear_borrador_extras'
        ) as crear_borrador, patch(
            'apps.home.services.proforma_mensual.EXTRA_PROFORMA.objects.bulk_create'
        ) as crear_snapshots:
            resultado = acumular_extras_pendientes(
                user=SimpleNamespace(id=10), citacion_ids=[9001],
                empresa_id=1, transporte_id=100, tipo='DESPACHO',
                inicio=datetime(2026, 11, 1).date(),
                fin=datetime(2026, 11, 30).date(),
            )

        self.assertIsNone(resultado)
        crear_borrador.assert_not_called()
        crear_snapshots.assert_not_called()

    def test_acumulacion_mensual_conserva_historico_anterior_al_corte(self):
        citacion = CITACION(
            id=34658, EP_NID_id=1,
            CI_FFECHACITACION=timezone.make_aware(datetime(2026, 4, 8, 11, 0)),
            CI_CTIPO='DESPACHO',
        )
        concepto = EXTRA(
            id=17, EP_NID_id=1,
            EXT_CNOMBRE='ASIGNACION VARIACION COMBUSTIBLE',
        )
        pendiente = CITACION_EXTRA(
            id=3101, EP_NID_id=1, CI_NID=citacion, EXT_NID=concepto,
            CIE_NVALOR=250800, CIE_BINGRESO=True,
        )
        proforma = PROFORMA(id=7001, EP_NID_id=1)
        raiz = MagicMock()
        raiz.filter.return_value.select_related.return_value.annotate.return_value.filter.return_value.order_by.return_value = [pendiente]

        with patch.object(
            CITACION_EXTRA.objects, 'select_for_update', return_value=raiz,
        ), patch(
            'apps.home.services.proforma_mensual.obtener_o_crear_borrador_extras',
            return_value=(proforma, True),
        ), patch(
            'apps.home.services.proforma_mensual.EXTRA_PROFORMA.objects.bulk_create'
        ) as crear_snapshots, patch(
            'apps.home.services.proforma_mensual.recalcular_totales'
        ):
            resultado = acumular_extras_pendientes(
                user=SimpleNamespace(id=10), citacion_ids=[34658],
                empresa_id=1, transporte_id=100, tipo='DESPACHO',
                inicio=datetime(2026, 4, 1).date(),
                fin=datetime(2026, 4, 30).date(),
            )

        self.assertIs(resultado, proforma)
        snapshots = crear_snapshots.call_args.args[0]
        self.assertEqual(len(snapshots), 1)
        self.assertIs(snapshots[0].CIE_NID, pendiente)

    def test_crear_oc_rechaza_antes_de_conectar_sap(self):
        citacion = self.citacion(datetime(2026, 11, 12, 8, 0))
        concepto = self.extra('ASIGNACION VARIACION COMBUSTIBLE')
        linea = SimpleNamespace(CIE_NID=SimpleNamespace(
            CI_NID=citacion, EXT_NID=concepto,
        ))
        proforma = SimpleNamespace(
            PRO_DOC_ENTRY=None, PRO_DOC_NUM=None,
            PRO_CTIPO='DESPACHO EXTRAS', PRO_BSOLOEXTRAS=True,
        )

        with patch.object(
            views.PROFORMA.objects, 'get', return_value=proforma,
        ), patch.object(
            views.CITACION_PROFORMA.objects, 'filter', return_value=QueryList(),
        ), patch.object(
            views.EXTRA_PROFORMA.objects, 'filter', return_value=QueryList([linea]),
        ), patch.object(
            views.LINEA_PROFORMA.objects, 'filter', return_value=QueryList(),
        ), patch.object(
            views, 'es_proforma_mensual_terramar', return_value=True,
        ), patch.object(
            views, 'categoria_proforma', return_value='EXTRAS',
        ), patch.object(views, 'sapConnect') as conectar:
            exito, mensaje = views.CREAR_OC(123)

        self.assertFalse(exito)
        self.assertIn('Variaciones de tarifa', mensaje)
        conectar.assert_not_called()
