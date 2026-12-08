"""Lectura y escritura comparten destino; las empresas quedan separadas."""
from django.test import SimpleTestCase

from apps.home import sap_di_api, sap_di_proforma
from apps.home.tests.test_sap_empresa_aislamiento import configured, configuration
from apps.integrations.sap_b1.service_layer_probe import load_config


class SapReadWriteConfigurationSeparationTestCase(SimpleTestCase):
    def test_terramar_prod_y_sbh_qa_son_independientes_en_di(self):
        with configured():
            self.assertEqual(sap_di_proforma.get_sap_di_config(1).environment, 'PROD')
            self.assertEqual(sap_di_proforma.get_sap_di_config(2).environment, 'QA')

    def test_qa_rechaza_base_productiva_para_lectura_y_escritura(self):
        values = configuration()
        values['SAP_SBH_COMPANY_DB'] = 'SBO_SBH_USD'
        with configured(values):
            with self.assertRaisesRegex(sap_di_proforma.SapDiApiError, 'SBO_TST_SBH_USD'):
                sap_di_proforma.get_sap_di_config(2)
            with self.assertRaisesRegex(sap_di_api.SapDiApiError, 'SBO_TST_SBH_USD'):
                sap_di_api._load_config(2)

    def test_hana_y_service_layer_comparten_destino_por_empresa(self):
        with configured():
            for empresa in (1, 2):
                self.assertEqual(sap_di_api._load_config(empresa)['CompanyDB'],
                                 load_config(empresa, for_write=True).company_db)

    def test_cambiar_ambiente_global_no_altera_destinos_hana(self):
        values = configuration()
        with configured(values):
            before = [sap_di_api._load_config(empresa) for empresa in (1, 2)]
            values['SAP_ENVIRONMENT'] = 'QA'
            after = [sap_di_api._load_config(empresa) for empresa in (1, 2)]
        self.assertEqual(before, after)
        self.assertEqual(before[0]['CompanyDB'], 'SBOTERRACHILE')
        self.assertEqual(before[1]['CompanyDB'], 'SBO_TST_SBH_USD')
