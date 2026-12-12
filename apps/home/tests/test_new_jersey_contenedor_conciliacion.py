"""Mapeo y conciliación NJ P1: SQLite y SAP simulado, sin casos operacionales."""
import copy
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.home import sap_recepcion_new_jersey as sap
from apps.home.models import OPERACION_PLANTA_LOG
from apps.home.tests import test_new_jersey_ingreso_unificado as fixture


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH')
class ContenedorConciliacionNewJerseyTests(TestCase):
    setUpTestData = classmethod(fixture.IngresoUnificadoNewJerseyTests.setUpTestData.__func__)
    setUp = fixture.IngresoUnificadoNewJerseyTests.setUp
    crear_citacion = fixture.IngresoUnificadoNewJerseyTests.crear_citacion
    sap_get = fixture.IngresoUnificadoNewJerseyTests.sap_get
    sap_post = fixture.IngresoUnificadoNewJerseyTests.sap_post
    datos = fixture.IngresoUnificadoNewJerseyTests.datos
    etapa_cd = fixture.IngresoUnificadoNewJerseyTests.etapa_cd

    def enviar(self):
        return sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.cd)

    def respuesta_con_docnum(self, cambiar=None, candidatos=None):
        original = self.sap_get
        def get(path, *args):
            if path.startswith('PurchaseDeliveryNotes?') and candidatos is not None:
                return {'value': candidatos}
            resultado = original(path, *args)
            if path == 'PurchaseDeliveryNotes(991)':
                resultado['Reference1'] = str(resultado['DocNum'])
                resultado['Cancelled'] = 'tNO'
                if cambiar:
                    cambiar(resultado)
            return resultado
        self.sap_client.get_json.side_effect = get

    def test_nuevo_payload_ambos_udf_del_detalle_y_di_opcional(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = 'CONT-DETALLE'
        detalle.CDO_CDI = ''
        detalle.save()
        self.camion.CPA_CLOTE_CONTENEDOR = 'OTRO-PATIO'
        self.camion.CPA_CDI = ''
        self.camion.save()
        resolver = sap.technical.resolver_datos_ingreso_mercaderia_sbh
        with patch.object(sap.technical, 'resolver_datos_ingreso_mercaderia_sbh', wraps=resolver) as lectura:
            preview = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)
        self.assertTrue(preview['ready_for_post'], preview)
        lectura.assert_called_once()
        linea = preview['payload']['DocumentLines'][0]
        self.assertEqual((linea['U_CONTAINER'], linea['U_NXContenedor']), ('CONT-DETALLE', 'CONT-DETALLE'))
        self.assertNotIn('U_DI', linea)
        self.assertEqual(linea['Quantity'], 20)
        self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10, 10])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_con_calidad_sin_contenedor_no_hay_post(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = ''
        detalle.save()
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertIn('Falta el contenedor obligatorio de New Jersey', resultado['message'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_post_ref1_docnum_confirma_y_no_repite(self):
        self.respuesta_con_docnum()
        self.assertTrue(self.enviar()['success'])
        self.assertTrue(self.enviar()['reused'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()
        estado = sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)
        self.assertTrue(estado['sent'])
        self.assertEqual(estado['post_docentry'], 991)

    def test_docentry_persistido_se_relee_tras_timeout_del_get(self):
        self.respuesta_con_docnum()
        original = self.sap_client.get_json.side_effect
        fallar = [True]
        def get(path, *args):
            if path == 'PurchaseDeliveryNotes(991)' and fallar:
                fallar.pop()
                raise TimeoutError('GET sin respuesta')
            return original(path, *args)
        self.sap_client.get_json.side_effect = get
        self.assertFalse(self.enviar()['success'])
        estado = sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)
        self.assertTrue(estado['outcome_unknown'])
        self.assertEqual(estado['post_docentry'], 991)
        self.assertEqual(estado['post_status_code'], 201)
        self.sap_client.get_json.reset_mock()
        self.assertTrue(self.enviar()['success'])
        self.assertEqual(self.sap_client.get_json.call_args_list[0].args[0], 'PurchaseDeliveryNotes(991)')
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_sin_docentry_busca_por_ref2_y_concilia_sin_segundo_post(self):
        self.respuesta_con_docnum()
        def timeout(payload):
            self.sap_post(payload)
            raise TimeoutError('Respuesta del POST perdida')
        self.sap_client.post_purchase_delivery_note.side_effect = timeout
        self.assertFalse(self.enviar()['success'])
        self.sap_client.get_json.reset_mock()
        self.assertTrue(self.enviar()['success'])
        consulta = self.sap_client.get_json.call_args_list[0].args[0]
        self.assertIn("Reference2 eq '" + str(self.citacion.pk) + "'", consulta)
        self.assertIn("Cancelled eq 'tNO'", consulta)
        self.assertNotIn('Reference1 eq', consulta)
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_dos_documentos_vigentes_conservan_bloqueo(self):
        self.respuesta_con_docnum(candidatos=[{'DocEntry': 991}, {'DocEntry': 992}])
        for _ in range(2):
            resultado = self.enviar()
            self.assertFalse(resultado['success'])
            self.assertEqual(resultado['diferencias'][0]['campo'], 'Reference2.candidatos_vigentes')
            self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['outcome_unknown'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_lote_distinto_indica_codigos_y_no_reenvia(self):
        self.respuesta_con_docnum(cambiar=lambda d: d['DocumentLines'][0]['BatchNumbers'][1].update(BatchNumber='OTRO-LOTE'))
        for _ in range(2):
            resultado = self.enviar()
            self.assertFalse(resultado['success'])
            self.assertIn('DocumentLines[0].BatchNumbers', [d['campo'] for d in resultado['diferencias']])
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_sui_correcto_en_linea_confirma_aunque_lotes_sean_nulos(self):
        self.respuesta_con_docnum(cambiar=lambda d: d['DocumentLines'][0]['BatchNumbers'][0].update(U_SUI=None))
        resultado = self.enviar()
        self.assertTrue(resultado['success'], resultado)
        self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])

    def test_contenedor_enviado_distinto_indica_udf_y_bloquea(self):
        self.respuesta_con_docnum(cambiar=lambda d: d['DocumentLines'][0].update(U_CONTAINER='CAMBIADO'))
        resultado = self.enviar()
        self.assertFalse(resultado['success'])
        self.assertIn('DocumentLines[0].U_CONTAINER', [d['campo'] for d in resultado['diferencias']])

    def test_historico_sin_u_container_compara_solo_lo_enviado_y_explica(self):
        preview = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)
        payload = copy.deepcopy(preview['payload'])
        del payload['DocumentLines'][0]['U_CONTAINER']
        self.posted = payload
        sap._guardar_log(self.citacion, self.cd, payload, success=False, outcome_unknown=True, company_db='QA')
        self.respuesta_con_docnum(cambiar=lambda d: d['DocumentLines'][0].update(U_CONTAINER='VALOR-NO-ENVIADO'))
        resultado = self.enviar()
        self.assertTrue(resultado['success'], resultado)
        self.assertIn('U_CONTAINER no se envió', resultado['advertencias'][0])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_historico_ambos_udf_distintos_no_se_reinterpretan(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        payload['DocumentLines'][0]['U_CONTAINER'] = 'HISTORICO-A'
        payload['DocumentLines'][0]['U_NXContenedor'] = 'HISTORICO-B'
        self.posted = payload
        sap._guardar_log(self.citacion, self.cd, payload, success=False, outcome_unknown=True, company_db='QA')
        self.respuesta_con_docnum()
        resultado = self.enviar()
        self.assertTrue(resultado['success'], resultado)
        self.assertIn('histórica contiene UDF de contenedor distintos', resultado['advertencias'][0])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_excepcion_ref1_docnum_solo_con_contexto_nj_y_datos_completos(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        doc = {**copy.deepcopy(payload), 'DocEntry': 991, 'DocNum': 1001, 'Reference1': '1001'}
        self.assertFalse(sap._documento_coincide(doc, payload))
        self.assertTrue(sap._documento_coincide(doc, payload, citacion=self.citacion, ref1_docnum=True))
        for empresa, secuencia in ((1, self.secuencia), (2, SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'))):
            ajena = SimpleNamespace(pk=self.citacion.pk, EP_NID_id=empresa, SC_NID=secuencia, CI_CTIPO='RECEPCION')
            self.assertFalse(sap._documento_coincide(doc, payload, citacion=ajena, ref1_docnum=True))
        incompleto = copy.deepcopy(payload)
        del incompleto['DocumentLines'][0]['WarehouseCode']
        self.assertFalse(sap._documento_coincide(doc, incompleto, citacion=self.citacion, ref1_docnum=True))

    def test_ref1_docnum_no_omite_folio_base_articulo_bodega_cantidad_ni_fechas(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        doc = {**copy.deepcopy(payload), 'DocEntry': 991, 'DocNum': 1001, 'Reference1': '1001'}
        cambios = [('Reference2', 'OTRA'), ('FolioNumber', 999), ('CardCode', 'OTRO'),
                   ('BaseEntry', 999), ('BaseLine', 1), ('ItemCode', 'OTRO'),
                   ('WarehouseCode', 'OTRA'), ('Quantity', 19), ('Cancelled', 'tYES')]
        for campo, valor in cambios:
            with self.subTest(campo=campo):
                distinto = copy.deepcopy(doc)
                target = distinto if campo in {'Reference2', 'FolioNumber', 'CardCode', 'Cancelled'} else distinto['DocumentLines'][0]
                target[campo] = valor
                diferencias = sap._diferencias_documento(distinto, payload, citacion=self.citacion, ref1_docnum=True)
                self.assertTrue(any(d['campo'].endswith(campo) for d in diferencias), diferencias)

    def test_fecha_udf_equivale_sin_hora_pero_no_acepta_otro_dia(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        payload['DocumentLines'][0]['U_NXFlote'] = '2027-12-28T00:00:00'
        doc = {**copy.deepcopy(payload), 'DocEntry': 991, 'DocNum': 1001, 'Reference1': '1001'}
        doc['DocumentLines'][0]['U_NXFlote'] = '2027-12-28'
        self.assertTrue(sap._documento_coincide(doc, payload, citacion=self.citacion, ref1_docnum=True))
        doc['DocumentLines'][0]['U_NXFlote'] = '2027-12-29'
        self.assertFalse(sap._documento_coincide(doc, payload, citacion=self.citacion, ref1_docnum=True))

    def test_conciliacion_con_sociedad_distinta_no_consulta_ni_confirma(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        sap._guardar_log(self.citacion, self.cd, payload, success=False, outcome_unknown=True, company_db='QA')
        estado = sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)
        self.sap_client.get_json.reset_mock()
        with patch.object(sap, 'load_config', return_value=SimpleNamespace(company_db='OTRA')):
            resultado = sap._conciliar_ingreso(self.citacion, self.cd, estado)
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['diferencias'][0]['campo'], 'company_db')
        self.sap_client.get_json.assert_not_called()
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_conciliaciones_repetidas_no_duplican_confirmacion(self):
        payload = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['payload']
        self.posted = payload
        sap._guardar_log(self.citacion, self.cd, payload, success=False, outcome_unknown=True, company_db='QA')
        self.respuesta_con_docnum()
        estado = sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)
        for _ in range(2):
            self.assertTrue(sap._conciliar_ingreso(self.citacion, self.cd, estado)['success'])
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).count(), 1)
        self.sap_client.post_purchase_delivery_note.assert_not_called()
