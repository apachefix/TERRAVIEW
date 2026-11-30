from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from apps.home import views


class QueryList(list):
    def exists(self):
        return bool(self)


class FakeValueField:
    def __init__(self, value=0):
        self.Value = value


class FakeFields:
    def __init__(self, value=0):
        self.field = FakeValueField(value)

    def Item(self, _key):
        return self.field


class FakeLinesToCreate:
    SAP_FIELDS = {
        'ItemDescription', 'AccountCode', 'LineTotal', 'Price', 'UnitPrice',
        'Quantity', 'ItemCode', 'WarehouseCode',
    }

    def __init__(self):
        self.current = {}
        self.captured = []

    def __setattr__(self, name, value):
        if name in self.SAP_FIELDS:
            self.current[name] = value
            return
        object.__setattr__(self, name, value)

    def __getattr__(self, name):
        if name in self.current:
            return self.current[name]
        raise AttributeError(name)

    def Add(self):
        self.captured.append(dict(self.current))
        self.current.clear()


class FakeOporToCreate:
    def __init__(self):
        self.Lines = FakeLinesToCreate()
        self.UserFields = SimpleNamespace(Fields=FakeFields())
        self.add_called = False

    def Add(self):
        self.add_called = True
        return 0


class FakeCreatedLines:
    def __init__(self, source, *, count_override=None, line_overrides=None):
        self.source = source
        self.index = 0
        self.count_override = count_override
        self.line_overrides = line_overrides or {}

    @property
    def Count(self):
        if self.count_override is not None:
            return self.count_override
        return len(self.source.captured)

    def SetCurrentLine(self, index):
        self.index = index

    def _value(self, name, default=None):
        override = self.line_overrides.get(self.index, {})
        if name in override:
            return override[name]
        return self.source.captured[self.index].get(name, default)

    @property
    def ItemCode(self):
        return self._value('ItemCode', '')

    @property
    def Quantity(self):
        return self._value('Quantity', 0)

    @property
    def UnitPrice(self):
        return self._value('UnitPrice', 0)

    @property
    def LineTotal(self):
        override = self.line_overrides.get(self.index, {})
        if 'LineTotal' in override:
            return override['LineTotal']
        return float(
            Decimal(str(self.Quantity)) * Decimal(str(self.UnitPrice))
        )

    @property
    def RowTotalFC(self):
        override = self.line_overrides.get(self.index, {})
        if 'RowTotalFC' in override:
            return override['RowTotalFC']
        return float(
            Decimal(str(self.Quantity)) * Decimal(str(self.UnitPrice))
        )


class FakeCreatedOpor:
    def __init__(
        self, source, *, doc_total=None, doc_total_fc=None,
        doc_currency='USD', doc_type=None, count_override=None,
        line_overrides=None,
    ):
        self.DocNum = 8933
        self.Lines = FakeCreatedLines(
            source,
            count_override=count_override,
            line_overrides=line_overrides,
        )
        self._source = source
        self._doc_total = doc_total
        self._doc_total_fc = doc_total_fc
        self.DocCurrency = doc_currency
        self._doc_type = doc_type

    def GetByKey(self, _doc_entry):
        return True

    @property
    def DocType(self):
        if self._doc_type is not None:
            return self._doc_type
        return self._source.owner.DocType

    @property
    def DocTotal(self):
        if self._doc_total is not None:
            return self._doc_total
        neto = Decimal('0')
        for indice in range(self.Lines.Count):
            self.Lines.SetCurrentLine(indice)
            neto += Decimal(str(self.Lines.LineTotal))
        return float(neto * Decimal('1.19'))

    @property
    def DocTotalFc(self):
        if self._doc_total_fc is not None:
            return self._doc_total_fc
        neto = Decimal('0')
        for indice in range(self.Lines.Count):
            self.Lines.SetCurrentLine(indice)
            neto += Decimal(str(self.Lines.RowTotalFC))
        return float(neto * Decimal('1.19'))


class FakeCurrency:
    def __init__(self, decimals_mode):
        self.Decimals = decimals_mode

    def GetByKey(self, _currency):
        return True


