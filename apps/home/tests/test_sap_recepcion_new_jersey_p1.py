import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.core.exceptions import ValidationError

from apps.home import sap_recepcion_new_jersey as nj
from apps.home import views


def citation(sequence="RECEPCION_NEW_JERSEY_P1_CON_CALIDAD"):
    return SimpleNamespace(
        pk=38731, id=38731, EP_NID_id=2, CI_CTIPO="RECEPCION",
        SC_NID=SimpleNamespace(SE_CCODIGO=sequence), US_NID=None,
    )


class DatosIngresoMercaderiaSbhTests(SimpleTestCase):
    def setUp(self):
        # La revisión del contenedor consulta DATO_OPERACION independientemente del detalle.
        self.enterContext(patch.object(nj.technical, '_dato_valor', return_value=''))

    def test_helper_compone_fuentes_y_normaliza_fechas(self):
        cit = citation()
        cit.CI_CTIPODOCUMENTO = "GD"
        cit.CI_CNUMERODOCUMENTO = "65688"
        detalle = SimpleNamespace(CDO_CBL_CONTENEDOR="CONT-1")
        documentos = {
            "bl": "CONT-1", "bl_documental": "BL-REAL",
            "cda": "", "di": "", "nave_naviera": "",
            "booking": "BOOK-1", "sui": "",
            "fecha_produccion": "15/05/2026",
            "fecha_vencimiento": "15052027",
        }
        transporte = {
            "nombre_transporte": "TRANSPORTES SAEZ LIMITADA",
            "rut_conductor": "13796965-3",
            "nombre_conductor": "DOMINGO DIAZ PEDREROS",
            "telefono_conductor": "+569239689118",
            "patente": "SDS45",
            "transporte_a_cargo": "TERRAMAR",
        }
        with patch.object(nj.technical, "resolver_datos_documentales_recepcion",
                          return_value=documentos) as documental, \
             patch.object(nj.technical, "resolver_datos_transporte_recepcion",
                          return_value=transporte) as transport:
            result = nj.technical.resolver_datos_ingreso_mercaderia_sbh(cit, detalle)
        documental.assert_called_once_with(cit, detalle)
        transport.assert_called_once_with(cit)
        self.assertEqual(result["transporte"]["nombre_transporte"],
                         "TRANSPORTES SAEZ LIMITADA")
        self.assertEqual(result["transporte"]["rut_conductor"], "13796965-3")
        self.assertEqual(result["transporte"]["nombre_conductor"],
                         "DOMINGO DIAZ PEDREROS")
        self.assertEqual(result["transporte"]["telefono_conductor"],
                         "+569239689118")
        self.assertEqual(result["transporte"]["patente"], "SDS45")
        self.assertEqual(result["documentos"]["bl"], "BL-REAL")
        self.assertEqual(result["documentos"]["booking"], "BOOK-1")
        self.assertEqual(result["recepcion"], {
            "tipo_documento": "GD", "numero_documento": "65688",
            "contenedor": "CONT-1",
        })
        self.assertEqual(result["fechas"], {
            "fecha_produccion": "2026-05-15T00:00:00",
            "fecha_vencimiento": "2027-05-15T00:00:00",
        })
        self.assertEqual(result["fechas_invalidas"], {})

    def test_marcador_transporte_a_cargo_no_es_nombre_transportista(self):
        with patch.object(nj.technical, "resolver_datos_documentales_recepcion",
                          return_value={}), \
             patch.object(nj.technical, "resolver_datos_transporte_recepcion",
                          return_value={"nombre_transporte": "TERRAMAR"}):
            result = nj.technical.resolver_datos_ingreso_mercaderia_sbh(
                citation(), SimpleNamespace(CDO_CBL_CONTENEDOR="CONT-1")
            )
        self.assertEqual(result["transporte"]["nombre_transporte"], "")
        self.assertEqual(result["documentos"]["bl"], "")
        self.assertEqual(result["recepcion"]["contenedor"], "CONT-1")

    def test_resolver_documental_separa_bl_de_contenedor_y_booking(self):
        detalle = SimpleNamespace(
            CDO_CBL_CONTENEDOR="CONT-1", CDO_CBL="BL-REAL",
            CDO_CBOOKING="BOOK-1",
        )
        queryset = MagicMock()
        queryset.order_by.return_value.first.return_value = None
        with patch.object(nj.technical.CAMION_PATIO.objects, "filter",
                          return_value=queryset), \
             patch.object(nj.technical, "_dato_valor", return_value=""):
            result = nj.technical.resolver_datos_documentales_recepcion(
                citation(), detalle
            )
        self.assertEqual(result["bl"], "CONT-1")
        self.assertEqual(result["bl_documental"], "BL-REAL")
        self.assertEqual(result["booking"], "BOOK-1")


