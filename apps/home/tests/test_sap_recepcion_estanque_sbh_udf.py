from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from apps.integrations.sap_b1 import sap_recepcion as sap


class DraftRecepcionEstanqueSbhUdfTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(
            id=38832, EP_NID_id=2, CI_CTIPO="RECEPCION",
            CI_CTIPODOCUMENTO="GD", CI_CNUMERODOCUMENTO="56474",
            SC_NID=SimpleNamespace(SE_CCODIGO="RECEPCION_ESTANQUE_SBH"),
        )
        self.detalle = SimpleNamespace(
            CDO_CTIPO_RECEPCION="IMPORTACION",
            CDO_CCDA="CDA plan", CDO_CDI="DI plan", CDO_CBL="BL plan",
            CDO_CNAVE_NAVIERA="Nave plan", CDO_CFECHA_PRODUCCION="01012026",
            CDO_CFECHA_VENCIMIENTO="01012027", CDO_CSUI="SUI plan",
            CDO_CBL_CONTENEDOR="", CDO_CPEDIDO_SAP="6880",
            CDO_CCODIGO_SAP="950105", CDO_CINSUMO="ACIDOS GRASOS MARINOS EWOS",
            CDO_CPROVEEDOR_CODIGO="P77424780", CDO_CPRODUCTOR="EWOS",
            CDO_NCANTIDAD_DISPONIBLE=24,
        )
        self.camion = SimpleNamespace(
            id=172, CPA_CTIPO_RECEPCION="IMPORTACION",
            CPA_CRUT_TRANSPORTISTA="76000000-0", CPA_CTRANSPORTISTA_DECLARADO="Transporte prueba",
            CPA_CRUT_CONDUCTOR="12345678-5", CPA_CNOMBRE_CONDUCTOR="Conductor prueba",
            CPA_CTELEFONO_CONDUCTOR="912345678", CPA_CCODIGO_PAIS_TELEFONO="+56",
            CPA_CPATENTE="QA1234", CPA_CPATENTE_RAMPLA="", transporte_a_cargo="CLIENTE",
            CPA_CCDA="CDA patio", CPA_CDI="DI patio",
            CPA_CBL="BL patio", CPA_CNAVE_NAVIERA="Nave patio",
            CPA_CFECHAPRODUCCION="15052026",
            CPA_CFECHAVENCIMIENTOPRODUCTO="15052027", CPA_CSUI="8525554",
        )
        self.linea = {
            "LineNum": 1, "ItemCode": "950105", "OpenQuantity": 24,
            "Quantity": 24, "UoMCode": "MT", "LineStatus": "bost_Open",
            "LineTotal": 16927.93,
            "UnitPrice": 100, "DiscountPercent": 0, "Currency": "USD",
            "UnitsOfMeasurment": 1, "UoMEntry": 2,
        }
        self.client = MagicMock()
        self.client.get_json.return_value = {
            "CardCode": "P77424780", "DocCurrency": "USD", "DocumentLines": [self.linea],
        }
        self.client.post_draft.return_value = {
            "status_code": 201, "data": {"DocEntry": 9001, "DocNum": 9002},
        }

    def _mocks(self):
        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(patch('apps.integrations.sap_b1.recepcion_valorizacion.configuracion_moneda',
            return_value={'moneda_local': 'USD', 'decimales': 2}))
        stack.enter_context(patch.object(sap, "_latest_detail", return_value=self.detalle))
        stack.enter_context(patch.object(sap, "_resolve_doc_entry", return_value=6880))
        stack.enter_context(patch.object(sap, "_dato_valor", side_effect=lambda _c, code: "24000" if code == sap.CAMPO_PESO_INFORMADO_GUIA else ""))
        stack.enter_context(patch.object(sap, "get_batch_number_from_citation", return_value=""))
        stack.enter_context(patch.object(sap, "get_plant_destination_from_citation", return_value="TK10"))
        stack.enter_context(patch.object(sap, "find_matching_purchase_order_line", return_value=(self.linea, "Linea encontrada")))
        stack.enter_context(patch.object(sap, "_draft_series", return_value=17))
        stack.enter_context(patch.object(sap, "get_goods_receipt_draft_status", return_value={"sent": False}))
        stack.enter_context(patch.object(sap, "load_config", return_value=SimpleNamespace(company_db="TEST", username="test")))
        stack.enter_context(patch.object(sap, "normalize_sap_environment", return_value="PROD"))
        stack.enter_context(patch.object(sap, "SapServiceLayerClient", return_value=self.client))
        stack.enter_context(patch.object(sap.timezone, "localdate", return_value=date(2026, 10, 22)))
        stack.enter_context(patch.object(sap.CAMION_PATIO.objects, "filter", return_value=MagicMock()))
        sap.CAMION_PATIO.objects.filter.return_value.order_by.return_value.first.return_value = self.camion
        sap.CAMION_PATIO.objects.filter.return_value.select_related.return_value.order_by.return_value.first.return_value = self.camion
        return stack

    def preview(self):
        return sap.build_goods_receipt_draft_preview_from_peso_guia(self.citacion)

    def test_camion_patio_prevalece_y_udf_estan_en_su_nivel_sap(self):
        with self._mocks():
            preview = self.preview()
        self.assertEqual(preview["errors"], [])
        payload = preview["payload"]
        linea = payload["DocumentLines"][0]
        self.assertEqual(payload["U_HCO_BL"], "BL patio")
        self.assertNotIn("U_HCO_BL", linea)
        self.assertEqual(linea["U_CDA"], "CDA patio")
        self.assertEqual(linea["U_DI"], "DI patio")
        self.assertEqual(linea["U_HCO_NAVIERAS"], "Nave patio")
        self.assertEqual(linea["U_HCO_FVEN"], "2026-05-15T00:00:00")
        self.assertEqual(linea["U_NXFlote"], "2027-05-15T00:00:00")
        self.assertEqual(linea["U_SUI"], "8525554")
        self.assertEqual(linea["BaseEntry"], 6880)
        self.assertEqual(linea["BaseLine"], 1)
        self.assertEqual(linea["WarehouseCode"], "TK10")
        self.assertEqual(preview["source_data"]["datos_documentales"]["fuentes"]["sui"], "CAMION_PATIO.CPA_CSUI")
        self.client.post_draft.assert_not_called()

    def test_fallback_planificacion_y_omision_campos_opcionales(self):
        self.camion.CPA_CCDA = ""
        self.camion.CPA_CDI = "-"
        self.camion.CPA_CBL = "None"
        self.camion.CPA_CNAVE_NAVIERA = "Sin información"
        self.camion.CPA_CFECHAPRODUCCION = ""
        self.detalle.CDO_CCDA = ""
        self.detalle.CDO_CDI = "-"
        self.detalle.CDO_CBL = ""
        self.detalle.CDO_CNAVE_NAVIERA = ""
        self.detalle.CDO_CFECHA_PRODUCCION = ""
        with self._mocks():
            preview = self.preview()
        payload = preview["payload"]
        linea = payload["DocumentLines"][0]
        for campo in ("U_CDA", "U_DI", "U_HCO_NAVIERAS", "U_HCO_FVEN"):
            self.assertNotIn(campo, linea)
        self.assertNotIn("U_HCO_BL", payload)
        self.assertEqual(linea["U_NXFlote"], "2027-05-15T00:00:00")
        self.assertEqual(linea["U_SUI"], "8525554")
        self.camion.CPA_CSUI = ""
        with self._mocks():
            fallback = self.preview()
        self.assertEqual(fallback["payload"]["DocumentLines"][0]["U_SUI"], "SUI plan")
        self.assertEqual(fallback["source_data"]["datos_documentales"]["fuentes"]["sui"], "CITACION_DETALLE_OPERACIONAL.CDO_CSUI")

    def test_bl_validado_en_ingreso_prevalece_sobre_planificacion(self):
        self.camion.CPA_CBL = ""
        with self._mocks(), patch.object(
            sap, "_dato_valor",
            side_effect=lambda _c, code: {
                sap.CAMPO_PESO_INFORMADO_GUIA: "24000",
                "ING_BL": "BL ingreso",
            }.get(code, ""),
        ):
            preview = self.preview()
        self.assertEqual(preview["payload"]["U_HCO_BL"], "BL ingreso")
        self.assertEqual(preview["source_data"]["datos_documentales"]["fuentes"]["bl"], "DATO_OPERACION.ING_BL")

    def test_sui_o_vencimiento_ausente_no_consultan_ni_envian_sap(self):
        for campo_patio, campo_detalle in (
            ("CPA_CSUI", "CDO_CSUI"),
            ("CPA_CFECHAVENCIMIENTOPRODUCTO", "CDO_CFECHA_VENCIMIENTO"),
        ):
            with self.subTest(campo=campo_patio):
                self.client.reset_mock()
                previo_patio = getattr(self.camion, campo_patio)
                previo_detalle = getattr(self.detalle, campo_detalle)
                setattr(self.camion, campo_patio, "")
                setattr(self.detalle, campo_detalle, "")
                with self._mocks(), patch.object(sap, "get_goods_receipt_draft_guide_status", return_value={"sent": False}):
                    preview = self.preview()
                    resultado = sap.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, SimpleNamespace(username="calidad"))
                self.assertTrue(preview["errors"])
                self.assertEqual(preview["payload"], {})
                self.assertFalse(resultado["success"])
                self.client.get_json.assert_not_called()
                self.client.post_draft.assert_not_called()
                setattr(self.camion, campo_patio, previo_patio)
                setattr(self.detalle, campo_detalle, previo_detalle)

    def test_nacional_sin_sui_no_bloquea_draft_y_no_agrega_udf(self):
        self.camion.CPA_CTIPO_RECEPCION = "NACIONAL"
        self.camion.CPA_CSUI = ""
        self.detalle.CDO_CSUI = ""
        self.camion.CPA_CFECHAPRODUCCION = ""
        self.detalle.CDO_CFECHA_PRODUCCION = ""
        with self._mocks(), patch.object(
            sap, "get_goods_receipt_draft_guide_status", return_value={"sent": False},
        ), patch.object(sap, "_save_guide_send_log"):
            preview = self.preview()
            resultado = sap.send_goods_receipt_draft_from_peso_guia_to_sap(
                self.citacion, SimpleNamespace(username="calidad"),
            )
        self.assertEqual(preview["errors"], [])
        self.assertEqual(
            preview["source_data"]["datos_documentales"]["fuentes"]["tipo_recepcion"],
            "CAMION_PATIO.CPA_CTIPO_RECEPCION",
        )
        self.assertNotIn("U_SUI", preview["payload"]["DocumentLines"][0])
        self.assertTrue(resultado["success"], resultado)
        self.client.post_draft.assert_called_once()

    def test_nacional_con_sui_conserva_udf_actual(self):
        self.camion.CPA_CTIPO_RECEPCION = "NACIONAL"
        with self._mocks():
            preview = self.preview()
        self.assertEqual(preview["errors"], [])
        self.assertEqual(preview["payload"]["DocumentLines"][0]["U_SUI"], "8525554")

    def test_patio_sin_apertura_importacion_sin_sui_permite_preview(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.camion.CPA_CSUI = self.detalle.CDO_CSUI = ""
        with self._mocks():
            preview = self.preview()
        self.assertEqual(preview['errors'], [])
        self.assertNotIn('U_SUI', preview['payload']['DocumentLines'][0])
        self.assertNotIn('BatchNumbers', preview['payload']['DocumentLines'][0])
        self.client.post_draft.assert_not_called()

    def test_excepcion_sui_exige_sin_apertura_explicita(self):
        self.camion.CPA_CSUI = self.detalle.CDO_CSUI = ""
        for patio, apertura in ((True, True), (True, None), (False, True), (False, None)):
            with self.subTest(patio=patio, apertura=apertura):
                self.client.reset_mock()
                self.citacion.CI_BMUESTREO_PATIO = patio
                self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
                with self._mocks():
                    preview = self.preview()
                self.assertIn('No se puede aprobar: falta SUI del ingreso de camion en patio.', preview['errors'])
                self.client.get_json.assert_not_called()

    def test_sin_apertura_sui_opcional_con_calidad_en_planta(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.camion.CPA_CSUI = self.detalle.CDO_CSUI = ""
        for patio in (False, None):
            with self.subTest(patio=patio), self._mocks():
                self.citacion.CI_BMUESTREO_PATIO = patio
                preview = self.preview()
                self.assertEqual(preview['errors'], [])
                self.assertNotIn('U_SUI', preview['payload']['DocumentLines'][0])

    def test_patio_sin_apertura_sigue_exigiendo_vencimiento(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.camion.CPA_CSUI = self.detalle.CDO_CSUI = ""
        self.camion.CPA_CFECHAVENCIMIENTOPRODUCTO = self.detalle.CDO_CFECHA_VENCIMIENTO = ""
        with self._mocks():
            preview = self.preview()
        self.assertIn('No se puede aprobar: falta fecha de vencimiento del producto.', preview['errors'])
        self.client.get_json.assert_not_called()

    def test_nacional_sin_vencimiento_sigue_bloqueado(self):
        self.camion.CPA_CTIPO_RECEPCION = "NACIONAL"
        self.camion.CPA_CSUI = ""
        self.detalle.CDO_CSUI = ""
        self.camion.CPA_CFECHAVENCIMIENTOPRODUCTO = ""
        self.detalle.CDO_CFECHA_VENCIMIENTO = ""
        with self._mocks():
            preview = self.preview()
        self.assertTrue(any("falta fecha de vencimiento" in error for error in preview["errors"]))
        self.client.get_json.assert_not_called()

    def test_otro_dato_obligatorio_ausente_bloquea_consulta_sap(self):
        casos = (
            ("CI_CNUMERODOCUMENTO", "GUIA INVALIDA"),
            ("CDO_CPROVEEDOR_CODIGO", ""),
            ("CDO_CCODIGO_SAP", ""),
        )
        for campo, valor in casos:
            with self.subTest(campo=campo):
                objeto = self.citacion if campo.startswith("CI_") else self.detalle
                previo = getattr(objeto, campo)
                setattr(objeto, campo, valor)
                self.client.reset_mock()
                with self._mocks():
                    preview = self.preview()
                self.assertTrue(preview["errors"])
                self.assertEqual(preview["payload"], {})
                self.client.get_json.assert_not_called()
                setattr(objeto, campo, previo)
        for nombre, objetivo, retorno in (
            ("DocEntry", "_resolve_doc_entry", None),
            ("WarehouseCode", "get_plant_destination_from_citation", ""),
        ):
            with self.subTest(campo=nombre):
                self.client.reset_mock()
                with self._mocks(), patch.object(sap, objetivo, return_value=retorno):
                    preview = self.preview()
                self.assertTrue(preview["errors"])
                self.assertEqual(preview["payload"], {})
                self.client.get_json.assert_not_called()

    def test_fecha_invalida_no_se_envia_sap(self):
        self.camion.CPA_CFECHAVENCIMIENTOPRODUCTO = "31/02/2027"
        self.client.reset_mock()
        with self._mocks():
            preview = self.preview()
        self.assertTrue(any("Fecha de vencimiento invalida" in error for error in preview["errors"]))
        self.client.get_json.assert_not_called()

    def test_preview_envio_comparten_builder_y_reintento_no_duplica(self):
        estado = {"sent": False}
        with self._mocks(), patch.object(sap, "get_goods_receipt_draft_guide_status", side_effect=lambda _c: estado), patch.object(sap, "_save_guide_send_log"):
            preview = self.preview()
            enviado = sap.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, SimpleNamespace(username="calidad"))
            self.assertTrue(enviado["success"], enviado)
            self.assertEqual(self.client.post_draft.call_args.args[0], preview["payload"])
            estado = {"sent": True, "docentry": 9001}
            repetido = sap.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, SimpleNamespace(username="calidad"))
        self.assertFalse(repetido["success"])
        self.assertEqual(self.client.post_draft.call_count, 1)

    def test_otras_secuencias_no_reciben_udf_nuevos(self):
        self.citacion.SC_NID.SE_CCODIGO = "RECEPCION_OTRA"
        with self._mocks():
            preview = self.preview()
        self.assertNotIn("U_HCO_BL", preview["payload"])
        linea = preview["payload"]["DocumentLines"][0]
        for campo in ("U_CDA", "U_DI", "U_HCO_NAVIERAS", "U_HCO_FVEN", "U_NXFlote", "U_SUI"):
            self.assertNotIn(campo, linea)

    def test_empresa_1_no_recibe_udf_nuevos(self):
        self.citacion.EP_NID_id = 1
        with self._mocks():
            preview = self.preview()
        self.assertNotIn("U_HCO_BL", preview["payload"])
        self.assertNotIn("U_SUI", preview["payload"]["DocumentLines"][0])