class FakeCompanyService:
    def __init__(self, main_currency, totals_accuracy):
        self.admin = SimpleNamespace(
            LocalCurrency=main_currency,
            TotalsAccuracy=totals_accuracy,
        )

    def GetAdminInfo(self):
        return self.admin


class FakeCompany:
    def __init__(
        self, *, doc_total=None, doc_total_fc=None, doc_currency='USD',
        main_currency='USD', currency_decimals_mode=3, totals_accuracy=2,
        doc_type=None, count_override=None, line_overrides=None,
    ):
        self.opor = FakeOporToCreate()
        self.opor.Lines.owner = self.opor
        self.created = FakeCreatedOpor(
            self.opor.Lines,
            doc_total=doc_total,
            doc_total_fc=doc_total_fc,
            doc_currency=doc_currency,
            doc_type=doc_type,
            count_override=count_override,
            line_overrides=line_overrides,
        )
        self.Connected = False
        self._opor_calls = 0
        self.currency = FakeCurrency(currency_decimals_mode)
        self.company_service = FakeCompanyService(
            main_currency, totals_accuracy,
        )

    def GetBusinessObject(self, object_type):
        if object_type == views.OPOR:
            self._opor_calls += 1
            return self.opor if self._opor_calls == 1 else self.created
        if object_type == 305:
            return SimpleNamespace(
                GetCurrencyRate=lambda *_args: SimpleNamespace(
                    Fields=FakeFields(1)
                )
            )
        if object_type == views.SAP_OBJECT_CURRENCIES:
            return self.currency
        raise AssertionError(f'Objeto SAP inesperado: {object_type}')

    def GetCompanyService(self):
        return self.company_service

    def GetNewObjectKey(self):
        return '14047'


