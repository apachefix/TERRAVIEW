"""El borrador 3646 puede llegar sin Reference2 solo antes del PATCH conciliado."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from apps.home.services import recuperacion_sbh as recuperacion


class ReferenciaHistoricaSBHTests(SimpleTestCase):
    def setUp(self):
        self.registro = SimpleNamespace(
            CI_NID_id=40397, CI_NID=SimpleNamespace(EP_NID_id=2), id=108, clave='uuid-108',
            docentry=None, payload={'Reference2': 'TV40397'},
            preparacion={'borrador_docentry': 3646,
                         'borrador_payload': {'CardCode': 'PE0105', 'Comments': 'Identificador de creación'}},
        )
        self.linea = {
            'LineNum': 1, 'BaseType': 22, 'BaseEntry': 7657, 'BaseLine': 0,
            'ItemCode': '800099', 'WarehouseCode': 'TK01', 'U_CONTAINER': 'MSBU1428233',
            'Quantity': 21.61, 'UoMCode': 'MT', 'U_NXTicket': None, 'BatchNumbers': [],
        }
        self.draft = {
            'DocEntry': 3646, 'DocObjectCode': '20', 'DocumentStatus': 'bost_Open',
            'Cancelled': 'tNO', 'CardCode': 'PE0105', 'FolioPrefixString': 'GD',
            'FolioNumber': 60257, 'Reference2': None, 'Comments': 'Texto comercial del pedido 10001241',
            'DocumentLines': [self.linea],
        }
        self.pedido = {
            'DocEntry': 7657, 'DocNum': 10001241, 'CardCode': 'PE0105',
            'DocumentLines': [{
                'LineNum': 0, 'ItemCode': '800099', 'LineStatus': 'bost_Open',
                'WarehouseCode': 'Z_DESCAR', 'U_CONTAINER': 'MSBU1428233',
            }],
        }
        self.cliente = Mock(spec=['get_json'])
        self.cliente.get_json.side_effect = lambda ruta, *_: {
            'Drafts(3646)': self.draft, 'PurchaseOrders(7657)': self.pedido,
        }[ruta]
        filas = patch.object(recuperacion.sap_di_api, '_rows', return_value=[])
        self.opdn = filas.start()
        self.addCleanup(filas.stop)

    def leer(self):
        return recuperacion.previo(self.registro, self.cliente)

    def test_lectura_conciliada_sin_modificar_el_borrador(self):
        antes = deepcopy(self.draft)
        self.assertEqual(self.leer(), antes)
        self.assertEqual(self.draft, antes)
        sql, parametros = self.opdn.call_args.args
        self.assertIn('"draftKey" = ?', sql)
        self.assertIn('"Ref2" = ?', sql)
        self.assertIn('"FolioNum" = ?', sql)
        self.assertEqual(parametros[:2], [3646, 'TV40397'])
        self.assertEqual(parametros[-3:], ['PE0105', 'GD', 60257])
        self.assertEqual(self.opdn.call_args.kwargs['empresa_id'], 2)

    def test_ingreso_existente_o_busqueda_incompleta_bloquea(self):
        for filas in ([{'draftKey': 3646}], [{'FolioNumber': 60257}], [{'Ref2': 'TV40397'}], None):
            self.opdn.return_value = filas
            with self.subTest(resultado=filas), self.assertRaisesRegex(ValueError, 'DocEntry'):
                self.leer()

    def test_solo_lectura_previa_con_ausencia_verificada(self):
        with self.assertRaisesRegex(ValueError, 'Referencia'):
            recuperacion.validar_draft(self.registro, self.draft)
        with self.assertRaisesRegex(ValueError, 'Referencia'):
            recuperacion.validar_draft(self.registro, self.draft, posterior=True)
        self.draft['Reference2'] = 'TV40395'
        with self.assertRaisesRegex(ValueError, 'Referencia'):
            self.leer()

    def test_comentario_comercial_no_sustituye_la_identidad(self):
        for campo, valor in (
            ('DocEntry', 3642), ('DocumentStatus', 'bost_Close'), ('Cancelled', 'tYES'),
            ('CardCode', 'OTRO'), ('FolioPrefixString', 'OTRA'), ('FolioNumber', 60259),
            ('DocumentLines', [self.linea, self.linea]),
        ):
            with self.subTest(cabecera=campo), patch.dict(self.draft, {campo: valor}), self.assertRaises(ValueError):
                self.leer()
        for campo, valor in (
            ('LineNum', 0), ('BaseLine', 1), ('BaseEntry', 7658), ('ItemCode', 'OTRO'),
            ('U_CONTAINER', 'OTRO'), ('WarehouseCode', 'Z_DESCAR'), ('Quantity', 21.49),
            ('U_NXTicket', '356290'), ('BatchNumbers', [{'BatchNumber': 'EXISTENTE'}]),
        ):
            with self.subTest(linea=campo), patch.dict(self.linea, {campo: valor}), self.assertRaises(ValueError):
                self.leer()

    def test_excepcion_limitada_al_intento_y_empresa(self):
        self.registro.id = 107
        with self.assertRaises(ValueError):
            self.leer()
        self.registro.id = 108
        self.registro.CI_NID.EP_NID_id = 1
        with self.assertRaises(ValueError):
            self.leer()


    def test_comentario_verificado_permanece_entre_lecturas(self):
        self.leer()
        self.registro.preparacion[recuperacion.MARCA] = {
            'sap': {'comentario': recuperacion.servicio.huella(self.draft['Comments'])},
        }
        self.draft['Reference2'] = 'TV40397'
        self.draft['Comments'] = 'Otro texto comercial'
        with self.assertRaisesRegex(ValueError, 'comentario comercial'):
            recuperacion.validar_draft(self.registro, self.draft, posterior=True)

    def test_sin_ticket_ni_lotes_y_sin_ocultar_otra_referencia(self):
        for campo, valor in [('Reference2', 'AJENA'), ('Comments', '   ')]:
            with self.subTest(campo=campo), patch.dict(self.draft, {campo: valor}), self.assertRaises(ValueError):
                self.leer()
        self.draft['Comments'] = self.registro.preparacion['borrador_payload']['Comments']
        self.draft['Reference2'] = 'AJENA'
        with self.assertRaisesRegex(ValueError, 'Referencia'):
            self.leer()

    def test_otro_caso_no_admite_el_comentario_comercial_sin_referencia(self):
        intento, borrador, _, base, codigo, guia, *_ = recuperacion.CASOS[40395]
        self.registro.CI_NID_id = 40395
        self.registro.id = intento
        self.registro.preparacion['borrador_docentry'] = borrador
        self.draft.update(DocEntry=borrador, FolioNumber=guia)
        self.linea.update(BaseLine=base, U_CONTAINER=codigo)
        with self.assertRaisesRegex(ValueError, 'Referencia'):
            recuperacion.validar_draft(self.registro, self.draft, cliente=self.cliente)
