from django.template.loader import get_template
from django.test import SimpleTestCase


class ProformaHistoricoPresentacionTests(SimpleTestCase):
    def test_historico_identifica_docnum_como_oc_para_facturar(self):
        fuente = get_template(
            'home/PROFORMA/proforma_mensual_historico.html'
        ).template.source

        self.assertIn('N° OC SAP PARA FACTURAR', fuente)
        self.assertIn('OC SAP #{{ proforma.PRO_DOC_NUM }}', fuente)
        self.assertIn(
            'Para facturación, informar el N° OC SAP indicado en esta columna.',
            fuente,
        )
        self.assertNotIn('<th>DocNum</th>', fuente)

    def test_filtro_conserva_campo_y_aclara_identificadores_sap(self):
        fuente = get_template(
            'home/PROFORMA/proforma_mensual_historico.html'
        ).template.source

        self.assertIn('<label>N° OC SAP / DocEntry</label>', fuente)
        self.assertIn('name="doc_sap"', fuente)
        self.assertIn('placeholder="Ej: 8932"', fuente)

    def test_detalle_prioriza_docnum_y_deja_docentry_secundario(self):
        fuente = get_template(
            'home/PROFORMA/proforma_terramar_detalle.html'
        ).template.source

        self.assertIn(
            'N° OC SAP PARA FACTURAR: <span class="h5 mb-0">'
            '{{ proforma.PRO_DOC_NUM }}',
            fuente,
        )
        self.assertIn(
            'DocEntry SAP: {{ proforma.PRO_DOC_ENTRY|default:"-" }}',
            fuente,
        )
