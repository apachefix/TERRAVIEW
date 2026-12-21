"""BL capturado en revision, vacio autoritativo y payload SAP simulado."""
import json
from unittest.mock import patch
from django.test import SimpleTestCase
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.home.services.apertura_lote import CAMPO_BL_REVISION
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as fixture


class BlRevisionPayloadTests(SimpleTestCase):
    setUp = fixture.DraftRecepcionEstanqueSbhUdfTests.setUp
    _mocks = fixture.DraftRecepcionEstanqueSbhUdfTests._mocks
    preview = fixture.DraftRecepcionEstanqueSbhUdfTests.preview

    def test_payload_usa_solo_bl_revision_incluso_vacio(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.CDO_CBL_CONTENEDOR = 'contenedor2'
        for bl in ('', 'BL-EXPLICITO', ''):
            with self.subTest(bl=bl), self._mocks(), patch.object(
                sap, '_dato_valor', side_effect=lambda c, code: {
                    sap.CAMPO_PESO_INFORMADO_GUIA: '24000',
                    CAMPO_BL_REVISION: json.dumps({'bl': bl}),
                    'ING_BL': 'BL-HEREDADO-INGRESO',
                    'AR_BL_VALIDADO': 'BL-HEREDADO-VALIDACION',
                }.get(code, ''),
            ):
                preview = self.preview()
                self.assertTrue(preview['payload'], preview['errors'])
                payload = preview['payload']
                if bl:
                    self.assertEqual(payload['U_HCO_BL'], bl)
                else:
                    self.assertNotIn('U_HCO_BL', payload)
                self.assertNotIn('U_BL', payload['DocumentLines'][0])
                documental = preview['source_data']['datos_documentales']
                self.assertEqual(documental['bl'], bl)
                self.assertNotIn('BL-HEREDADO', json.dumps(payload))
                self.assertNotIn('contenedor2', json.dumps(payload))

    def test_sin_revision_no_hereda_bl_planificacion_en_apertura(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        with self._mocks():
            preview = self.preview()
        self.assertTrue(preview['payload'], preview['errors'])
        self.assertNotIn('U_HCO_BL', preview['payload'])

    def test_resolver_compartido_y_estanque_respetan_vacio_explicito(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        with self._mocks(), patch.object(sap, '_dato_valor',
            side_effect=lambda c, code: json.dumps({'bl': ''}) if code == CAMPO_BL_REVISION else 'BL-HEREDADO'):
            for resolver in (sap.resolver_datos_documentales_recepcion,
                             sap.resolver_datos_documentales_estanque_sbh):
                datos = resolver(self.citacion, self.detalle)
                self.assertEqual(datos['bl'], '')
                self.assertEqual(datos['bl_documental'], '')

    def test_sin_apertura_conserva_bl_habitual(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        with self._mocks():
            self.assertEqual(self.preview()['payload']['U_HCO_BL'], 'BL patio')