@override_settings(BODEGA_VIRTUAL="B_TRANSI", BODEGA_VIRTUAL_NEW_JERSEY="B_NJ_TEST")
class NewJerseyP1BuilderTests(SimpleTestCase):
    def setUp(self):
        self.citacion = citation()
        self.linea_planificacion = ''
        self.detail = SimpleNamespace(
            CDO_CDOCENTRY="6880", CDO_CCODIGO_SAP="950105",
            CDO_CESTANQUE_DESTINO="TK08",
        )
        self.operation = SimpleNamespace(
            ONJ_CBASE_ENTRY="6880", ONJ_CBASE_LINE="",
            ONJ_CITEM_CODE="950105",
        )
        self.order = {
            "DocEntry": 6880, "DocNum": 10001091, "CardCode": "P77424780",
            "DocumentLines": [
                {"LineNum": 1, "ItemCode": "950105", "UoMCode": "MT",
                 "LineStatus": "bost_Open", "RemainingOpenQuantity": 16388.348},
            ],
        }
        self.item = {"ManageBatchNumbers": "tYES"}
        self.client = MagicMock()
        self.client.get_json.side_effect = lambda path, *_: (
            self.order if path.startswith("PurchaseOrders(") else self.item
        )
        self.lote = {"batch_number": "LOTE-PT-950105-766-01", "item_code": "950105", "correlativo": 766, "tipo_lote": "PT", "sufijo": "01"}
        self.ingreso = {
            "transporte": {
                "nombre_transporte": "TRANSPORTES SAEZ LIMITADA",
                "rut_conductor": "13796965-3",
                "nombre_conductor": "DOMINGO DIAZ PEDREROS",
                "telefono_conductor": "+569239689118",
                "patente": "SDS45",
            },
            "documentos": {
                "bl": "MDFGD4533", "cda": "", "di": "",
                "nave_naviera": "", "booking": "", "sui": "",
            },
            "fechas": {
                "fecha_produccion": "2026-05-15T00:00:00",
                "fecha_vencimiento": "2027-05-15T00:00:00",
            },
            "fechas_invalidas": {},
            "recepcion": {
                "tipo_documento": "GD", "numero_documento": "65688",
                "contenedor": "MDFGD4533",
            },
        }

    def build(self):
        # Aísla los campos documentales; la apertura completa tiene su propia suite.
        def validar(*args):
            if not self.lote:
                raise ValidationError('Falta apertura de lotes New Jersey.')
            return {'sui_comun': 'SUI-CONFIRMADO'}, [], []
        validador = patch.object(nj.apertura_nj, 'validar_para_contabilizar', side_effect=validar)
        preparador = patch.object(nj.apertura_nj, 'preparar_lotes', return_value=[{
            'BatchNumber': self.lote.get('batch_number', ''), 'Quantity': 24}])
        self.addCleanup(validador.stop)
        self.addCleanup(preparador.stop)
        validador.start()
        preparador.start()
        with patch.object(nj, "_operacion", return_value=self.operation), \
             patch.object(nj.technical, "_latest_detail", return_value=self.detail), \
             patch.object(nj.technical, "resolver_datos_ingreso_mercaderia_sbh",
                          return_value=self.ingreso), \
             patch.object(nj.technical, "_dato_valor", side_effect=lambda citacion, codigo: (
                 self.linea_planificacion if codigo == views.saldo_peso_guia.CAMPO_LINEA_PEDIDO
                 else "24000" if codigo == nj.technical.CAMPO_PESO_INFORMADO_GUIA else ""
             )), \
             patch.object(nj.technical, "get_folio_from_citation",
                          return_value=("GD", 65688, [])), \
             patch.object(nj, "load_config",
                          return_value=SimpleNamespace(company_db="TEST")), \
             patch.object(nj.technical, "obtener_fecha_sistema_sap",
                          return_value="2026-09-28"), \
             patch.object(nj, "SapServiceLayerClient", return_value=self.client), \
             patch.object(nj, "obtener_lote_sap_new_jersey_p1", return_value=self.lote), \
             patch.object(nj.technical, "generar_lote_sap_recepcion_prosesa_piso_1") as lote:
            result = nj.build_purchase_delivery_note_new_jersey_p1(self.citacion)
        return result, lote

    def test_saldo_menor_no_reduce_cantidad_ni_lote_de_ingreso_directo(self):
        self.order['DocumentLines'][0]['RemainingOpenQuantity'] = 19
        for codigo in nj.SECUENCIAS_NEW_JERSEY_P1:
            with self.subTest(secuencia=codigo):
                self.citacion.SC_NID.SE_CCODIGO = codigo
                preview, _ = self.build()
                self.assertTrue(preview['ready_for_post'], preview['errors'])
                self.assertTrue(any('RemainingOpenQuantity' in aviso for aviso in preview['warnings']))
                linea = preview['payload']['DocumentLines'][0]
                self.assertEqual(linea['Quantity'], 24)
                self.assertEqual(linea['BatchNumbers'][0]['Quantity'], 24)

    def test_p1_contabiliza_por_guia_sin_consultar_sal(self):
        for codigo in nj.SECUENCIAS_NEW_JERSEY_P1:
            self.citacion.SC_NID.SE_CCODIGO = codigo
            with patch.object(nj.technical, 'agregar_sal_disponible', side_effect=AssertionError):
                result, _ = self.build()
            self.assertTrue(result['ready_for_post'], result['errors'])
            self.assertNotIn('U_NXTicket', result['payload']['DocumentLines'][0])

    def test_ambas_modalidades_usan_po_kg_mt_hana_y_bodega_new_jersey(self):
        for code in nj.SECUENCIAS_NEW_JERSEY_P1:
            self.citacion.SC_NID.SE_CCODIGO = code
            result, lote = self.build()
            self.assertTrue(result["ready_for_post"], result["errors"])
            payload = result["payload"]
            line = payload["DocumentLines"][0]
            self.assertEqual(payload["DocDate"], "2026-09-28")
            self.assertEqual((line["BaseType"], line["BaseEntry"], line["BaseLine"]),
                             (22, 6880, 1))
            self.assertEqual(line["ItemCode"], "950105")
            self.assertEqual(line["Quantity"], 24)
            self.assertEqual(line["WarehouseCode"], "B_NJ_TEST")
            self.assertNotEqual(line["WarehouseCode"], "B_TRANSI")
            self.assertNotEqual(line["WarehouseCode"], "TK08")
            self.assertEqual(result["source_data"]["destino_fisico"], "TK08")
            self.assertEqual(line["BatchNumbers"][0]["BatchNumber"],
                             "LOTE-PT-950105-766-01")
            self.assertEqual(line["BatchNumbers"][0]["Quantity"], line["Quantity"])
            lote.assert_not_called()
            self.client.post_purchase_delivery_note.assert_not_called()

    def test_payload_incluye_udf_confirmados_y_omite_vacios(self):
        result, _ = self.build()
        self.assertTrue(result["ready_for_post"], result["errors"])
        payload = result["payload"]
        line = payload["DocumentLines"][0]
        self.assertEqual(payload["U_NXNombreTransporte"], "TRANSPORTES SAEZ LIMITADA")
        self.assertEqual(payload["U_NXRutChofer"], "13796965-3")
        self.assertEqual(payload["U_NXNombreChofer"], "DOMINGO DIAZ PEDREROS")
        self.assertEqual(payload["U_NXTelefonoChofer"], "+569239689118")
        self.assertNotIn("U_NXPatente", payload)
        self.assertEqual(line["U_BL"], "MDFGD4533")
        self.assertEqual(line["U_HCO_FVEN"], "2026-05-15T00:00:00")
        self.assertEqual(line["U_NXFlote"], "2027-05-15T00:00:00")
        for campo in ("U_CDA", "U_DI", "U_HCO_NAVIERAS", "U_HCO_BOOKING"):
            self.assertNotIn(campo, line)
        self.assertEqual(line['U_SUI'], 'SUI-CONFIRMADO')
        self.assertEqual(line["BatchNumbers"], [{
            "BatchNumber": "LOTE-PT-950105-766-01", "Quantity": 24,
        }])

    def test_udf_documentales_opcionales_aparecen_al_tener_valor(self):
        self.ingreso["documentos"].update({
            "cda": "CDA-1", "di": "DI-1", "nave_naviera": "NAVIERA-1",
            "sui": "SUI-1", "booking": "BOOK-1",
        })
        result, _ = self.build()
        line = result["payload"]["DocumentLines"][0]
        self.assertEqual(line["U_CDA"], "CDA-1")
        self.assertEqual(line["U_DI"], "DI-1")
        self.assertEqual(line["U_HCO_NAVIERAS"], "NAVIERA-1")
        self.assertEqual(line["U_SUI"], "SUI-CONFIRMADO")
        self.assertEqual(line["U_HCO_BOOKING"], "BOOK-1")

    def test_importacion_sin_di_permite_preview_y_omite_udf(self):
        self.detail.CDO_CTIPO_RECEPCION = "IMPORTACION"
        result, _ = self.build()
        self.assertTrue(result["ready_for_post"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertNotIn("U_DI", result["payload"]["DocumentLines"][0])
        self.client.login.assert_called_once()
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_importacion_con_di_real_la_envia_y_nacional_sin_di_la_omite(self):
        self.detail.CDO_CTIPO_RECEPCION = "IMPORTACION"
        self.ingreso["documentos"]["di"] = "3600099744"
        importacion, _ = self.build()
        self.assertTrue(importacion["ready_for_post"], importacion["errors"])
        self.assertEqual(importacion["payload"]["DocumentLines"][0]["U_DI"], "3600099744")
        self.detail.CDO_CTIPO_RECEPCION = "NACIONAL"
        self.ingreso["documentos"]["di"] = ""
        nacional, _ = self.build()
        self.assertTrue(nacional["ready_for_post"], nacional["errors"])
        self.assertNotIn("U_DI", nacional["payload"]["DocumentLines"][0])

    def test_di_ficticia_no_se_envia(self):
        self.detail.CDO_CTIPO_RECEPCION = "IMPORTACION"
        for di in ("-", "None", "Sin información", "", None):
            with self.subTest(di=di):
                self.ingreso["documentos"]["di"] = di
                result, _ = self.build()
                self.assertTrue(result["ready_for_post"], result["errors"])
                self.assertNotIn("U_DI", result["payload"]["DocumentLines"][0])
                self.assertEqual(result["source_data"]["datos_ingreso_mercaderia"]["documentos"]["di"], "")
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_caso_38858_equivalente_sin_di_con_baseline_unico(self):
        self.citacion.pk = 38858
        self.detail.CDO_CTIPO_RECEPCION = "IMPORTACION"
        self.detail.CDO_CDOCENTRY = "6618"
        self.detail.CDO_CCODIGO_SAP = "800099"
        self.detail.CDO_CBL_CONTENEDOR = "CSGU2311759"
        self.operation.ONJ_CBASE_ENTRY = "6618"
        self.operation.ONJ_CBASE_LINE = "1"
        self.operation.ONJ_CITEM_CODE = "800099"
        self.lote = {"batch_number": "LOTE-PT-800099-766-01", "item_code": "800099", "correlativo": 766, "tipo_lote": "PT", "sufijo": "01"}
        self.order["DocEntry"] = 6618
        self.order["DocumentLines"] = [
            {"LineNum": 0, "ItemCode": "800099", "UoMCode": "MT", "LineStatus": "bost_Open"},
            {"LineNum": 1, "ItemCode": "800099", "UoMCode": "MT", "LineStatus": "bost_Open"},
        ]
        self.ingreso["documentos"]["di"] = ""
        result, _ = self.build()
        self.assertTrue(result["ready_for_post"], result["errors"])
        line = result["payload"]["DocumentLines"][0]
        self.assertEqual((line["BaseEntry"], line["BaseLine"], line["ItemCode"]), (6618, 1, "800099"))
        self.assertNotIn("U_DI", line)
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_fecha_documental_invalida_bloquea_preview(self):
        self.ingreso["fechas_invalidas"] = {"fecha_produccion": "31022026"}
        result, _ = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertIn("fecha_produccion invalida", " ".join(result["errors"]))
        self.client.login.assert_not_called()

    def test_preview_sin_lote_persistido_se_bloquea_sin_generar(self):
        self.lote = {}
        result, generador = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertEqual(result["errors"], [
            "Falta apertura de lotes New Jersey."
        ])
        generador.assert_not_called()

    def test_item_sin_lote_no_genera_batch_numbers(self):
        self.item["ManageBatchNumbers"] = "tNO"
        result, lote = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertIn('no está administrado por lotes', ' '.join(result['errors']))
        lote.assert_not_called()

    def test_base_line_ambiguo_bloquea_documento(self):
        self.order["DocumentLines"].append({
            "LineNum": 2, "ItemCode": "950105", "UoMCode": "MT",
            "LineStatus": "bost_Open",
        })
        result, _ = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertIn("linea SAP unica", " ".join(result["errors"]))

    def test_base_line_uno_selecciona_linea_exacta_entre_items_iguales(self):
        self.operation.ONJ_CBASE_LINE = "1"
        self.order["DocumentLines"].insert(0, {
            "LineNum": 0, "ItemCode": "950105", "UoMCode": "MT",
            "LineStatus": "bost_Open", "RemainingOpenQuantity": 19.28,
        })
        result, _ = self.build()
        self.assertTrue(result["ready_for_post"], result["errors"])
        self.assertEqual(result["selected_line"]["BaseEntry"], 6880)
        self.assertEqual(result["selected_line"]["BaseLine"], 1)
        self.assertEqual(result["selected_line"]["ItemCode"], "950105")
        self.assertEqual(result["payload"]["DocumentLines"][0]["BaseLine"], 1)
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_linea_planificacion_se_respeta_y_detecta_conflicto_con_new_jersey(self):
        self.order["DocumentLines"].insert(0, {
            "LineNum": 0, "ItemCode": "950105", "UoMCode": "MT",
            "LineStatus": "bost_Open", "RemainingOpenQuantity": 19.28,
        })
        self.linea_planificacion = json.dumps({'docentry': '6880', 'item_code': '950105', 'line_num': 1})
        resultado, _ = self.build()
        self.assertTrue(resultado['ready_for_post'], resultado['errors'])
        self.assertEqual(resultado['payload']['DocumentLines'][0]['BaseLine'], 1)
        self.operation.ONJ_CBASE_LINE = '0'
        resultado, _ = self.build()
        self.assertFalse(resultado['ready_for_post'])
        self.assertIn('La línea de planificación no coincide con New Jersey.', resultado['errors'])
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_base_line_cero_se_respeta_aunque_haya_otro_item_igual(self):
        self.operation.ONJ_CBASE_LINE = "0"
        self.order["DocumentLines"][0]["LineNum"] = 0
        self.order["DocumentLines"].append({
            "LineNum": 1, "ItemCode": "950105", "UoMCode": "MT",
            "LineStatus": "bost_Open",
        })
        result, _ = self.build()
        self.assertTrue(result["ready_for_post"], result["errors"])
        self.assertEqual(result["payload"]["DocumentLines"][0]["BaseLine"], 0)

    def test_unidad_distinta_de_mt_bloquea_conversion(self):
        self.order["DocumentLines"][0]["UoMCode"] = "KG"
        result, _ = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertIn("UoMCode KG", " ".join(result["errors"]))

    @override_settings(BODEGA_VIRTUAL_NEW_JERSEY="")
    def test_configuracion_ausente_bloquea_sin_usar_bodega_prosesa(self):
        result, _ = self.build()
        self.assertFalse(result["ready_for_post"])
        self.assertIn("BODEGA_VIRTUAL_NEW_JERSEY", " ".join(result["errors"]))
        self.client.login.assert_not_called()

    def test_otras_secuencias_no_usan_builder(self):
        for code in ("RECEPCION_NEW_JERSEY_P2", "RECEPCION_PROSESA_PISO_1",
                     "RECEPCION_ESTANQUE_SBH"):
            self.citacion.SC_NID.SE_CCODIGO = code
            result, _ = self.build()
            self.assertFalse(result["ready_for_post"])
        self.client.login.assert_not_called()


class NewJerseyP1BatchRuleTests(SimpleTestCase):
    def test_item_950105_usa_ordinal_01_y_no_ultimos_digitos(self):
        base = nj.technical.componer_lote_sap("950105", 768, 1)
        with patch.object(
            nj.technical, "generar_lote_sap_recepcion_prosesa_piso_1",
            return_value=base,
        ) as hana:
            lote = nj.generar_lote_sap_new_jersey_p1("950105", numero_linea=1)
        self.assertEqual(lote["sufijo"], "01")
        self.assertEqual(lote["batch_number"], "LOTE-PT-950105-768-01")
        self.assertEqual(lote["numero_linea"], 1)
        hana.assert_called_once_with("950105", numero_linea=1)

    def test_segunda_linea_usa_02_aunque_item_termine_en_05(self):
        base = nj.technical.componer_lote_sap("950105", 768, 2)
        with patch.object(
            nj.technical, "generar_lote_sap_recepcion_prosesa_piso_1",
            return_value=base,
        ) as hana:
            lote = nj.generar_lote_sap_new_jersey_p1("950105", numero_linea=2)
        self.assertEqual(lote["batch_number"], "LOTE-PT-950105-768-02")
        hana.assert_called_once_with("950105", numero_linea=2)

    def test_lote_persistido_de_otro_item_o_formato_se_rechaza(self):
        lote = {
            "item_code": "950105", "correlativo": 768,
            "batch_number": "LOTE-PT-950105-768-1",
        }
        self.assertIn("formato", nj.validar_lote_sap_new_jersey_p1(lote, "950105"))
        lote.update(nj.technical.componer_lote_sap("950105", 768, 1))
        self.assertIn("otro ItemCode", nj.validar_lote_sap_new_jersey_p1(lote, "950106"))


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY="B_NJ_TEST")
class NewJerseyP1SenderTests(SimpleTestCase):
    def test_documento_definitivo_exige_todos_los_lotes(self):
        payload = {'DocumentLines': [{'ItemCode': 'ITEM', 'Quantity': 2, 'BatchNumbers': [
            {'BatchNumber': 'A', 'Quantity': 1}, {'BatchNumber': 'B', 'Quantity': 1}]}]}
        documento = json.loads(json.dumps(payload))
        documento['DocEntry'] = 9001
        self.assertTrue(nj._documento_coincide(documento, payload))
        documento['DocumentLines'][0]['BatchNumbers'].pop()
        self.assertFalse(nj._documento_coincide(documento, payload))

    def test_documento_sin_docentry_no_confirma(self):
        self.assertFalse(nj._documento_coincide({'DocumentLines': []}, {'DocumentLines': []}))

    def test_documento_sin_di_permite_omitir_udf(self):
        payload = {'DocumentLines': [{'BaseEntry': 6618, 'BaseLine': 1, 'ItemCode': '800099'}]}
        self.assertTrue(nj._documento_coincide({**payload, 'DocEntry': 9001}, payload))
        self.assertNotIn('U_DI', payload['DocumentLines'][0])


class NewJerseyP1ModalContractTests(SimpleTestCase):
    def test_modal_muestra_estanque_destino_y_peso_readonly(self):
        template = (
            Path(views.__file__).resolve().parents[1] / "templates" / "home"
            / "PLANIFICACION" / "pla_listone.html"
        ).read_text(encoding="utf-8")
        self.assertIn('id="estanque_operacional"', template)
        self.assertIn('id="destino_sap_inicial"', template)
        self.assertIn("esProsesaPiso1 || esNewJerseyP1", template)
        self.assertIn("data-capturado-revision=", template)
        self.assertIn("datos.peso_capturado_en_revision ? 'readonly'", template)
        self.assertIn("previewNewJerseyP1Habilitado", template)
        self.assertIn("estanqueCamionEsRecepcionNewJerseyP1", template)
        self.assertIn("Previsualizar Ingreso SAP", template)
        self.assertIn("Crear Ingreso SAP", template)
        self.assertNotIn('id="btn_generar_lote_sap_new_jersey_p1"', template)
        self.assertNotIn('id="lote_sap_new_jersey_p1"', template)
        self.assertNotIn("generar-lote-sap-new-jersey/", template)
        self.assertIn('Ver apertura de lotes New Jersey', template)
        self.assertIn("estanqueCamionEsRecepcionNewJerseyP1 ? !!response.estanque_guardado_operacional", template)

    def test_modal_importacion_ofrece_edicion_di_sin_post_sap(self):
        template = (
            Path(views.__file__).resolve().parents[1] / "templates" / "home"
            / "PLANIFICACION" / "pla_listone.html"
        ).read_text(encoding="utf-8")
        self.assertIn('id="nj_p1_di_section"', template)
        self.assertIn('id="nj_p1_di"', template)
        self.assertIn("accion: 'guardar_di_new_jersey_p1'", template)
        self.assertIn("response.di_new_jersey_importacion", template)
        self.assertIn("Opcional. Si dispone de una DI real", template)
        self.assertNotIn("DI requerida", template)
        self.assertNotIn("respuesta.di_new_jersey_importacion && !normalizarTexto(respuesta.di_ingreso_sap)", template)

    def test_backend_no_acepta_peso_del_post_y_preview_respeta_flag(self):
        source = Path(views.__file__).read_text(encoding="utf-8")
        start = source.index("def PLANIFICACION_CITACION_ESTANQUE")
        end = source.index("def AVANZAR_ESTANQUE_SIGUIENTE_ETAPA")
        section = source[start:end]
        self.assertIn("obtener_peso_informado_guia(citacion)\n", section)
        self.assertIn("if peso_guia_unidad_revision", section)
        self.assertIn("if not peso_guia_unidad_revision:", section)
        self.assertIn("build_purchase_delivery_note_new_jersey_p1(citacion)", section)
        self.assertIn("SAP_RECEPCION_PREVIEW_ENABLED", section)

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home.models import (
    CALENDARIO, CAMPO, CITACION_DETALLE_OPERACIONAL, DATO_OPERACION,
    DETALLE_SECUENCIA, EMPRESA, ETAPA, ETAPA_LOG, PLANIFICACION, SECUENCIA,
)


@override_settings(
    BODEGA_VIRTUAL="B_TRANSI",
    BODEGA_VIRTUAL_NEW_JERSEY="B_NJ_TEST",
)
class NewJerseyP1EndpointTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            username="nj_modal", email="nj@example.com", password="test"
        )
        cls.empresa = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL="SBH", EP_CRUT="99-9",
            EP_CBASEDATOS="TEST", EP_CUSUARIOSBD="test", EP_CPORT="0",
        )
        cls.calendario = CALENDARIO.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, CA_CNOMBRE="NJ modal",
            CA_FHORA_APERTURA="00:00", CA_FHORA_CIERRE="23:59",
            CA_NDIA=28, CA_NMES=9, CA_NANO=2026, CA_NCANTIDADCUPOS=2,
        )
        cls.planificacion = PLANIFICACION.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, CAL_NID=cls.calendario,
            PL_CTIPOCUPO="RECEPCION", PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=2,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, SE_CTIPO="RECEPCION",
            SE_CCODIGO="RECEPCION_NEW_JERSEY_P1_CON_CALIDAD",
            SE_CNOMBRE="NJ P1", SE_BHABILITADO=True,
        )
        cls.etapa = ETAPA.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, ET_CTIPO="OPERACION",
            ET_CCODIGO="NJ_ACD", ET_CNOMBRE="Asistente CD",
            ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, SC_NID=cls.secuencia,
            ET_NID=cls.etapa, SE_NPASO=3, SE_BOBLIGATORIO=True,
            SE_BHABILITADO=True,
        )
        cls.citacion = views.CITACION.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, PL_NID=cls.planificacion,
            SC_NID=cls.secuencia, CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO="RECEPCION", CI_CESTADO="EN PROCESO",
            CI_CTIPODOCUMENTO="GD", CI_CNUMERODOCUMENTO="65688",
        )
        ETAPA_LOG.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, SC_NID=cls.secuencia,
            ET_NID=cls.etapa, US_INICIO_ID=cls.user,
            EL_FFECHAINICIO=timezone.now(),
        )
        cls.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, US_NID=cls.user,
            CDO_CORIGEN="planificacion", CDO_CALMACEN_DESTINO="SBH",
            CDO_CESTANQUE_DESTINO="TK08", CDO_CDOCENTRY="6880",
            CDO_CCODIGO_SAP="950105",
        )
        cls.campo_peso = CAMPO.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, CA_CTIPO="TEXTO",
            CA_CCODIGO="SAP_PESO_INFORMADO_GUIA",
            CA_CETIQUETA="Peso guia kg", CA_BHABILITADO=True,
        )
        DATO_OPERACION.objects.create(
            US_NID=cls.user, EP_NID=cls.empresa, SC_NID=cls.secuencia,
            ET_NID=cls.etapa, CAMP_NID=cls.campo_peso,
            CI_NID=cls.citacion, DO_CVALOR="24000",
            DO_FFECHAREGISTRO=timezone.now(),
        )

    def setUp(self):
        from apps.home.models import USERS_EMPRESA
        from apps.home.tests import test_apertura_new_jersey as fixtures
        from apps.home.services import apertura_lote_new_jersey as apertura, apertura_lote as comun
        from apps.home.services import apertura_lote_sap as reservas, apertura_lote_nomenclatura as nombres
        USERS_EMPRESA.objects.get_or_create(US_NID=self.user, EP_NID=self.empresa)
        self.detalle.CDO_CBL_CONTENEDOR = 'CONT-NJ'
        self.detalle.save(update_fields=['CDO_CBL_CONTENEDOR'])
        detalle = comun.validar(fixtures.AperturaNewJerseyTests.datos(self))
        detalle.update(version=1, unidad='MT', identidad=apertura.identidad(self.citacion))
        for i, grupo in enumerate(detalle['grupos'], 1):
            grupo['referencia'] = comun.referencia(i)
        campo = CAMPO.objects.create(US_NID=self.user, EP_NID=self.empresa,
            CA_CCODIGO=apertura.CAMPO_APERTURA, CA_CTIPO='TEXTO', CA_CETIQUETA='Apertura NJ')
        DATO_OPERACION.objects.create(CI_NID=self.citacion, SC_NID=self.secuencia,
            EP_NID=self.empresa, ET_NID=self.etapa, CAMP_NID=campo, US_NID=self.user,
            DO_CVALOR=json.dumps(detalle), DO_FFECHAREGISTRO=timezone.now())
        campo_sui, _ = CAMPO.objects.get_or_create(EP_NID=self.empresa,
            CA_CCODIGO=comun.CAMPO_SUI_CONFIRMADO,
            defaults={'US_NID': self.user, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'SUI confirmado'})
        DATO_OPERACION.objects.create(CI_NID=self.citacion, SC_NID=self.secuencia,
            EP_NID=self.empresa, ET_NID=self.etapa, CAMP_NID=campo_sui, US_NID=self.user,
            DO_CVALOR=json.dumps({'sui': 'SUI-QA', 'confirmado': True}), DO_FFECHAREGISTRO=timezone.now())
        self.addCleanup(patch.stopall)
        patch.object(reservas, 'codigos_hana', return_value={'OBTN': set(), 'ODBN': set()}).start()
        patch.object(nombres, 'correlativo', return_value=768).start()
        patch.object(comun, 'validar_catalogo_sernapesca', return_value={'44799': 'Producto'}).start()
        patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6880, 'LineNum': 1, 'ItemCode': '950105', 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': '16388.348', 'unitMsr': 'MT',
        }).start()

    def request(self, method="post", data=None):
        factory = RequestFactory()
        path = f"/pla-citacion-estanque/{self.citacion.pk}/"
        req = (factory.post(path, data or {}) if method == "post"
               else factory.get(path))
        req.user = self.user
        return req

    def test_preview_flag_y_mismo_builder_sin_envio(self):
        preview = {
            "ready_for_post": True, "errors": [], "payload": {
                "DocumentLines": [{"WarehouseCode": "B_NJ_TEST", "Quantity": 24}]
            },
        }
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "build_purchase_delivery_note_new_jersey_p1",
                          return_value=preview) as builder, \
             patch.object(views, "send_purchase_delivery_note_new_jersey_p1_to_sap") as sender:
            with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True):
                response = views.PLANIFICACION_CITACION_ESTANQUE(
                    self.request(data={"preview_sap": "1"}), self.citacion.pk
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(json.loads(response.content)["read_only"])
            builder.assert_called_once()
            sender.assert_not_called()
            with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
                disabled = views.PLANIFICACION_CITACION_ESTANQUE(
                    self.request(data={"preview_sap": "1"}), self.citacion.pk
                )
            self.assertEqual(disabled.status_code, 404)

    def test_preview_importacion_sin_di_usa_builder_real_y_no_envia(self):
        self.detalle.CDO_CTIPO_RECEPCION = "IMPORTACION"
        self.detalle.save(update_fields=["CDO_CTIPO_RECEPCION"])
        client = MagicMock()
        client.get_json.side_effect = lambda path, *_: (
            {"DocEntry": 6880, "CardCode": "P77424780", "DocumentLines": [
                {"LineNum": 1, "ItemCode": "950105", "UoMCode": "MT",
                 "LineStatus": "bost_Open", "RemainingOpenQuantity": 24},
            ]} if path.startswith("PurchaseOrders(") else {"ManageBatchNumbers": "tYES"}
        )
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(nj, "load_config", return_value=SimpleNamespace(company_db="MOCK")), \
             patch.object(nj.technical, "obtener_fecha_sistema_sap", return_value="2026-10-27"), \
             patch.object(nj, "SapServiceLayerClient", return_value=client), \
             patch.object(views, "send_purchase_delivery_note_new_jersey_p1_to_sap") as sender, \
             override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(data={"preview_sap": "1"}), self.citacion.pk
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertTrue(data["preview"]["ready_for_post"])
        self.assertNotIn("U_DI", data["preview"]["payload"]["DocumentLines"][0])
        client.post_purchase_delivery_note.assert_not_called()
        sender.assert_not_called()

    def test_preview_sin_lote_devuelve_error_y_no_envia(self):
        mensaje = "Debe generar el lote SAP antes de previsualizar el ingreso."
        preview = {"ready_for_post": False, "errors": [mensaje], "payload": {}}
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "build_purchase_delivery_note_new_jersey_p1",
                          return_value=preview) as builder, \
             patch.object(views, "send_purchase_delivery_note_new_jersey_p1_to_sap") as sender:
            with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True):
                response = views.PLANIFICACION_CITACION_ESTANQUE(
                    self.request(data={"preview_sap": "1"}), self.citacion.pk
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content)["message"], mensaje)
        builder.assert_called_once()
        sender.assert_not_called()

    def test_get_muestra_destino_fisico_virtual_y_peso_readonly(self):
        with patch.object(views, "Verificar_empresa", return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(method="get"), self.citacion.pk
            )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data["es_recepcion_new_jersey_p1"])
        self.assertEqual(data["destino_sap_inicial"], "B_NJ_TEST")
        self.assertEqual(data["estanque_destino"], "TK08")
        self.assertEqual(data["peso_informado_guia"], "24")
        self.assertEqual(data["peso_unidad"], "MT")
        self.assertTrue(data["peso_capturado_en_revision"])

    def test_di_importacion_se_guarda_solo_en_detalle_con_auditoria(self):
        self.detalle.CDO_CTIPO_RECEPCION = "IMPORTACION"
        self.detalle.save(update_fields=["CDO_CTIPO_RECEPCION"])
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "send_purchase_delivery_note_new_jersey_p1_to_sap") as sender:
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(data={"accion": "guardar_di_new_jersey_p1", "di": "3600099744"}),
                self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CDI, "3600099744")
        self.assertEqual(
            nj.technical.resolver_datos_ingreso_mercaderia_sbh(
                self.citacion, self.detalle,
            )["documentos"]["di"],
            "3600099744",
        )
        self.assertTrue(views.SYSLOGGER.objects.filter(
            LOG_COPERACION="NJ_P1_DI_ACTUALIZADO", LOG_CADD1=str(self.citacion.pk),
        ).exists())
        sender.assert_not_called()
        with patch.object(views, "Verificar_empresa", return_value=2):
            modal = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(method="get"), self.citacion.pk,
            )
        data = json.loads(modal.content)
        self.assertTrue(data["di_new_jersey_importacion"])
        self.assertEqual(data["di_ingreso_sap"], "3600099744")

    def test_di_vacia_o_ficticia_se_acepta_como_opcional_sin_persistir_placeholder(self):
        self.detalle.CDO_CTIPO_RECEPCION = "IMPORTACION"
        self.detalle.save(update_fields=["CDO_CTIPO_RECEPCION"])
        for di in ("", "-", "Sin información", "None"):
            with self.subTest(di=di), patch.object(views, "Verificar_empresa", return_value=2):
                response = views.PLANIFICACION_CITACION_ESTANQUE(
                    self.request(data={"accion": "guardar_di_new_jersey_p1", "di": di}),
                    self.citacion.pk,
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content)["di"], "")
        self.detalle.refresh_from_db()
        self.assertFalse(self.detalle.CDO_CDI)

    def test_edicion_di_no_se_habilita_en_nacional_ni_otro_flujo(self):
        self.detalle.CDO_CTIPO_RECEPCION = "NACIONAL"
        self.detalle.save(update_fields=["CDO_CTIPO_RECEPCION"])
        with patch.object(views, "Verificar_empresa", return_value=2):
            nacional = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(data={"accion": "guardar_di_new_jersey_p1", "di": "DI-REAL"}),
                self.citacion.pk,
            )
        self.assertEqual(nacional.status_code, 409)
        self.secuencia.SE_CCODIGO = "RECEPCION_ESTANQUE_SBH"
        self.secuencia.save(update_fields=["SE_CCODIGO"])
        with patch.object(views, "Verificar_empresa", return_value=2):
            otro_flujo = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(data={"accion": "guardar_di_new_jersey_p1", "di": "DI-REAL"}),
                self.citacion.pk,
            )
        self.assertEqual(otro_flujo.status_code, 404)
        self.detalle.refresh_from_db()
        self.assertFalse(self.detalle.CDO_CDI)

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False)
    def test_get_oculta_preview_con_flag_desactivada(self):
        with patch.object(views, "Verificar_empresa", return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(method="get"), self.citacion.pk
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(json.loads(response.content)["sap_recepcion_preview_enabled"])

    def test_post_manipulado_no_reemplaza_peso_heredado(self):
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "reservar_estanque_citacion",
                          return_value=(None, None)), \
             patch.object(views, "registrar_log_camion_no_planificado"):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(data={
                    "estanque": "TK08", "peso_informado": "99999",
                    "documentos_revisados": "1",
                }), self.citacion.pk
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['peso_informado_guia'], '24')
        self.assertEqual(
            DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                CAMP_NID=self.campo_peso).order_by("-id")
            .values_list("DO_CVALOR", flat=True).first(), "24000"
        )

    def test_generar_lotes_endpoint_persiste_sin_aceptar_item_browser(self):
        from apps.home.services import apertura_lote_new_jersey as apertura
        with patch.object(views, 'Verificar_empresa', return_value=2):
            first = views.PLANIFICACION_NEW_JERSEY_P1_GENERAR_LOTE_SAP(self.request(data={'item_code': 'INVENTADO'}), self.citacion.pk)
            second = views.PLANIFICACION_NEW_JERSEY_P1_GENERAR_LOTE_SAP(self.request(data={'item_code': 'INVENTADO'}), self.citacion.pk)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.status_code, 200, second.content)
        datos = json.loads(first.content)['lote_sap']
        self.assertEqual(datos['item_code'], '950105')
        self.assertEqual(len(datos['batches']), 2)
        self.assertEqual(datos, json.loads(second.content)['lote_sap'])
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_ASIGNACIONES).count(), 1)

    def _guardar_candidato_legacy(self):
        campo = CAMPO.objects.create(
            US_NID=self.user, EP_NID=self.empresa, CA_CTIPO="TEXTO",
            CA_CCODIGO=nj.CAMPO_LOTE_SAP_NEW_JERSEY_P1,
            CA_CETIQUETA="Lote SAP New Jersey", CA_BHABILITADO=True,
        )
        viejo = {
            "citacion": self.citacion.pk, "item_code": "950105",
            "tipo_lote": "PT", "correlativo": 768, "sufijo": "05",
            "batch_number": "LOTE-PT-950105-768-05",
            "fecha_hora": "2026-09-28T10:07:23-03:00",
        }
        DATO_OPERACION.objects.create(
            US_NID=self.user, EP_NID=self.empresa, SC_NID=self.secuencia,
            ET_NID=self.etapa, CAMP_NID=campo, CI_NID=self.citacion,
            DO_CVALOR=json.dumps(viejo), DO_FFECHAREGISTRO=timezone.now(),
        )
        return viejo

    def test_candidato_legacy_se_corrige_sin_nuevo_correlativo(self):
        viejo = self._guardar_candidato_legacy()
        with patch.object(nj, "_lote_existe_en_sap", return_value=False) as sap, \
             patch.object(nj.technical, "generar_lote_sap_recepcion_prosesa_piso_1") as contador, \
             patch.object(nj, "SapServiceLayerClient") as client:
            nuevo = nj.generar_y_guardar_lote_sap_new_jersey_p1(
                self.citacion, self.user
            )
        self.assertEqual(nuevo["batch_number"], "LOTE-PT-950105-768-01")
        self.assertEqual(nuevo["correlativo"], 768)
        self.assertEqual(nuevo["lote_anterior"], viejo["batch_number"])
        self.assertEqual(
            nuevo["fecha_hora_lote_anterior"], viejo["fecha_hora"]
        )
        self.assertEqual(
            nj.obtener_lote_sap_new_jersey_p1(self.citacion)["batch_number"],
            "LOTE-PT-950105-768-01",
        )
        self.assertEqual(
            DATO_OPERACION.objects.filter(
                CI_NID=self.citacion,
                CAMP_NID__CA_CCODIGO=nj.CAMPO_LOTE_SAP_NEW_JERSEY_P1,
            ).count(), 1,
        )
        sap.assert_called_once_with("950105", viejo["batch_number"])
        contador.assert_not_called()
        client.assert_not_called()

    def test_candidato_legacy_en_sap_no_se_modifica(self):
        viejo = self._guardar_candidato_legacy()
        with patch.object(nj, "_lote_existe_en_sap", return_value=True), \
             patch.object(nj.technical, "generar_lote_sap_recepcion_prosesa_piso_1") as contador:
            with self.assertRaisesRegex(
                nj.technical.GoodsReceiptDraftError, "ya existe en SAP"
            ):
                nj.generar_y_guardar_lote_sap_new_jersey_p1(
                    self.citacion, self.user
                )
        self.assertEqual(
            nj.obtener_lote_sap_new_jersey_p1(self.citacion)["batch_number"],
            viejo["batch_number"],
        )
        contador.assert_not_called()

    def test_ingreso_sap_ya_enviado_no_corrige_candidato_local(self):
        viejo = self._guardar_candidato_legacy()
        with patch.object(
            nj, "get_purchase_delivery_note_new_jersey_p1_status",
            return_value={"sent": True},
        ), patch.object(nj, "_lote_existe_en_sap") as sap:
            with self.assertRaisesRegex(
                nj.technical.GoodsReceiptDraftError, "ya fue creado"
            ):
                nj.generar_y_guardar_lote_sap_new_jersey_p1(
                    self.citacion, self.user
                )
        self.assertEqual(
            nj.obtener_lote_sap_new_jersey_p1(self.citacion)["batch_number"],
            viejo["batch_number"],
        )
        sap.assert_not_called()

    def test_generar_lote_exige_estanque_persistido_valido(self):
        self.detalle.CDO_CESTANQUE_DESTINO = ''
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "obtener_dato_estanque_operacional",
                          return_value=None), \
             patch.object(views, "generar_y_guardar_lote_sap_new_jersey_p1") as generar:
            response = views.PLANIFICACION_NEW_JERSEY_P1_GENERAR_LOTE_SAP(
                self.request(data={}), self.citacion.pk
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("estanque persistido válido", json.loads(response.content)["message"])
        generar.assert_not_called()

    def test_generar_lotes_acepta_destino_heredado(self):
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(views, 'obtener_dato_estanque_operacional', return_value=None):
            response = views.PLANIFICACION_NEW_JERSEY_P1_GENERAR_LOTE_SAP(self.request(data={}), self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(json.loads(response.content)['lote_sap']['batches']), 2)

    def test_candidato_historico_sin_apertura_no_habilita_ingreso(self):
        from apps.home.services import apertura_lote_new_jersey as apertura
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA).delete()
        base = {'item_code': '950105', 'tipo_lote': 'PT', 'correlativo': 768, 'sufijo': '01', 'batch_number': 'LOTE-PT-950105-768-01'}
        nj.guardar_lote_sap_new_jersey_p1(self.citacion, self.user, base)
        with patch.object(nj, 'SapServiceLayerClient') as client:
            preview = nj.build_purchase_delivery_note_new_jersey_p1(self.citacion)
        self.assertFalse(preview['ready_for_post'])
        self.assertIn('Falta apertura', ' '.join(preview['errors']))
        client.assert_not_called()

    def test_avance_exige_ingreso_sap_real(self):
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "obtener_dato_estanque_operacional",
                          return_value=SimpleNamespace(DO_CVALOR="TK08")):
            response = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(
                self.request(data={}), self.citacion.pk
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Debe crear el Ingreso SAP", json.loads(response.content)["message"])

    def test_endpoint_crear_ingreso_usa_sender_new_jersey(self):
        request = self.request(data={})
        with patch.object(views, "Verificar_empresa", return_value=2), \
             patch.object(views, "obtener_dato_estanque_operacional",
                          return_value=SimpleNamespace(DO_CVALOR="TK08")), \
             patch.object(views, "send_purchase_delivery_note_new_jersey_p1_to_sap",
                          return_value={"success": True, "status": {"sent": True}}) as sender:
            response = views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR(
                request, self.citacion.pk
            )
        self.assertEqual(response.status_code, 200)
        sender.assert_called_once()
