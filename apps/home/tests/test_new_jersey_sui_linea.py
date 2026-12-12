"""SUI confirmado en PDN1, compatibilidad de intenciones y bloqueo sin otro POST."""
import copy

from django.test import TestCase, override_settings

from apps.home import sap_recepcion_new_jersey as sap
from apps.home.models import DATO_OPERACION
from apps.home.services import apertura_lote_new_jersey as apertura
from apps.home.tests import test_new_jersey_contenedor_conciliacion as fixture


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH')
class SuiLineaNewJerseyTests(TestCase):
    setUpTestData = classmethod(fixture.ContenedorConciliacionNewJerseyTests.setUpTestData.__func__)
    setUp = fixture.ContenedorConciliacionNewJerseyTests.setUp
    crear_citacion = fixture.ContenedorConciliacionNewJerseyTests.crear_citacion
    sap_get = fixture.ContenedorConciliacionNewJerseyTests.sap_get
    sap_post = fixture.ContenedorConciliacionNewJerseyTests.sap_post
    datos = fixture.ContenedorConciliacionNewJerseyTests.datos
    etapa_cd = fixture.ContenedorConciliacionNewJerseyTests.etapa_cd
    enviar = fixture.ContenedorConciliacionNewJerseyTests.enviar
    respuesta_con_docnum = fixture.ContenedorConciliacionNewJerseyTests.respuesta_con_docnum

    def test_nuevo_payload_solo_sui_confirmado_en_linea(self):
        resultado = self.enviar()
        self.assertTrue(resultado['success'], resultado)
        linea = self.posted['DocumentLines'][0]
        self.assertEqual(linea['U_SUI'], 'SUI-QA')  # El snapshot documental contiene SUI-GUIA.
        self.assertEqual(linea['Quantity'], 20)
        self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10, 10])
        for lote in linea['BatchNumbers']:
            self.assertNotIn('U_SUI', lote)
            for campo in ('BatchNumber', 'ManufacturingDate', 'ExpiryDate', 'U_ItemSerna', 'BaseLineNumber'):
                self.assertIn(campo, lote)

    def test_sui_sin_confirmar_no_envia(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.comun.CAMPO_SUI_CONFIRMADO).delete()
        self.assertFalse(self.enviar()['success'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_linea_correcta_y_todos_lotes_nulos_confirma_sin_segundo_post(self):
        def cambiar(doc):
            for lote in doc['DocumentLines'][0]['BatchNumbers']:
                lote['U_SUI'] = None
        self.respuesta_con_docnum(cambiar=cambiar)
        self.assertTrue(self.enviar()['success'])
        self.assertTrue(self.enviar()['reused'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_linea_faltante_o_distinta_bloquea_aunque_lotes_tengan_sui(self):
        for valor in (None, 'OTRO-SUI'):
            with self.subTest(valor=valor):
                def cambiar(doc):
                    doc['DocumentLines'][0]['U_SUI'] = valor
                    for lote in doc['DocumentLines'][0]['BatchNumbers']:
                        lote['U_SUI'] = 'SUI-QA'
                self.respuesta_con_docnum(cambiar=cambiar)
                resultado = self.enviar()
                self.assertFalse(resultado['success'])
                self.assertIn({'campo': 'DocumentLines[0].U_SUI', 'esperado': 'SUI-QA', 'recibido': valor}, resultado['diferencias'])
                self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['outcome_unknown'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def intencion_anterior(self, valores, sui_linea=None):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        linea = payload['DocumentLines'][0]
        linea.pop('U_SUI')
        if sui_linea is not None:
            linea['U_SUI'] = sui_linea
        for lote, valor in zip(linea['BatchNumbers'], valores):
            if valor is not None:
                lote['U_SUI'] = valor
        self.posted = copy.deepcopy(payload)
        sap._guardar_log(self.citacion, self.cd, payload, success=False, outcome_unknown=True, company_db='QA')
        return payload

    def test_historico_sui_unico_en_lotes_valida_linea_y_no_reescribe_intencion(self):
        self.intencion_anterior(['66987', '66987'])
        def cambiar(doc):
            doc['DocumentLines'][0]['U_SUI'] = '66987'
            for lote in doc['DocumentLines'][0]['BatchNumbers']:
                lote['U_SUI'] = None
        self.respuesta_con_docnum(cambiar=cambiar)
        resultado = self.enviar()
        self.assertTrue(resultado['success'], resultado)
        self.assertIn('SUI único enviado en los lotes', resultado['advertencias'][-1])
        original = resultado['status']['request_json']['DocumentLines'][0]
        self.assertNotIn('U_SUI', original)
        self.assertEqual([b['U_SUI'] for b in original['BatchNumbers']], ['66987', '66987'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_historico_sui_unico_bloquea_linea_vacia(self):
        self.intencion_anterior(['66987', '66987'])
        def cambiar(doc):
            doc['DocumentLines'][0]['U_SUI'] = None
        self.respuesta_con_docnum(cambiar=cambiar)
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertIn({'campo': 'DocumentLines[0].U_SUI', 'esperado': '66987', 'recibido': None}, resultado['diferencias'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_historico_sui_ambiguo_no_confirma(self):
        self.intencion_anterior(['A', 'B'])
        self.respuesta_con_docnum(cambiar=lambda doc: doc['DocumentLines'][0].update(U_SUI='A'))
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['diferencias'][0]['campo'], 'intencion.DocumentLines[0].U_SUI')
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_historico_sui_parcial_o_ausente_no_se_inventa(self):
        payload = self.intencion_anterior(['A', None])
        doc = {**copy.deepcopy(payload), 'DocEntry': 991, 'DocNum': 1001}
        doc['DocumentLines'][0]['U_SUI'] = 'A'
        for valores in (['A', None], [None, None]):
            esperado = copy.deepcopy(payload)
            for lote, valor in zip(esperado['DocumentLines'][0]['BatchNumbers'], valores):
                lote.pop('U_SUI', None)
                if valor is not None:
                    lote['U_SUI'] = valor
            self.assertTrue(any(d['campo'] == 'intencion.DocumentLines[0].U_SUI'
                for d in sap._diferencias_documento(doc, esperado, citacion=self.citacion)))

    def test_historico_linea_y_lotes_contradictorios_bloquea(self):
        self.intencion_anterior(['LOTES', 'LOTES'], sui_linea='LINEA')
        self.respuesta_con_docnum()
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['diferencias'][0]['campo'], 'intencion.DocumentLines[0].U_SUI')
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_historico_varias_lineas_resuelve_cada_sui_por_separado(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        segunda = copy.deepcopy(payload['DocumentLines'][0])
        segunda['BaseLine'] = 1
        payload['DocumentLines'].append(segunda)
        for linea, sui in zip(payload['DocumentLines'], ('PRIMERO', 'SEGUNDO')):
            linea.pop('U_SUI')
            for lote in linea['BatchNumbers']:
                lote['U_SUI'] = sui
        doc = {**copy.deepcopy(payload), 'DocEntry': 991}
        for linea, sui in zip(doc['DocumentLines'], ('PRIMERO', 'SEGUNDO')):
            linea['U_SUI'] = sui
            for lote in linea['BatchNumbers']:
                lote['U_SUI'] = None
        self.assertFalse(sap._diferencias_documento(doc, payload, citacion=self.citacion))
        doc['DocumentLines'][1]['U_SUI'] = 'PRIMERO'
        self.assertIn('DocumentLines[1].U_SUI', [d['campo'] for d in sap._diferencias_documento(doc, payload, citacion=self.citacion)])
