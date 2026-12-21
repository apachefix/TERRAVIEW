"""Fuente explícita de Lote / Contenedor en revisión y consumidores SAP."""
import json
from unittest.mock import patch
from django.test import SimpleTestCase, TestCase, override_settings
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.home.services.apertura_lote import CAMPO_CONTENEDOR_REVISION
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as fixture
from apps.home import views, sap_recepcion_new_jersey as nj
from apps.home.services import apertura_lote_new_jersey as apertura_nj
from apps.home.tests import test_new_jersey_ingreso_unificado as fixture_nj


class ContenedorRevisionPayloadTests(SimpleTestCase):
    setUp = fixture.DraftRecepcionEstanqueSbhUdfTests.setUp
    _mocks = fixture.DraftRecepcionEstanqueSbhUdfTests._mocks
    preview = fixture.DraftRecepcionEstanqueSbhUdfTests.preview

    def test_payload_y_snapshot_solo_toman_contenedor_explicito(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.CDO_CBL_CONTENEDOR = 'contenedor2'
        obtener_lote = sap.get_batch_number_from_citation
        for valor in ('', 'CONT-REVISION', ''):
            with self.subTest(valor=valor), self._mocks(), patch.object(sap, '_dato_valor',
                side_effect=lambda c, code: {
                    sap.CAMPO_PESO_INFORMADO_GUIA: '24000',
                    CAMPO_CONTENEDOR_REVISION: json.dumps({'lote_contenedor': valor}),
                    'AR_LOTE_CONTENEDOR': 'LOTE-HEREDADO',
                    'ING_LOTE_CONTENEDOR': 'CONT-HEREDADO',
                }.get(code, '')):
                snapshot = sap.resolver_datos_ingreso_mercaderia_sbh(self.citacion, self.detalle)
                self.assertEqual(snapshot['recepcion']['contenedor'], valor)
                self.assertEqual(obtener_lote(self.citacion), valor)
                preview = self.preview()
                self.assertTrue(preview['payload'], preview['errors'])
                self.assertEqual(preview['source_data']['batch_number'], valor)
                self.assertEqual(preview['source_data']['contenedor_revision'], valor)
                self.assertNotIn('contenedor2', json.dumps(preview['payload']))
                self.assertNotIn('HEREDADO', json.dumps(preview['payload']))

    def test_seleccion_linea_no_recurre_a_planificacion_ni_bl(self):
        pedido = {'DocumentLines': [
            {'LineNum': 0, 'ItemCode': 'OTRO', 'U_NXContenedor': 'contenedor2'},
            {'LineNum': 1, 'ItemCode': 'SKU', 'U_NXContenedor': 'CONT-REVISION'},
        ]}
        base = {'item_code': 'SKU', 'detalle_bl': 'contenedor2',
                'ar_bl_validado': 'contenedor2', 'ing_bl': 'contenedor2'}
        for valor in ('', 'CONT-REVISION'):
            with self.subTest(valor=valor):
                linea, _ = sap.find_matching_purchase_order_line(pedido, dict(base, contenedor_revision=valor))
                self.assertEqual(linea['LineNum'], 1)

    def test_apertura_sin_revision_tampoco_hereda(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.CDO_CBL_CONTENEDOR = 'contenedor2'
        with self._mocks():
            snapshot = sap.resolver_datos_ingreso_mercaderia_sbh(self.citacion, self.detalle)
            self.assertEqual(snapshot['recepcion']['contenedor'], '')
            self.assertEqual(self.preview()['source_data']['batch_number'], '')

    def test_sin_apertura_conserva_fuente_anterior(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.CDO_CBL_CONTENEDOR = 'CONT-PLAN'
        with self._mocks():
            snapshot = sap.resolver_datos_ingreso_mercaderia_sbh(self.citacion, self.detalle)
            self.assertEqual(snapshot['recepcion']['contenedor'], 'CONT-PLAN')



@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH')
class ContenedorRevisionNewJerseyTests(TestCase):
    setUpTestData = classmethod(fixture_nj.IngresoUnificadoNewJerseyTests.setUpTestData.__func__)
    setUp = fixture_nj.IngresoUnificadoNewJerseyTests.setUp
    crear_citacion = fixture_nj.IngresoUnificadoNewJerseyTests.crear_citacion
    sap_get = fixture_nj.IngresoUnificadoNewJerseyTests.sap_get
    sap_post = fixture_nj.IngresoUnificadoNewJerseyTests.sap_post
    datos = fixture_nj.IngresoUnificadoNewJerseyTests.datos
    etapa_cd = fixture_nj.IngresoUnificadoNewJerseyTests.etapa_cd

    def test_udf_solo_usan_revision_y_conservan_lotes_de_apertura(self):
        self.secuencia.SE_CCODIGO = views.SECUENCIA_RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD
        self.secuencia.save()
        detalle = self.citacion.detalle_operacional
        detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        detalle.CDO_CBL_CONTENEDOR = 'contenedor2'
        detalle.save()
        original = json.dumps(apertura_nj.cargar(self.citacion), sort_keys=True)
        batches = None
        for valor in ('', 'CONT-REVISION', ''):
            with self.subTest(valor=valor):
                views.guardar_dato_operacion_codigo(self.citacion, CAMPO_CONTENEDOR_REVISION,
                    json.dumps({'lote_contenedor': valor}), self.actor)
                preview = nj.build_purchase_delivery_note_new_jersey_p1(self.citacion)
                self.assertTrue(preview['ready_for_post'], preview['errors'])
                linea = preview['payload']['DocumentLines'][0]
                self.assertEqual(linea.get('U_CONTAINER', ''), valor)
                self.assertEqual(linea.get('U_NXContenedor', ''), valor)
                self.assertNotIn('contenedor2', json.dumps(preview['payload']))
                if batches is None:
                    batches = linea['BatchNumbers']
                self.assertEqual(linea['BatchNumbers'], batches)
                self.assertEqual(json.dumps(apertura_nj.cargar(self.citacion), sort_keys=True), original)
        self.sap_client.post_purchase_delivery_note.assert_not_called()
