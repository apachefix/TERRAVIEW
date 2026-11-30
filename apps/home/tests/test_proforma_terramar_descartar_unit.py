from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import get_template, render_to_string
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.home.services.proforma_terramar import (
    OPERACION_DESCARTAR_CITACION,
    proforma_editable,
)


class ProformaTerramarDescartarUnitTests(SimpleTestCase):
    def _proforma(self, estado='CREADO', borrador=True, doc_entry=None):
        return SimpleNamespace(
            pk=1304,
            EP_NID_id=1,
            EP_NID='TERRAMAR CHILE',
            SN_NID='TRANSPORTE PRUEBA',
            PRO_CESTADO=estado,
            PRO_BBORRADOR=borrador,
            PRO_DOC_ENTRY=doc_entry,
            PRO_DOC_NUM=None,
            PRO_CTIPO='DESPACHO',
            PRO_FPERIODO_INICIO=date(2026, 11, 1),
            PRO_FPERIODO_FIN=date(2026, 11, 30),
        )

    def _contexto_pdf(self, categoria):
        es_flete = categoria == 'FLETE'
        fila = {
            'citacion': SimpleNamespace(pk=38906, CI_CTIPO='DESPACHO'),
            'guia': '40962',
            'patente': 'ABCD12',
            'conductor': 'Conductor prueba',
            'ruta': 'Ruta prueba',
            'asociacion': SimpleNamespace(CIP_NSUBTOTAL=Decimal('154345')),
            'extras': [],
            'total_extras': Decimal('0'),
        }
        return {
            'proforma': self._proforma(),
            'categoria': categoria,
            'es_flete': es_flete,
            'citaciones': [fila],
            'generado': timezone.now(),
            'usuario': 'tester',
            'totales_pdf': {
                'subtotal_transporte': Decimal('154345'),
                'extras_ingreso': Decimal('0'),
                'extras_descuento': Decimal('0'),
                'subtotal': Decimal('154345') if es_flete else Decimal('0'),
                'iva': Decimal('29325.55') if es_flete else Decimal('0'),
                'total': Decimal('183670.55') if es_flete else Decimal('0'),
            },
        }

    def test_estado_editable_real_es_creado_borrador_sin_documento_sap(self):
        self.assertTrue(proforma_editable(self._proforma()))
        self.assertFalse(proforma_editable(self._proforma(estado='APROBADO')))
        self.assertFalse(proforma_editable(self._proforma(estado='AUTORIZADO', borrador=False)))
        self.assertFalse(proforma_editable(self._proforma(doc_entry=123)))

    def test_interfaz_incluye_boton_y_confirmacion_sweetalert(self):
        fuente = get_template('home/PROFORMA/proforma_terramar_detalle.html').template.source
        self.assertIn('proforma_terramar_descartar_citacion', fuente)
        self.assertIn('btn-outline-danger', fuente)
        self.assertIn('Swal.fire', fuente)
        self.assertIn('Sí, descartar', fuente)
        self.assertIn('Esta acción no elimina la citación operacional.', fuente)

    def test_pdf_flete_y_extras_muestran_misma_guia(self):
        for categoria in ('FLETE', 'EXTRAS'):
            with self.subTest(categoria=categoria):
                html = render_to_string(
                    'home/PROFORMA/proforma_terramar_borrador_pdf.html',
                    self._contexto_pdf(categoria),
                )
                self.assertIn('Citación #38906', html)
                self.assertIn('Guía 40962', html)
                if categoria == 'FLETE':
                    self.assertIn('Guía/documento', html)

    def test_ruta_post_y_codigo_auditoria_caben_en_modelo(self):
        self.assertEqual(
            reverse('proforma_terramar_descartar_citacion', args=[1304, 38906]),
            '/proformas/terramar/1304/citaciones/38906/descartar/',
        )
        self.assertLessEqual(len(OPERACION_DESCARTAR_CITACION), 24)
