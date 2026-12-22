"""Regresiones de BL separado del contenedor y MT en revisión SBH."""
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from apps.home import views
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture
from apps.home.tests.test_revision_estanque_sbh_peso_mt import modal_en_chrome


class RevisionSbhAperturaTests(TestCase):
    setUpTestData = classmethod(fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__)
    def request(self, usuario, method='post', data=None):
        if method == 'post':
            data = {'numero_contenedor': 'TLLU3391353', **(data or {})}
        return fixture.TransferenciaSbhPesoRevisionTests.request(self, usuario, method, data)

    aprobar = fixture.TransferenciaSbhPesoRevisionTests.aprobar
    peso = fixture.TransferenciaSbhPesoRevisionTests.peso

    def setUp(self):
        consulta = patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6618, 'ItemCode': '800099', 'LineNum': 0, 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': '100', 'unitMsr': 'MT',
        })
        consulta.start()
        self.addCleanup(consulta.stop)
        self.secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_1'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.detalle.CDO_CBL = 'BL-REAL'
        self.detalle.CDO_CBL_CONTENEDOR = 'contenedor2'
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save()
        patcher = patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def revision(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(
                self.request(self.ar, 'get'), self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_bl_real_y_contenedor_separados(self):
        data = self.revision()
        self.assertEqual(data['planificacion']['BL'], 'BL-REAL')
        self.assertEqual(data['campos_validacion']['bl'], '')
        self.assertEqual(data['campos_validacion']['lote_contenedor'], '')
        self.detalle.CDO_CBL = ''
        self.detalle.save()
        self.assertEqual(views.obtener_bl_inicial_citacion(self.citacion), '')

    def test_revision_inicia_vacia_aunque_exista_bl_operativo(self):
        views.guardar_dato_operacion_codigo(self.citacion, 'ING_BL', 'BL-OPERATIVO', self.ar)
        self.assertEqual(self.revision()['campos_validacion']['bl'], '')

    def test_prosesa_y_otra_variante_con_apertura_presentan_mt(self):
        for codigo in ('RECEPCION_PROSESA_PISO_1', 'RECEPCION_BODEGA_EXTERNA'):
            self.secuencia.SE_CCODIGO = codigo
            self.secuencia.save()
            data = self.revision()
            self.assertTrue(data['peso_informado_guia_en_mt'])
            captura = modal_en_chrome([{'data': data, 'entrada': '27,5', 'numeroContenedor': 'TLLU3391353'}])[0]
            self.assertIn('(MT)', captura['etiqueta'])
            self.assertEqual(Decimal(captura['enviado']['peso_informado_guia']), Decimal('27500'))

    def test_historico_en_kg_se_presenta_en_mt_sin_reescribir(self):
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '27500', self.ar)
        data = self.revision()
        self.assertEqual(data['validacion_asistente']['Peso informado en guia'], '27,5 MT')
        captura = modal_en_chrome([{'data': data}])[0]
        self.assertEqual(captura['visible'], '27,5')
        self.assertEqual(self.peso().DO_CVALOR, '27500')

    def test_recepciones_sin_apertura_presentan_mt_y_guardan_kg(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.save()
        for codigo in ('RECEPCION_PROSESA_PISO_1', 'RECEPCION_BODEGA_EXTERNA', 'RECEPCION_TRASVASIJE'):
            with self.subTest(codigo=codigo):
                self.secuencia.SE_CCODIGO = codigo
                self.secuencia.save()
                data = self.revision()
                self.assertTrue(data['peso_informado_guia_en_mt'])
                captura = modal_en_chrome([{'data': data, 'entrada': '25,5', 'numeroContenedor': 'TLLU3391353'}])[0]
                self.assertIn('(MT)', captura['etiqueta'])
                self.assertEqual(captura['enviado']['peso_informado_guia'], '25500')
        self.secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_1'
        self.secuencia.save()
        self.assertEqual(self.aprobar('25500').status_code, 200)
        self.assertEqual(Decimal(self.peso().DO_CVALOR), Decimal('25500'))
        reabierto = self.revision()
        self.assertEqual(reabierto['validacion_asistente']['Peso informado en guia'], '25,5 MT')
        self.assertEqual(modal_en_chrome([{'data': reabierto}])[0]['visible'], '25,5')

    def test_historico_sin_apertura_en_kg_se_presenta_sin_reescribir(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.save()
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '25500', self.ar)
        dato = self.peso()
        data = self.revision()
        self.assertEqual(modal_en_chrome([{'data': data}])[0]['visible'], '25,5')
        self.assertEqual(data['validacion_asistente']['Peso informado en guia'], '25,5 MT')
        self.assertEqual((self.peso().pk, self.peso().DO_CVALOR), (dato.pk, '25500'))

    def test_empresa_uno_conserva_bl_legacy(self):
        self.citacion.EP_NID_id = 1
        self.assertEqual(views.obtener_bl_inicial_citacion(self.citacion), 'contenedor2')
        self.assertEqual(views.unidad_peso_guia_revision_recepcion(self.citacion), '')


    def test_guardado_bl_explicito_incluye_vacio_y_conserva_origenes(self):
        from django.db import transaction
        from apps.home.services import apertura_lote
        from apps.home.models import DATO_OPERACION
        for bl in ('', 'BL-REVISION', '   '):
            with self.subTest(bl=bl), transaction.atomic():
                views.guardar_dato_operacion_codigo(self.citacion, 'ING_BL', 'BL-INGRESO', self.ar)
                with patch.object(views, 'Verificar_empresa', return_value=2):
                    response = views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                        'bl': bl, 'lote_contenedor': 'CONT-REVISION',
                        'peso_informado_guia': '27500', 'datos_validados': 'true',
                    }), self.citacion.pk)
                self.assertEqual(response.status_code, 200, response.content)
                dato = DATO_OPERACION.objects.get(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=apertura_lote.CAMPO_BL_REVISION)
                self.assertEqual(json.loads(dato.DO_CVALOR), {'bl': bl.strip()})
                self.detalle.refresh_from_db()
                self.assertEqual(self.detalle.CDO_CBL, 'BL-REAL')
                self.assertEqual(self.detalle.CDO_CBL_CONTENEDOR, 'contenedor2')
                self.assertEqual(DATO_OPERACION.objects.get(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO='ING_BL').DO_CVALOR, 'BL-INGRESO')
                transaction.set_rollback(True)


    def test_contenedor_explicito_vacio_y_escrito_conserva_fuentes(self):
        from django.db import transaction
        from apps.home.services import apertura_lote
        from apps.home.models import DATO_OPERACION
        for contenedor in ('', 'CONT-REVISION', '   '):
            with self.subTest(contenedor=contenedor), transaction.atomic():
                views.guardar_dato_operacion_codigo(self.citacion, 'ING_LOTE_CONTENEDOR', 'CONT-INGRESO', self.ar)
                with patch.object(views, 'Verificar_empresa', return_value=2):
                    response = views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                        'bl': '', 'lote_contenedor': contenedor,
                        'peso_informado_guia': '27500', 'datos_validados': 'true',
                    }), self.citacion.pk)
                self.assertEqual(response.status_code, 200, response.content)
                dato = DATO_OPERACION.objects.get(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=apertura_lote.CAMPO_CONTENEDOR_REVISION)
                self.assertEqual(json.loads(dato.DO_CVALOR), {'lote_contenedor': contenedor.strip()})
                self.assertEqual(apertura_lote.lote_contenedor_explicito_revision(self.citacion), contenedor.strip())
                self.assertEqual(views.resolver_contenedor_prosesa_piso_1(self.citacion)[0], 'TLLU3391353')
                self.detalle.refresh_from_db()
                self.assertEqual(self.detalle.CDO_CBL_CONTENEDOR, 'contenedor2')
                self.assertEqual(DATO_OPERACION.objects.get(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO='ING_LOTE_CONTENEDOR').DO_CVALOR, 'CONT-INGRESO')
                transaction.set_rollback(True)

    def test_new_jersey_con_calidad_vacio_no_recupera_contenedor_y_bloquea(self):
        self.secuencia.SE_CCODIGO = views.SECUENCIA_RECEPCION_NEW_JERSEY_P1_CON_CALIDAD
        self.secuencia.save()
        self.assertEqual(self.revision()['campos_validacion']['lote_contenedor'], '')
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                'bl': '', 'lote_contenedor': '', 'peso_informado_guia': '27,5',
                'datos_validados': 'true',
            }), self.citacion.pk)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(json.loads(response.content).get('field'), 'lote_contenedor')


    def test_consulta_historica_sin_marca_conserva_contenedor_original(self):
        from apps.home.services import apertura_lote
        self.assertIsNone(apertura_lote.lote_contenedor_explicito_revision(self.citacion))
        self.assertEqual(views.resolver_contenedor_prosesa_piso_1(self.citacion)[0], 'contenedor2')


    def test_total_transferencia_muestra_mt_y_envia_kg_por_movimiento(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_TRANSFERENCIA_SBH'
        self.secuencia.save()
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.save()
        data = self.revision()
        data['transferencia_movimientos_revision'] = [
            {'id': 1, 'item_code': 'A', 'insumo': 'QA', 'origen': 'TK1', 'peso_kg': ''},
            {'id': 2, 'item_code': 'B', 'insumo': 'QA', 'origen': 'TK2', 'peso_kg': ''},
        ]
        captura = modal_en_chrome([{'data': data, 'pesosMovimientos': ['10000', '15500']}])[0]
        self.assertEqual(Decimal(captura['total']), Decimal('25.5'))
        self.assertEqual(captura['enviado']['peso_informado_guia'], '25500')
        self.assertEqual([v['peso_kg'] for v in json.loads(captura['enviado']['pesos_movimientos'])], ['10000', '15500'])