class CrearOcArticulosImportesTests(SimpleTestCase):
    def _proforma(self, subtotal):
        subtotal = Decimal(str(subtotal))
        return SimpleNamespace(
            id=1312,
            EP_NID_id=1,
            PRO_DOC_ENTRY=None,
            PRO_DOC_NUM=None,
            PRO_BSOLOEXTRAS=False,
            PRO_CTIPO='DESPACHO',
            PRO_NSUBTOTAL=subtotal,
            PRO_NTOTAL=subtotal * Decimal('1.19'),
            SN_NID=SimpleNamespace(SN_CCODIGO_SAP='P77061844'),
        )

    def _flete(self, pk, valor, item='FLT002', cuenta='50102001'):
        return SimpleNamespace(
            CI_NID_id=pk,
            CIP_NSUBTOTAL=Decimal(str(valor)),
            GET_ITEM_CODE=lambda: (item, cuenta),
        )

    def _extra(
        self, pk, valor, ingreso=True, item='EXT001', cuenta='50102014',
    ):
        maestro = SimpleNamespace(
            EXT_CNOMBRE=f'EXTRA {pk}',
            EXT_CARTICULOSAP=item,
            EXT_CCUENTASAP=cuenta,
        )
        return SimpleNamespace(
            id=pk,
            EPR_NVALOR=Decimal(str(valor)),
            EPR_BINGRESO=ingreso,
            CIE_NID=SimpleNamespace(
                CI_NID=SimpleNamespace(id=38914),
                CI_NID_id=38914,
                EXT_NID=maestro,
            ),
        )

    def _manual(
        self, pk, cantidad, precio, item='MAN001', cuenta='50102020',
    ):
        return SimpleNamespace(
            id=pk,
            LP_NCANTIDAD=cantidad,
            LP_NPRECIO_UNITARIO=Decimal(str(precio)),
            LP_CDESCRIPCION=f'Manual {pk}',
            GET_ITEM_CODE=lambda: (item, cuenta),
        )

    def _crear(
        self, *, fletes=(), extras=(), manuales=(), doc_total=None,
        doc_total_fc=None, doc_currency='USD', main_currency='USD',
        currency_decimals_mode=3, totals_accuracy=2, doc_type=None,
        count_override=None, line_overrides=None, proforma_id=1312,
    ):
        neto = sum((linea.CIP_NSUBTOTAL for linea in fletes), Decimal('0'))
        neto += sum((
            extra.EPR_NVALOR if extra.EPR_BINGRESO else -extra.EPR_NVALOR
            for extra in extras
        ), Decimal('0'))
        neto += sum((
            Decimal(str(linea.LP_NCANTIDAD)) * linea.LP_NPRECIO_UNITARIO
            for linea in manuales
        ), Decimal('0'))
        proforma = self._proforma(neto)
        proforma.id = proforma_id
        proforma.PRO_BSOLOEXTRAS = bool(extras and not fletes and not manuales)
        company = FakeCompany(
            doc_total=doc_total,
            doc_total_fc=doc_total_fc,
            doc_currency=doc_currency,
            main_currency=main_currency,
            currency_decimals_mode=currency_decimals_mode,
            totals_accuracy=totals_accuracy,
            doc_type=doc_type,
            count_override=count_override,
            line_overrides=line_overrides,
        )
        with (
            patch.object(views.PROFORMA.objects, 'get', return_value=proforma),
            patch.object(
                views.CITACION_PROFORMA.objects, 'filter',
                return_value=QueryList(fletes),
            ),
            patch.object(
                views.EXTRA_PROFORMA.objects, 'filter',
                return_value=QueryList(extras),
            ),
            patch.object(
                views.LINEA_PROFORMA.objects, 'filter',
                return_value=QueryList(manuales),
            ),
            patch.object(
                views, 'es_proforma_mensual_terramar', return_value=False,
            ),
            patch.object(views, 'categoria_proforma', return_value=''),
            patch.object(
                views, 'debe_bloquear_extra_combustible', return_value=False,
            ),
            patch.object(views, 'get_sap_proforma_series', return_value=79),
            patch.object(views, 'sapConnect', return_value=company),
            patch.object(views, 'validate_sap_di_company'),
            patch.object(
                views.pywintypes, 'Time', side_effect=lambda value: value,
            ),
            patch.object(views, 'disconnect_sap_company'),
        ):
            with self.assertLogs('apps.home.views', level='INFO') as logs:
                resultado = views.CREAR_OC(proforma.id)
        return resultado, company, '\n'.join(logs.output)

    def test_flete_crea_linea_de_articulo_con_unit_price(self):
        resultado, company, logs = self._crear(
            fletes=[self._flete(38914, 154345)],
        )

        self.assertTrue(resultado[0], resultado)
        self.assertEqual(company.opor.DocType, views.DOCUMENT_TYPE_ITEMS)
        self.assertEqual(company.opor.Lines.captured, [{
            'ItemDescription': 'Servicio de transporte - citación 38914',
            'ItemCode': 'FLT002',
            'Quantity': 1.0,
            'UnitPrice': 154345.0,
            'AccountCode': '50102001',
            'WarehouseCode': 'EP',
        }])
        self.assertNotIn('LineTotal', company.opor.Lines.captured[0])
        self.assertNotIn('Price', company.opor.Lines.captured[0])
        self.assertIn('item_code=FLT002', logs)
        self.assertIn('precio_unitario=154345', logs)
        self.assertIn('DocCur=USD MainCurncy=USD', logs)
        self.assertIn('line_amount_field=LineTotal', logs)
        self.assertIn('document_amount_field=DocTotal', logs)

    def test_moneda_extranjera_caso_real_1310_usa_totales_fc_y_redondeo_clp(self):
        resultado, _company, logs = self._crear(
            proforma_id=1310,
            fletes=[self._flete(38914, 154345)],
            main_currency='USD', doc_currency='CLP',
            currency_decimals_mode=1,
            doc_total=180.4833, doc_total_fc=183671,
            line_overrides={0: {
                'LineTotal': 151.6666,
                'RowTotalFC': 154345,
            }},
        )

        self.assertTrue(resultado[0], resultado)
        self.assertIn('DocCur=CLP MainCurncy=USD', logs)
        self.assertIn('line_amount_field=RowTotalFC', logs)
        self.assertIn('document_amount_field=DocTotalFc', logs)
        self.assertIn('expected_doc_total=183670.55', logs)
        self.assertIn('persisted_doc_total=183671', logs)

    def test_moneda_extranjera_caso_real_1311_valida_dos_lineas_fc(self):
        resultado, _company, _logs = self._crear(
            proforma_id=1311,
            fletes=[
                self._flete(38914, 45000),
                self._flete(38919, 15000),
            ],
            main_currency='USD', doc_currency='CLP',
            currency_decimals_mode=1,
            doc_total=70.1625, doc_total_fc=71400,
            line_overrides={
                0: {'LineTotal': 44.218, 'RowTotalFC': 45000},
                1: {'LineTotal': 14.739, 'RowTotalFC': 15000},
            },
        )

        self.assertTrue(resultado[0], resultado)

    def test_moneda_extranjera_caso_real_1315_valida_doce_lineas_fc(self):
        fletes = [self._flete(39000 + indice, 154345) for indice in range(12)]
        overrides = {
            indice: {'LineTotal': 151.6666, 'RowTotalFC': 154345}
            for indice in range(12)
        }
        resultado, _company, _logs = self._crear(
            proforma_id=1315,
            fletes=fletes,
            main_currency='USD', doc_currency='CLP',
            currency_decimals_mode=1,
            doc_total=2165.8, doc_total_fc=2204047,
            line_overrides=overrides,
        )

        self.assertTrue(resultado[0], resultado)

    def test_moneda_extranjera_rechaza_diferencia_real_en_total_frgn(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 154345)],
            main_currency='USD', doc_currency='CLP',
            currency_decimals_mode=1,
            doc_total_fc=183671,
            line_overrides={0: {
                'LineTotal': 151.6666,
                'RowTotalFC': 150000,
            }},
        )

        self.assertFalse(resultado[0])
        self.assertIn('neto persistido en la línea', resultado[1]['error'])
        self.assertIn('RowTotalFC', resultado[1]['error'])

    def test_moneda_extranjera_rechaza_total_fuera_del_redondeo_clp(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 154345)],
            main_currency='USD', doc_currency='CLP',
            currency_decimals_mode=1,
            doc_total_fc=183700,
            line_overrides={0: {'RowTotalFC': 154345}},
        )

        self.assertFalse(resultado[0])
        self.assertIn('total del documento', resultado[1]['error'])
        self.assertIn('DocTotalFc', resultado[1]['error'])

    def test_despacho_y_recepcion_conservan_item_y_cuenta(self):
        resultado, company, _logs = self._crear(fletes=[
            self._flete(38914, 154345, 'FLT002', '50102001'),
            self._flete(38919, 463035, 'FLT001', '10103005'),
        ])

        self.assertTrue(resultado[0], resultado)
        self.assertEqual(
            [(linea['ItemCode'], linea['AccountCode'])
             for linea in company.opor.Lines.captured],
            [('FLT002', '50102001'), ('FLT001', '10103005')],
        )
        self.assertEqual(
            sum(
                Decimal(str(linea['Quantity']))
                * Decimal(str(linea['UnitPrice']))
                for linea in company.opor.Lines.captured
            ),
            Decimal('617380.00'),
        )

    def test_extra_positivo_y_descuento_usan_precio_unitario_con_signo(self):
        resultado, company, _logs = self._crear(extras=[
            self._extra(1, 25000, True, 'EXT001', '50102014'),
            self._extra(2, 5000, False, 'EXT002', '50102013'),
            self._extra(3, 1000, True, 'EXT003', '50102020'),
        ])

        self.assertTrue(resultado[0], resultado)
        self.assertEqual(
            [(linea['ItemCode'], linea['UnitPrice'], linea['AccountCode'])
             for linea in company.opor.Lines.captured],
            [
                ('EXT001', 25000.0, '50102014'),
                ('EXT002', -5000.0, '50102013'),
                ('EXT003', 1000.0, '50102020'),
            ],
        )
        self.assertTrue(all(
            linea['Quantity'] == 1.0 and linea['WarehouseCode'] == 'EP'
            for linea in company.opor.Lines.captured
        ))

    def test_linea_manual_conserva_cantidad_y_precio_unitario(self):
        resultado, company, _logs = self._crear(
            manuales=[self._manual(7, 3, '10000')],
        )

        self.assertTrue(resultado[0], resultado)
        self.assertEqual(company.opor.Lines.captured[0], {
            'ItemDescription': 'Manual 7',
            'ItemCode': 'MAN001',
            'Quantity': 3.0,
            'UnitPrice': 10000.0,
            'AccountCode': '50102020',
            'WarehouseCode': 'EP',
        })
        self.assertEqual(
            Decimal(str(company.opor.Lines.captured[0]['Quantity']))
            * Decimal(str(company.opor.Lines.captured[0]['UnitPrice'])),
            Decimal('30000.00'),
        )

    def test_linea_cero_bloquea_antes_de_opor_add(self):
        resultado, company, _logs = self._crear(
            fletes=[self._flete(38914, 0)],
        )

        self.assertFalse(resultado[0])
        self.assertIn('igual a 0', resultado[1])
        self.assertFalse(company.opor.add_called)

    def test_suma_neta_cero_bloquea_antes_de_opor_add(self):
        resultado, company, _logs = self._crear(extras=[
            self._extra(1, 5000, True),
            self._extra(2, 5000, False),
        ])

        self.assertFalse(resultado[0])
        self.assertIn('suma neta', resultado[1])
        self.assertFalse(company.opor.add_called)

    def test_sap_total_cero_devuelve_error_con_docentry(self):
        resultado, company, _logs = self._crear(
            fletes=[self._flete(38914, 617380)], doc_total=0,
        )

        self.assertFalse(resultado[0])
        self.assertTrue(company.opor.add_called)
        self.assertEqual(resultado[1]['doc_entry'], '14047')
        self.assertIn('total igual a cero', resultado[1]['error'])

    def test_sap_tipo_servicio_no_autoriza(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)], doc_type=1,
        )

        self.assertFalse(resultado[0])
        self.assertIn('distinto de Artículos', resultado[1]['error'])

    def test_sap_con_cantidad_lineas_distinta_no_autoriza(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)], count_override=0,
        )

        self.assertFalse(resultado[0])
        self.assertIn('cantidad de líneas', resultado[1]['error'])

    def test_sap_sin_item_code_no_autoriza(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)],
            line_overrides={0: {'ItemCode': ''}},
        )

        self.assertFalse(resultado[0])
        self.assertIn('sin ItemCode', resultado[1]['error'])

    def test_sap_con_cantidad_no_positiva_no_autoriza(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)],
            line_overrides={0: {'Quantity': 0}},
        )

        self.assertFalse(resultado[0])
        self.assertIn('cantidad no positiva', resultado[1]['error'])

    def test_sap_con_precio_unitario_distinto_no_autoriza(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)],
            line_overrides={0: {'UnitPrice': 0}},
        )

        self.assertFalse(resultado[0])
        self.assertIn('precio unitario', resultado[1]['error'])

    def test_moneda_local_usa_line_total_aunque_row_total_fc_coincida(self):
        resultado, _company, _logs = self._crear(
            fletes=[self._flete(38914, 1000)],
            main_currency='USD', doc_currency='USD',
            line_overrides={0: {'LineTotal': 900, 'RowTotalFC': 1000}},
        )

        self.assertFalse(resultado[0])
        self.assertIn('neto persistido en la línea', resultado[1]['error'])

    def test_oc_invalida_con_docentry_permanece_sin_autorizar(self):
        proforma = SimpleNamespace(
            pk=1312,
            EP_NID_id=1,
            PRO_DOC_ENTRY=None,
            PRO_CESTADO='APROBADO',
            PRO_BBORRADOR=True,
            PRO_FOLIO=None,
            save=Mock(),
        )

        with patch.object(views.SYSLOGGER.objects, 'create') as crear_log:
            persistida = views._persistir_doc_entry_sap_pendiente(
                proforma,
                SimpleNamespace(id=7),
                {
                    'doc_entry': '14047',
                    'doc_num': '8933',
                    'error': 'OC SAP creada con validación posterior fallida.',
                },
            )

        self.assertTrue(persistida)
        self.assertEqual(proforma.PRO_DOC_ENTRY, 14047)
        self.assertEqual(proforma.PRO_CESTADO, 'APROBADO')
        self.assertTrue(proforma.PRO_BBORRADOR)
        proforma.save.assert_called_once_with(
            update_fields=['PRO_DOC_ENTRY', 'PRO_FOLIO'],
        )
        crear_log.assert_called_once()
