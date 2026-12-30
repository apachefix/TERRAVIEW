import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.models import CITACION, CITACION_DETALLE_OPERACIONAL, DATO_OPERACION, DETALLE_SECUENCIA, EMPRESA, ETAPA, ITEM, OPERACION_NEW_JERSEY_PROCESO, PLANIFICACION, SECUENCIA, SOCIONEGOCIO, SYSLOGGER


class RecepcionSbhEtapa0AjustesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sbh = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-9',
            EP_CBASEDATOS='test_sbh', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )
        cls.terramar = EMPRESA.objects.create(
            id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='1-9',
            EP_CBASEDATOS='test_terramar', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )
        for empresa in (cls.sbh, cls.terramar):
            for codigo in (
                'RECEPCION_PATIO_LF_CON_CALIDAD',
                'RECEPCION_PATIO_LF_SIN_CALIDAD',
                'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
                'RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD',
                'RECEPCION_ESTANQUE_SBH',
                'RECEPCION_BODEGA_EXTERNA',
                'RECEPCION_TRASVASIJE',
                'RECEPCION_SERVICIO',
            ):
                SECUENCIA.objects.create(
                    EP_NID=empresa, SE_CTIPO='RECEPCION',
                    SE_CCODIGO=codigo, SE_CNOMBRE=codigo, SE_BHABILITADO=True,
                )
        SECUENCIA.objects.create(
            EP_NID=cls.sbh, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_PROSESA_PISO_1',
            SE_CNOMBRE='RECEPCION_PROSESA_PISO_1', SE_BHABILITADO=True,
        )
        SECUENCIA.objects.create(
            EP_NID=cls.sbh, SE_CTIPO='DESPACHO', SE_CCODIGO='EST_SBH_CLIENTE',
            SE_CNOMBRE='Despacho Estanque', SE_BHABILITADO=True,
        )
        cls.proveedor = SOCIONEGOCIO.objects.create(
            EP_NID=cls.sbh, SN_CTIPO='S', SN_CCODIGO_SAP='P002',
            SN_CRAZONSOCIAL='Proveedor B', SN_CRUT='22222222-2',
            SN_BHABILITADO=True,
        )
        cls.usuario = get_user_model().objects.create_user('planificador_sbh_test', password='test-pass')
        ITEM.objects.create(id=26, EP_NID=cls.sbh, IT_CCODIGO='ITEM-26', IT_CNOMBRE='Producto prueba')
        etapa = ETAPA.objects.create(
            EP_NID=cls.sbh, ET_CTIPO='OPERACION', ET_CCODIGO='PROGRAMADO_TEST',
            ET_CNOMBRE='Programado', ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.usuario, EP_NID=cls.sbh,
            SC_NID=SECUENCIA.objects.get(EP_NID=cls.sbh, SE_CCODIGO='RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'),
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.usuario, EP_NID=cls.sbh,
            SC_NID=SECUENCIA.objects.get(EP_NID=cls.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.usuario, EP_NID=cls.sbh,
            SC_NID=SECUENCIA.objects.get(EP_NID=cls.sbh, SE_CCODIGO='RECEPCION_PROSESA_PISO_1'),
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )

    def setUp(self):
        catalogo = patch('apps.home.sap_di_api.consultar_destinos_activos_sbh', return_value=[
            {'WhsCode': 'TK18', 'WhsName': 'Estanque 18', 'Inactive': 'N'},
        ])
        self.catalogo = catalogo.start()
        self.addCleanup(catalogo.stop)

    def test_sbh_oculta_patio_lf_y_conserva_flujos_vigentes(self):
        codigos = set(views.queryset_secuencias_recepcion_sbh_por_flujo(
            2, 'INGRESO_MERCADERIA'
        ).values_list('SE_CCODIGO', flat=True))
        self.assertFalse(codigos & views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH)
        self.assertNotIn('RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD', codigos)
        self.assertTrue({
            'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
            'RECEPCION_ESTANQUE_SBH',
            'RECEPCION_BODEGA_EXTERNA',
            'RECEPCION_TRASVASIJE',
        } <= codigos)
        self.assertNotIn('RECEPCION_SERVICIO', codigos)
        self.assertEqual(SECUENCIA.objects.filter(
            EP_NID=self.sbh,
            SE_CCODIGO__in=views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH,
        ).count(), 2)

    def test_tk18_planificado_sigue_si_valido_en_catalogo_operacional_sbh(self):
        self.assertIn('TK18', views.ESTANQUES_POR_ALMACEN['SBH'])
        self.assertEqual(len(views.ESTANQUES_POR_ALMACEN['SBH']), len(set(views.ESTANQUES_POR_ALMACEN['SBH'])))

    def test_bootstrap_no_rehabilita_patio_lf_sbh(self):
        SECUENCIA.objects.filter(
            EP_NID=self.sbh,
            SE_CCODIGO__in=views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH,
        ).update(SE_BHABILITADO=False)
        flujos = tuple(
            flujo for flujo in views.FLUJOS_RECEPCION_ETAPA_0
            if flujo[0] in views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH
        )
        with patch.object(views, 'FLUJOS_RECEPCION_ETAPA_0', flujos):
            self.assertEqual(views.asegurar_flujos_recepcion_etapa_0(2, None), [])
        self.assertFalse(SECUENCIA.objects.filter(
            EP_NID=self.sbh,
            SE_CCODIGO__in=views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH,
            SE_BHABILITADO=True,
        ).exists())

    def test_empresa_1_y_despacho_no_heredan_exclusion(self):
        codigos_e1 = set(SECUENCIA.objects.filter(
            EP_NID=self.terramar, SE_CTIPO='RECEPCION', SE_BHABILITADO=True,
        ).values_list('SE_CCODIGO', flat=True))
        self.assertTrue(views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH <= codigos_e1)
        self.assertTrue(SECUENCIA.objects.filter(
            EP_NID=self.sbh, SE_CTIPO='DESPACHO', SE_CCODIGO='EST_SBH_CLIENTE',
            SE_BHABILITADO=True,
        ).exists())

    def test_backend_rechaza_ambos_patio_lf_para_nuevas_citaciones(self):
        for codigo in views.SECUENCIAS_PATIO_LF_HISTORICAS_SBH:
            with self.subTest(codigo=codigo):
                secuencia = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO=codigo)
                request = RequestFactory().post('/crear-planificacion-citacion/', {
                    'flujo': 'INGRESO_MERCADERIA',
                    'citaciones_json': json.dumps([{
                        'fecha_llegada': '2026-10-04', 'tipo_operacion': 'RECEPCION',
                        'flujo': 'INGRESO_MERCADERIA', 'secuencia_id': secuencia.id,
                    }]),
                })
                request.user = SimpleNamespace()
                with patch.object(views, 'Verificar_empresa', return_value=2):
                    response = views.CREAR_PLANIFICACION_CITACION(request)
                self.assertEqual(response.status_code, 400)
                self.assertIn('secuencia', json.loads(response.content)['message'].lower())

    def test_creacion_multiple_persiste_proveedor_elegido_pedido_y_tk18(self):
        secuencia = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        )
        base = {
            'fecha_llegada': '2026-10-04', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'secuencia_id': secuencia.id, 'almacen_destino': 'SBH',
            'estanque_destino': 'TK18', 'codigo': 'ITEM-26', 'insumo': 'Producto prueba',
            'pedido': '12345', 'sap_opor_id': '777', 'docentry': '777', 'line_num': '0',
        }
        citaciones = [
            {**base, 'proveedor': f'maestro:{self.proveedor.id}',
             'proveedor_nombre': 'Proveedor anterior', 'codigo_proveedor_sap': 'P001'},
            {**base, 'proveedor': 'manual:Proveedor ingresado',
             'proveedor_nombre': 'Proveedor anterior', 'codigo_proveedor_sap': 'P001'},
        ]
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps(citaciones),
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_proveedores_sap') as consultar_proveedores, \
             patch.object(views, 'consultar_pedido_sap') as consultar_pedido, \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value={
                 'DocStatus': 'O', 'DocEntry': 777, 'DocNum': 12345,
                 'LineNum': 0, 'ItemCode': 'ITEM-26', 'OpenQty': '12.5',
             }):
            response = views.CREAR_PLANIFICACION_CITACION(request)
        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertTrue(payload['success'], payload)
        self.assertEqual(len(payload['citaciones']), 2)
        primera, segunda = [CITACION.objects.get(pk=pk) for pk in payload['citaciones']]
        self.assertEqual(primera.PL_NID_id, segunda.PL_NID_id)
        self.assertEqual(primera.PRO_NID_id, self.proveedor.id)
        self.assertIsNone(segunda.PRO_NID_id)
        for citacion, nombre, codigo in (
            (primera, 'Proveedor B', 'P002'),
            (segunda, 'Proveedor ingresado', ''),
        ):
            detalle = CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=citacion)
            self.assertEqual(detalle.CDO_CPRODUCTOR, nombre)
            self.assertEqual(detalle.CDO_CPROVEEDOR_CODIGO, codigo)
            self.assertEqual(detalle.CDO_CPEDIDO_SAP, '12345')
            self.assertEqual(detalle.CDO_CESTANQUE_DESTINO, 'TK18')
            datos = dict(DATO_OPERACION.objects.filter(CI_NID=citacion).values_list(
                'CAMP_NID__CA_CCODIGO', 'DO_CVALOR'
            ))
            self.assertEqual(datos['PLAN_PROVEEDOR_SAP'], nombre)
            self.assertEqual(datos.get('PLAN_CODIGO_PROVEEDOR_SAP', ''), codigo)
        consultar_proveedores.assert_not_called()
        consultar_pedido.assert_not_called()

    @patch('apps.home.services.contenedor_estanque.lineas_articulo', return_value=[{
        'line_num': 0, 'contenedor': 'CONT-CORREGIDO', 'contenedor_alternativo': '',
        'conflicto_contenedor': False, 'disponible': True,
    }])
    def test_subflujos_persisten_documentos_editados_y_descartan_guia(self, detalle_sap):
        secuencia_estanque = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        )
        secuencia_new_jersey = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        )
        secuencia_prosesa = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_PROSESA_PISO_1'
        )
        base = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'IMPORTACION', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
            'codigo': 'ITEM-26', 'insumo': 'Producto prueba', 'pedido': '12345',
            'sap_opor_id': '777', 'docentry': '777', 'line_num': '0',
            'proveedor': f'maestro:{self.proveedor.id}',
            'proveedor_nombre': self.proveedor.SN_CRAZONSOCIAL,
            'codigo_proveedor_sap': self.proveedor.SN_CCODIGO_SAP,
            'bl': 'BL-CORREGIDO', 'nave_naviera': 'NAVIERA CORREGIDA',
            'booking': 'BOOKING-CORREGIDO', 'contenedor': 'CONT-CORREGIDO',
            'guia': 'GUIA-SAP-NO-DEBE-PERSISTIR',
        }
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA',
            'citaciones_json': json.dumps([
                {**base, 'secuencia_id': secuencia_estanque.id},
                {**base, 'secuencia_id': secuencia_new_jersey.id,
                 'guia': 'GUIA-NEW-JERSEY'},
                {**base, 'secuencia_id': secuencia_prosesa.id,
                 'almacen_destino': 'PROSESA', 'estanque_destino': 'PROSESA_PISO',
                 'guia': 'GUIA-PROSESA'},
            ]),
        })
        request.user = self.usuario

        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_proveedores_sap') as consultar_proveedores, \
             patch.object(views, 'consultar_pedido_sap') as consultar_pedido, \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value={
                 'DocStatus': 'O', 'DocEntry': 777, 'DocNum': 12345,
                 'LineNum': 0, 'ItemCode': 'ITEM-26', 'OpenQty': '12.5',
             }) as consultar_saldo:
            response = views.CREAR_PLANIFICACION_CITACION(request)

        self.assertEqual(response.status_code, 200, response.content)
        ids = json.loads(response.content)['citaciones']
        estanque, new_jersey, prosesa = [CITACION.objects.get(pk=pk) for pk in ids]
        detalle_estanque = CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=estanque)
        detalle_new_jersey = CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=new_jersey)
        detalle_prosesa = CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=prosesa)
        for citacion, detalle in (
            (estanque, detalle_estanque),
            (new_jersey, detalle_new_jersey),
            (prosesa, detalle_prosesa),
        ):
            self.assertIsNone(citacion.CI_CNUMERODOCUMENTO)
            self.assertEqual(detalle.CDO_CGUIA, '')
            self.assertEqual(detalle.CDO_CBL, 'BL-CORREGIDO')
            self.assertEqual(detalle.CDO_CNAVE_NAVIERA, 'NAVIERA CORREGIDA')
            self.assertEqual(detalle.CDO_CBOOKING, 'BOOKING-CORREGIDO')
            self.assertEqual(detalle.CDO_CBL_CONTENEDOR, 'CONT-CORREGIDO')
        consultar_proveedores.assert_not_called()
        consultar_pedido.assert_not_called()
        self.assertEqual(consultar_saldo.call_count, 3)

    @patch('apps.home.services.contenedor_estanque.lineas_articulo', return_value=[{
        'line_num': 0, 'contenedor': 'CONT-1', 'contenedor_alternativo': '',
        'conflicto_contenedor': False, 'disponible': True,
    }])
    def test_lote_heterogeneo_resuelve_y_persiste_cada_linea_independiente(self, detalle_sap):
        proveedor_2 = SOCIONEGOCIO.objects.create(
            EP_NID=self.sbh, SN_CTIPO='S', SN_CCODIGO_SAP='P003',
            SN_CRAZONSOCIAL='Proveedor C', SN_CRUT='33333333-3',
            SN_BHABILITADO=True,
        )
        ITEM.objects.create(
            EP_NID=self.sbh, IT_CCODIGO='ITEM-27', IT_CNOMBRE='Producto distinto',
        )
        secuencias = {
            codigo: SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO=codigo)
            for codigo in (
                'RECEPCION_ESTANQUE_SBH',
                'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
                'RECEPCION_PROSESA_PISO_1',
            )
        }
        base = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'IMPORTACION', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
        }
        citaciones = [
            {**base, 'secuencia_id': secuencias['RECEPCION_ESTANQUE_SBH'].id,
             'codigo': 'ITEM-26', 'insumo': 'Producto prueba', 'pedido': '45001',
             'sap_opor_id': '701', 'docentry': '701', 'line_num': 0,
             'proveedor': f'maestro:{self.proveedor.id}',
             'bl': 'BL-1', 'nave_naviera': 'NAVE-1', 'booking': 'BOOK-1',
             'contenedor': 'CONT-1'},
            {**base, 'secuencia_id': secuencias['RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'].id,
             'codigo': 'ITEM-26', 'insumo': 'Producto prueba', 'pedido': '45002',
             'sap_opor_id': '702', 'docentry': '702', 'line_num': 3,
             'proveedor': f'maestro:{proveedor_2.id}',
             'bl': 'BL-2', 'nave_naviera': 'NAVE-2', 'booking': 'BOOK-2',
             'contenedor': 'CONT-2'},
            {**base, 'secuencia_id': secuencias['RECEPCION_PROSESA_PISO_1'].id,
             'almacen_destino': 'PROSESA', 'estanque_destino': 'PROSESA_PISO',
             'codigo': 'ITEM-27', 'insumo': 'Producto distinto', 'pedido': '45002',
             'sap_opor_id': '702', 'docentry': '702', 'line_num': 4,
             'proveedor': f'maestro:{proveedor_2.id}',
             'bl': 'BL-3', 'nave_naviera': 'NAVE-3', 'booking': 'BOOK-3',
             'contenedor': 'CONT-3'},
        ]
        lineas_sap = [
            {'DocStatus': 'O', 'DocEntry': 701, 'DocNum': 45001, 'LineNum': 0,
             'ItemCode': 'ITEM-26', 'OpenQty': '10', 'QryGroup10': 'Y'},
            {'DocStatus': 'O', 'DocEntry': 702, 'DocNum': 45002, 'LineNum': 3,
             'ItemCode': 'ITEM-26', 'OpenQty': '20'},
            {'DocStatus': 'O', 'DocEntry': 702, 'DocNum': 45002, 'LineNum': 4,
             'ItemCode': 'ITEM-27', 'OpenQty': '30', 'QryGroup10': 'N'},
        ]
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA',
            'citaciones_json': json.dumps(citaciones),
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', side_effect=lineas_sap) as consultar:
            response = views.CREAR_PLANIFICACION_CITACION(request)

        self.assertEqual(response.status_code, 200, response.content)
        ids = json.loads(response.content)['citaciones']
        self.assertEqual(consultar.call_args_list[0].args, ('701', 'ITEM-26', 0))
        self.assertEqual(consultar.call_args_list[1].args, ('702', 'ITEM-26', 3))
        self.assertEqual(consultar.call_args_list[2].args, ('702', 'ITEM-27', 4))
        creadas = list(CITACION.objects.filter(pk__in=ids).order_by('CI_NCUPO'))
        self.assertEqual(len({citacion.PL_NID_id for citacion in creadas}), 1)
        self.assertEqual(
            [citacion.SC_NID.SE_CCODIGO for citacion in creadas],
            [
                'RECEPCION_ESTANQUE_SBH',
                'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
                'RECEPCION_PROSESA_PISO_1',
            ],
        )
        self.assertEqual([citacion.PRO_NID_id for citacion in creadas], [self.proveedor.id, proveedor_2.id, proveedor_2.id])
        self.assertEqual([citacion.detalle_operacional.CDO_BREQUIERE_APERTURA_LOTE for citacion in creadas],
                         [True, None, False])
        for indice, citacion in enumerate(creadas, start=1):
            detalle = CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=citacion)
            self.assertEqual(detalle.CDO_CBL, f'BL-{indice}')
            self.assertEqual(detalle.CDO_CNAVE_NAVIERA, f'NAVE-{indice}')
            self.assertEqual(detalle.CDO_CBOOKING, f'BOOK-{indice}')
            self.assertEqual(detalle.CDO_CBL_CONTENEDOR, f'CONT-{indice}')

    @patch('apps.home.sap_di_api._rows')
    def test_articulo_sin_linea_indica_citacion_y_aborta_lote_completo(self, filas_sap):
        filas_sap.side_effect = [[dict(
            self._filas_estanque()[0], DocNum=45001, DocEntry=701, ItemCode='ITEM-26',
        )], []]
        secuencia = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        )
        base = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'secuencia_id': secuencia.id, 'codigo': 'ITEM-26',
            'insumo': 'Producto prueba', 'proveedor': f'maestro:{self.proveedor.id}',
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
        }
        citaciones = [
            {**base, 'pedido': '45001', 'sap_opor_id': '701', 'line_num': 0},
            {**base, 'pedido': '45002', 'sap_opor_id': '702', 'line_num': '',
             'codigo': 'ITEM-AMBIGUO'},
        ]
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps(citaciones),
        })
        request.user = self.usuario
        antes = (PLANIFICACION.objects.count(), CITACION.objects.count())
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'consultar_saldo_linea_pedido_sap', return_value={
                'DocStatus': 'O', 'DocEntry': 701, 'DocNum': 45001, 'LineNum': 0,
                'ItemCode': 'ITEM-26', 'OpenQty': '10',
            },
        ):
            response = views.CREAR_PLANIFICACION_CITACION(request)

        self.assertEqual(response.status_code, 400)
        mensaje = json.loads(response.content)['message']
        self.assertIn('Citación 2', mensaje)
        self.assertIn('ITEM-AMBIGUO', mensaje)
        self.assertIn('45002', mensaje)
        self.assertIn('sin identificar', mensaje)
        self.assertEqual((PLANIFICACION.objects.count(), CITACION.objects.count()), antes)

    @patch('apps.home.services.contenedor_estanque.lineas_articulo', return_value=[
        {'line_num': 0, 'disponible': True, 'conflicto_contenedor': False},
    ])
    def test_doble_post_con_misma_clave_no_multiplica_registros(self, lineas_articulo):
        secuencia = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        )
        item = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'secuencia_id': secuencia.id, 'codigo': 'ITEM-26',
            'insumo': 'Producto prueba', 'pedido': '45001',
            'sap_opor_id': '701', 'line_num': 0,
            'proveedor': f'maestro:{self.proveedor.id}',
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
        }
        clave = str(uuid.uuid4())
        datos = {
            'flujo': 'INGRESO_MERCADERIA', 'idempotency_key': clave,
            'citaciones_json': json.dumps([item]),
        }
        linea = {'DocStatus': 'O', 'DocEntry': 701, 'DocNum': 45001, 'LineNum': 0,
                 'ItemCode': 'ITEM-26', 'OpenQty': '10'}
        respuestas = []
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value=linea) as consultar:
            for _ in range(2):
                request = RequestFactory().post('/crear-planificacion-citacion/', datos)
                request.user = self.usuario
                respuestas.append(views.CREAR_PLANIFICACION_CITACION(request))

        self.assertTrue(json.loads(respuestas[0].content)['success'])
        replay = json.loads(respuestas[1].content)
        self.assertTrue(replay['success'])
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(PLANIFICACION.objects.filter(EP_NID=self.sbh).count(), 1)
        self.assertEqual(CITACION.objects.filter(EP_NID=self.sbh).count(), 1)
        self.assertEqual(consultar.call_count, 1)
        self.assertEqual(SYSLOGGER.objects.filter(
            LOG_COPERACION=views.SYSLOGGER_OP_IDEMP_ETAPA0, LOG_CADD1=clave,
        ).count(), 1)

    @patch('apps.home.services.contenedor_estanque.lineas_articulo', return_value=[
        {'line_num': 0, 'disponible': True, 'conflicto_contenedor': False},
    ])
    def test_planificacion_existente_admite_otra_secuencia_del_mismo_partial(self, lineas_articulo):
        secuencia_1 = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        )
        secuencia_2 = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        )
        base = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'codigo': 'ITEM-26', 'insumo': 'Producto prueba',
            'proveedor': f'maestro:{self.proveedor.id}',
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
        }
        linea = {'DocStatus': 'O', 'DocEntry': 701, 'DocNum': 45001, 'LineNum': 0,
                 'ItemCode': 'ITEM-26', 'OpenQty': '10'}

        def ejecutar(item, planificacion_id=''):
            datos = {'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps([item])}
            if planificacion_id:
                datos['planificacion_existente_id'] = str(planificacion_id)
            request = RequestFactory().post('/crear-planificacion-citacion/', datos)
            request.user = self.usuario
            with patch.object(views, 'Verificar_empresa', return_value=2), \
                 patch.object(views, 'usuario_es_planificador', return_value=True), \
                 patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value=linea):
                return views.CREAR_PLANIFICACION_CITACION(request)

        primera = ejecutar({**base, 'secuencia_id': secuencia_1.id, 'pedido': '45001',
                            'sap_opor_id': '701', 'line_num': 0})
        self.assertEqual(primera.status_code, 200, primera.content)
        planificacion_id = json.loads(primera.content)['planificacion_id']

        request_addone = RequestFactory().get('/pla_addone/', {
            '_empresa_id': '2', 'tipo': 'RECEPCION', 'flujo': 'INGRESO_MERCADERIA',
            'planificacion_existente_id': str(planificacion_id),
        })
        request_addone.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'usuario_es_planificador', return_value=True), \
             patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            pagina_addone = views.PLANIFICACION_ADDONE(request_addone)
        self.assertEqual(pagina_addone.status_code, 200)
        html_addone = pagina_addone.content.decode()
        self.assertIn(f'<option value="{secuencia_1.id}"', html_addone)
        self.assertIn(f'<option value="{secuencia_2.id}"', html_addone)

        segunda = ejecutar({**base, 'secuencia_id': secuencia_2.id, 'pedido': '45002',
                            'sap_opor_id': '702', 'line_num': 3}, planificacion_id)
        self.assertEqual(segunda.status_code, 200, segunda.content)
        self.assertEqual(PLANIFICACION.objects.filter(pk=planificacion_id).count(), 1)
        self.assertEqual(set(CITACION.objects.filter(
            PL_NID_id=planificacion_id
        ).values_list('SC_NID__SE_CCODIGO', flat=True)), {
            'RECEPCION_ESTANQUE_SBH', 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
        })

    def test_script_conserva_line_num_cero_y_bloquea_doble_click(self):
        script = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        self.assertIn("value === undefined || value === null ? '' : value", script)
        self.assertIn("formData.append('idempotency_key', CLAVE_IDEMPOTENCIA_PLANIFICACION)", script)
        self.assertIn('if (guardandoPlanificacion) return;', script)

    def test_maestro_canoniza_codigo_y_nombre_ignorando_valores_sap_previos(self):
        item = {
            'proveedor': f'maestro:{self.proveedor.id}',
            'proveedor_nombre': 'Proveedor anterior',
            'proveedor_codigo': 'P001',
            'codigo_proveedor_sap': 'P001',
        }
        self.assertFalse(views.normalizar_proveedor_recepcion_sbh_etapa_0(item, 2))
        self.assertEqual(item['proveedor'], 'P002')
        self.assertEqual(item['proveedor_nombre'], 'Proveedor B')
        self.assertEqual(item['proveedor_sap'], 'Proveedor B')
        self.assertEqual(item['proveedor_codigo'], 'P002')
        self.assertEqual(item['codigo_proveedor_sap'], 'P002')
        socio = views.resolver_socio_negocio_planificacion(
            2, 'S', valor=item['proveedor'], codigo=item['codigo_proveedor_sap'],
            nombre=item['proveedor_nombre'],
        )
        self.assertEqual(socio, self.proveedor)

    def test_manual_guarda_nombre_sin_codigo_ni_socio(self):
        item = {
            'proveedor': 'manual:Proveedor ingresado',
            'proveedor_nombre': 'Proveedor anterior',
            'proveedor_codigo': 'P001',
            'codigo_proveedor_sap': 'P001',
        }
        self.assertTrue(views.normalizar_proveedor_recepcion_sbh_etapa_0(item, 2))
        self.assertEqual(item['proveedor'], '')
        self.assertEqual(item['proveedor_nombre'], 'Proveedor ingresado')
        self.assertEqual(item['codigo_proveedor_sap'], '')
        citacion = SimpleNamespace(EP_NID_id=2, EP_NID=self.sbh, CI_CTIPO='RECEPCION', US_NID=None)
        with patch.object(views.CITACION_DETALLE_OPERACIONAL.objects, 'update_or_create') as guardar_detalle, \
             patch.object(views, 'guardar_dato_operacion_codigo') as guardar_dato:
            guardar_detalle.return_value = (object(), True)
            views.guardar_detalle_operacional_citacion(citacion, item)
            views.guardar_datos_planificacion_operacional(citacion, item, None)
        defaults = guardar_detalle.call_args.kwargs['defaults']
        self.assertEqual(defaults['CDO_CPRODUCTOR'], 'Proveedor ingresado')
        self.assertEqual(defaults['CDO_CPROVEEDOR_CODIGO'], '')
        self.assertEqual([call.args[1] for call in guardar_dato.call_args_list], ['PLAN_PROVEEDOR_SAP'])

    def test_sugerencia_sap_precarga_codigo_y_nombre_coherentes(self):
        item = {'proveedor': 'sap:P999', 'proveedor_nombre': 'Proveedor SAP',
                'proveedor_codigo': 'P001', 'codigo_proveedor_sap': 'P001'}
        self.assertFalse(views.normalizar_proveedor_recepcion_sbh_etapa_0(item, 2))
        self.assertEqual((item['proveedor'], item['proveedor_nombre'], item['codigo_proveedor_sap']),
                         ('P999', 'Proveedor SAP', 'P999'))

    def test_cliente_legacy_no_conserva_codigo_oculto_de_otro_proveedor(self):
        item = {'proveedor': 'P999', 'proveedor_nombre': 'Proveedor SAP',
                'proveedor_codigo': 'P001', 'codigo_proveedor_sap': 'P001'}
        self.assertFalse(views.normalizar_proveedor_recepcion_sbh_etapa_0(item, 2))
        self.assertEqual(item['proveedor_codigo'], 'P999')
        self.assertEqual(item['codigo_proveedor_sap'], 'P999')

    def test_maestro_ajeno_no_se_puede_elegir(self):
        item = {'proveedor': f'maestro:{self.proveedor.id}'}
        with self.assertRaises(ValueError):
            views.normalizar_proveedor_recepcion_sbh_etapa_0(item, 1)

    def test_modal_sbh_habilita_proveedor_y_conserva_cantidad_a_crear(self):
        template = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_form.html').read_text(encoding='utf-8')
        script = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        self.assertIn('id="proveedor" name="proveedor" required{% if not es_ingreso_mercaderia_sbh %} disabled{% endif %}', template)
        self.assertIn("id: 'manual:' + term", script)
        self.assertIn('for (let i = 0; i < cantidad; i++)', script)

    def test_campos_operacionales_sap_editables_y_tecnicos_readonly(self):
        template = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_form.html').read_text(encoding='utf-8')
        script = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        for campo in ('cda', 'di', 'bl', 'nave_naviera', 'booking', 'contenedor',
                      'fecha_produccion', 'fecha_vencimiento', 'sui'):
            self.assertIn(f'id="{campo}" name="{campo}"', template)
            self.assertNotIn(f'id="{campo}" name="{campo}" readonly', template)
            self.assertIn(f"setValue('{campo}'", script) if campo != 'bl' else self.assertIn('actualizarBlRecepcionSbh(item.bl)', script)
        for campo in ('codigo', 'cantidad_disponible', 'docentry', 'contrato_sap',
                      'codigo_proveedor_sap'):
            self.assertRegex(template, rf'id="{campo}"[\s\S]*?name="{campo}"[\s\S]*?readonly')

    def test_new_jersey_default_no_impide_otro_destino_valido(self):
        script = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        self.assertIn(".val('PATIO SBH').trigger('change')", script)
        self.assertIn(".val('PATIO_LF')", script)
        self.assertEqual(views.normalizar_almacen_planificacion('PATIO SBH'), 'PATIO SBH')
        self.assertTrue(views.validar_destino_recepcion_sbh('PATIO SBH', 'PATIO_LF')[0])
        self.assertTrue(views.validar_destino_recepcion_sbh('SBH', 'TK03')[0])
        self.assertIn('PATIO_LF', views.obtener_estanques_por_almacen('PATIO SBH'))
        self.assertIn('TK10', views.obtener_estanques_por_almacen('SBH'))

    def test_creacion_y_reapertura_respetan_correcciones_operacionales(self):
        secuencia = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        )
        item = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'IMPORTACION', 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': 'No',
            'secuencia_id': secuencia.id, 'almacen_destino': 'PATIO SBH',
            'estanque_destino': 'PATIO_LF', 'codigo': 'ITEM-26',
            'insumo': 'Producto prueba', 'pedido': '12345',
            'sap_opor_id': '777', 'docentry': '777', 'line_num': '0',
            'proveedor': f'maestro:{self.proveedor.id}',
            'bl': 'BL-CORREGIDO', 'cda': 'CDA-CORREGIDO', 'di': 'DI-CORREGIDO',
            'nave_naviera': 'NAVE-CORREGIDA', 'booking': 'BOOK-CORREGIDO',
            'contenedor': 'CONT-CORREGIDO', 'fecha_produccion': '2026-01-01',
            'fecha_vencimiento': '2027-01-01', 'sui': 'SUI-CORREGIDO',
        }
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps([item]),
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value={
                 'DocStatus': 'O', 'DocEntry': 777, 'DocNum': 12345,
                 'LineNum': 0, 'ItemCode': 'ITEM-26', 'OpenQty': '12.5',
             }):
            response = views.CREAR_PLANIFICACION_CITACION(request)
        self.assertEqual(response.status_code, 200, response.content)
        citacion = CITACION.objects.get(pk=json.loads(response.content)['citaciones'][0])
        detalle = citacion.detalle_operacional
        self.assertEqual((detalle.CDO_CALMACEN_DESTINO, detalle.CDO_CESTANQUE_DESTINO),
                         ('PATIO SBH', 'PATIO_LF'))
        operacion = OPERACION_NEW_JERSEY_PROCESO.objects.get(CI_NID=citacion).ONJ_NID
        self.assertEqual(operacion.ONJ_CTK_DESTINO, 'PATIO_LF')
        self.assertEqual(detalle.CDO_CBL, 'BL-CORREGIDO')
        self.assertEqual(detalle.CDO_CSUI, 'SUI-CORREGIDO')
        plan = dict(DATO_OPERACION.objects.filter(CI_NID=citacion).values_list(
            'CAMP_NID__CA_CCODIGO', 'DO_CVALOR'
        ))
        self.assertEqual((plan['PLAN_ALMACEN_DESTINO'], plan['PLAN_ESTANQUE_DESTINO']),
                         ('PATIO SBH', 'PATIO_LF'))

        editar = RequestFactory().post(f'/update_citation/{citacion.id}/', {
            'tipo_operacion': 'RECEPCION', 'codigo': 'ITEM-26', 'insumo': 'Producto prueba',
            'pedido': '12345', 'sap_opor_id': '777', 'docentry': '777',
            'codigo_proveedor_sap': 'P002', 'proveedor_codigo': 'P002',
            'proveedor_sap': self.proveedor.SN_CRAZONSOCIAL,
            'almacen_destino': 'SBH', 'estanque_destino': 'TK03',
            'bl': 'BL-USUARIO', 'cda': 'CDA-USUARIO', 'sui': 'SUI-USUARIO',
            'observacion': 'Correccion operacional',
        })
        editar.user = self.usuario
        with patch.object(views, 'usuario_es_planificador', return_value=True), \
             patch.object(views, 'citacion_puede_editar_planificacion', return_value=True):
            respuesta_edicion = views.update_citation(editar, citacion.id)
        self.assertEqual(respuesta_edicion.status_code, 200, respuesta_edicion.content)
        self.assertTrue(json.loads(respuesta_edicion.content)['valid'])
        detalle.refresh_from_db()
        self.assertEqual((detalle.CDO_CALMACEN_DESTINO, detalle.CDO_CESTANQUE_DESTINO), ('SBH', 'TK03'))
        operacion.refresh_from_db()
        self.assertEqual(operacion.ONJ_CTK_DESTINO, 'TK03')
        plan = dict(DATO_OPERACION.objects.filter(CI_NID=citacion).values_list(
            'CAMP_NID__CA_CCODIGO', 'DO_CVALOR'
        ))
        self.assertEqual((plan['PLAN_ALMACEN_DESTINO'], plan['PLAN_ESTANQUE_DESTINO']),
                         ('SBH', 'TK03'))
        self.assertEqual((detalle.CDO_CBL, detalle.CDO_CCDA, detalle.CDO_CSUI),
                         ('BL-USUARIO', 'CDA-USUARIO', 'SUI-USUARIO'))
        self.assertEqual(detalle.CDO_CDI, 'DI-CORREGIDO')
        self.assertEqual(detalle.CDO_CNAVE_NAVIERA, 'NAVE-CORREGIDA')
        self.assertEqual(detalle.CDO_CBOOKING, 'BOOK-CORREGIDO')
        self.assertEqual(detalle.CDO_CBL_CONTENEDOR, 'CONT-CORREGIDO')
        self.assertEqual(detalle.CDO_CFECHA_PRODUCCION, '2026-01-01')
        self.assertEqual(detalle.CDO_CFECHA_VENCIMIENTO, '2027-01-01')
        self.assertEqual(views.detalle_operacional_dict(citacion)['bl'], 'BL-USUARIO')
        reabrir = RequestFactory().get(f'/get_citation_data/{citacion.id}/')
        reabrir.user = self.usuario
        with patch.object(views, 'usuario_es_planificador', return_value=True), \
             patch.object(views, 'citacion_puede_editar_planificacion', return_value=True), \
             patch.object(views, 'obtener_contrato_sap_visible_por_pedido', return_value=''):
            respuesta_reapertura = views.get_citation_data(reabrir, citacion.id)
        self.assertEqual(respuesta_reapertura.status_code, 200, respuesta_reapertura.content)
        datos = json.loads(respuesta_reapertura.content)['detalle_operacional']
        self.assertEqual((datos['bl'], datos['cda'], datos['sui']),
                         ('BL-USUARIO', 'CDA-USUARIO', 'SUI-USUARIO'))
        self.assertEqual((datos['almacen_destino'], datos['estanque_destino']), ('SBH', 'TK03'))
        manipulado = RequestFactory().post(f'/update_citation/{citacion.id}/', {
            'tipo_operacion': 'RECEPCION', 'almacen_destino': 'PATIO SBH',
            'estanque_destino': 'TK03', 'observacion': 'No debe guardarse',
        })
        manipulado.user = self.usuario
        with patch.object(views, 'usuario_es_planificador', return_value=True), \
             patch.object(views, 'citacion_puede_editar_planificacion', return_value=True):
            respuesta_invalida = views.update_citation(manipulado, citacion.id)
        self.assertEqual(respuesta_invalida.status_code, 400)
        citacion.refresh_from_db()
        detalle.refresh_from_db()
        self.assertEqual(citacion.CI_CCOMENTARIO, 'Correccion operacional')
        self.assertEqual((detalle.CDO_CALMACEN_DESTINO, detalle.CDO_CESTANQUE_DESTINO),
                         ('SBH', 'TK03'))

        detalle.CDO_CALMACEN_DESTINO = 'PROCESA'
        detalle.CDO_CESTANQUE_DESTINO = 'PROSE_G2'
        detalle.save(update_fields=['CDO_CALMACEN_DESTINO', 'CDO_CESTANQUE_DESTINO'])
        historico = RequestFactory().post(f'/update_citation/{citacion.id}/', {
            'tipo_operacion': 'RECEPCION', 'almacen_destino': 'PROCESA',
            'estanque_destino': 'PROSE_G2', 'observacion': 'Historico conservado',
        })
        historico.user = self.usuario
        with patch.object(views, 'usuario_es_planificador', return_value=True), \
             patch.object(views, 'citacion_puede_editar_planificacion', return_value=True):
            respuesta_historica = views.update_citation(historico, citacion.id)
        self.assertEqual(respuesta_historica.status_code, 200, respuesta_historica.content)
        detalle.refresh_from_db()
        self.assertEqual((detalle.CDO_CALMACEN_DESTINO, detalle.CDO_CESTANQUE_DESTINO),
                         ('PROCESA', 'PROSE_G2'))

    def test_nidal_etapa0_guarda_codigo_y_grupo_y_bloquea_post_invalido(self):
        filas = self._filas_estanque()
        def crear(codigo, muestreo, maestro):
            return self._crear_estanque_sbh(
                filas[1]['Contenedor'], 11, filas, cliente='C76957638', almacen='NIDAL',
                destino=codigo, muestreo=muestreo, maestro=maestro,
            )

        for codigo, muestreo in [('NIDAL_E2', None), ('NIDAL_E3', 'Si')]:
            maestro = [{'WhsCode': codigo, 'WhsName': 'Destino', 'Inactive': 'N'}]
            response = crear(codigo, muestreo, maestro)
            self.assertEqual(response.status_code, 200, response.content)
            cita = CITACION.objects.get(pk=json.loads(response.content)['citaciones'][0])
            self.assertEqual(cita.detalle_operacional.CDO_CALMACEN_DESTINO, 'NIDAL')
            self.assertEqual(cita.detalle_operacional.CDO_CESTANQUE_DESTINO, codigo)
            self.assertIs(cita.CI_BMUESTREO_PATIO, False)
            self.assertTrue(cita.CI_CVARIANTE_SECUENCIA)

        antes = CITACION.objects.count()
        for codigo, maestro, estado in (
            ('NIDAL_E2', [], 400),
            ('NIDAL_E3', [{'WhsCode': 'NIDAL_E3', 'Inactive': 'Y'}], 400),
            ('TK18', [{'WhsCode': 'TK18', 'Inactive': 'N'}], 400),
            ('NIDAL_E2', TimeoutError(), 503),
        ):
            respuesta = crear(codigo, 'Si', maestro)
            self.assertEqual(respuesta.status_code, estado, respuesta.content)
            self.assertEqual(CITACION.objects.count(), antes)

    def test_destinos_planificacion_sap_solo_empresa_y_secuencia_correcta(self):
        secuencia = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH')
        peticion = RequestFactory().get('/api/sap/destinos-estanque-sbh/', {
            'secuencia_id': secuencia.pk, 'almacen': 'NIDAL',
        })
        with patch.object(views, '_empresa_sap_request', return_value=2), patch(
            'apps.home.sap_di_api.consultar_destinos_activos_sbh', return_value=[
                {'WhsCode': 'NIDAL_E2', 'WhsName': 'BODEGA NIDAL ESTANQUE 2', 'Inactive': 'N'},
                {'WhsCode': 'NIDAL_E3', 'WhsName': 'BODEGA NIDAL ESTANQUE 3', 'Inactive': 'N'},
                {'WhsCode': 'TK18', 'WhsName': 'Otro grupo', 'Inactive': 'N'},
            ],
        ) as consulta:
            respuesta = views.API_SAP_DESTINOS_ESTANQUE_SBH(peticion)
            opciones = json.loads(respuesta.content)['opciones_estanque']
            self.assertEqual([o['valor'] for o in opciones], ['NIDAL_E2', 'NIDAL_E3'])
            self.assertIn('BODEGA NIDAL ESTANQUE 2', opciones[0]['texto'])
            consulta.assert_called_once_with(['NIDAL_E2', 'NIDAL_E3'])
            with patch.object(views, '_empresa_sap_request', return_value=1):
                self.assertEqual(views.API_SAP_DESTINOS_ESTANQUE_SBH(peticion).status_code, 403)
            secuencia.SE_CCODIGO = 'OTRA'
            secuencia.save(update_fields=['SE_CCODIGO'])
            self.assertEqual(views.API_SAP_DESTINOS_ESTANQUE_SBH(peticion).status_code, 403)
            self.assertEqual(consulta.call_count, 1)

    def _crear_estanque_sbh(self, contenedor, linea, filas, *,
                            origen='IMPORTACION', muestreo='No', cliente='',
                            almacen='SBH', destino='TK18', maestro=None):
        secuencia_estanque = SECUENCIA.objects.get(
            EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH',
        )
        item = {
            'fecha_llegada': '2026-10-16', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': origen, 'flujo': 'INGRESO_MERCADERIA', 'muestreo_patio': muestreo,
            'almacen_destino': almacen, 'estanque_destino': destino,
            'cliente': cliente, 'cliente_codigo': 'C-OTRO',
            'proveedor': f'maestro:{self.proveedor.id}',
            'proveedor_nombre': self.proveedor.SN_CRAZONSOCIAL,
            'codigo_proveedor_sap': self.proveedor.SN_CCODIGO_SAP,
            'codigo': '800111', 'insumo': 'Insumo QA', 'pedido': '10001074',
            'sap_opor_id': '6798', 'docentry': '6798', 'line_num': linea,
            'secuencia_id': secuencia_estanque.pk, 'contenedor': contenedor,
            'bl': 'BL-QA', 'nave_naviera': 'Naviera QA', 'booking': 'BK-QA',
        }
        if muestreo is None:
            item.pop('muestreo_patio')
        if maestro is not None:
            self.catalogo.return_value = maestro
            self.catalogo.side_effect = maestro if isinstance(maestro, Exception) else None
        request = RequestFactory().post('/crear-planificacion-citacion/', {
            'flujo': 'INGRESO_MERCADERIA', 'citaciones_json': json.dumps([item]),
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), patch(
            'apps.home.sap_di_api._rows', return_value=filas,
        ), patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value={
            'DocStatus': 'O', 'DocEntry': 6798, 'DocNum': 10001074,
            'LineNum': linea, 'ItemCode': '800111', 'OpenQty': '21.37',
        }) as saldo:
            response = views.CREAR_PLANIFICACION_CITACION(request)
        if linea == '':
            saldo.assert_not_called()
        return response

    def _filas_estanque(self):
        return [
            {'DocNum': 10001074, 'DocEntry': 6798, 'LineNum': linea, 'ItemCode': '800111',
             'Dscription': 'Producto QA', 'OpenQty': 21.37, 'LineStatus': 'O',
             'CardCode': 'PR', 'CardName': 'Proveedor', 'Contenedor': numero, 'U_CONTAINER': ''}
            for linea, numero in [(0, 'MSBU1695899'), (11, 'MSMU3406561')]
        ]

    def test_busqueda_estanque_parametrizada_sin_pedido_ni_articulo(self):
        secuencia = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH')
        filas = self._filas_estanque()
        fila = filas[1]
        fila['CardCode'] = 'PE0105'
        numero = fila['Contenedor']
        request = RequestFactory().get('/api/sap/pedidos-por-contenedor/', {
            'secuencia_id': secuencia.pk, 'contenedor': ' ' + numero.lower() + ' ',
        })
        request.user = self.usuario
        with patch.object(views, '_empresa_sap_request', return_value=2), patch(
            'apps.home.sap_di_api._rows', return_value=[fila],
        ) as consulta:
            respuesta = views.API_SAP_PEDIDOS_POR_CONTENEDOR(request)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            sql, parametros = consulta.call_args.args
            self.assertEqual(parametros, [numero, numero])
            self.assertNotIn(numero, sql)
            self.assertIn('T1."U_CONTAINER"', sql)
            self.assertIn("T1.\"LineStatus\" = 'O'", sql)
            self.assertIn('T1."OpenQty" > 0', sql)
            self.assertNotIn('T0."DocNum" = ?', sql)
            unica, = json.loads(respuesta.content)['lineas']
            self.assertEqual((unica['docnum'], unica['itemcode'], unica['cardcode']), (10001074, '800111', 'PE0105'))
            self.assertEqual((unica['docentry'], unica['line_num']), (6798, 11))
            fila.update(Contenedor='', U_CONTAINER=numero)
            respaldo, = json.loads(views.API_SAP_PEDIDOS_POR_CONTENEDOR(request).content)['lineas']
            self.assertTrue(respaldo['usa_respaldo'])
            self.assertEqual(respaldo['contenedor'], numero)

    def test_busqueda_por_contenedor_lista_todas_las_lineas_y_advierte_conflictos(self):
        from apps.home.sap_di_api import consultar_pedidos_por_contenedor_sbh
        filas = self._filas_estanque()
        numero = filas[1]['Contenedor']
        filas[0]['Contenedor'] = numero
        filas.append(dict(filas[1], DocNum=10001075, DocEntry=6799, U_CONTAINER='DISTINTO'))
        with patch('apps.home.sap_di_api._rows', return_value=filas):
            datos = consultar_pedidos_por_contenedor_sbh(numero, empresa_id=2)
            self.assertEqual([(f['docentry'], f['line_num']) for f in datos['lineas']], [
                (6798, 0), (6798, 11), (6799, 11),
            ])
            self.assertTrue(datos['lineas'][2]['conflicto_contenedor'])
        with patch('apps.home.sap_di_api._rows', return_value=[]):
            self.assertEqual(consultar_pedidos_por_contenedor_sbh(numero, empresa_id=2)['lineas'], [])

    def test_busqueda_contenedor_fuera_de_estanque_o_vacia_no_consulta_sap(self):
        for empresa, codigo, numero, estado in (
            (1, 'RECEPCION_ESTANQUE_SBH', 'ABC', 403),
            (2, 'RECEPCION_TRASVASIJE', 'ABC', 403),
            (2, 'RECEPCION_ESTANQUE_SBH', '  ', 400),
        ):
            secuencia = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO=codigo)
            request = RequestFactory().get('/api/sap/pedidos-por-contenedor/', {
                'secuencia_id': secuencia.pk, 'contenedor': numero,
            })
            with self.subTest(empresa=empresa, codigo=codigo), patch.object(
                views, '_empresa_sap_request', return_value=empresa,
            ), patch('apps.home.sap_di_api._rows') as consulta:
                self.assertEqual(views.API_SAP_PEDIDOS_POR_CONTENEDOR(request).status_code, estado)
                consulta.assert_not_called()

    def test_contenedor_repetido_exige_linea_explicita_y_valida(self):
        from apps.home.services import saldo_peso_guia
        filas = self._filas_estanque()
        numero = filas[1]['Contenedor']
        filas[0]['Contenedor'] = numero
        for linea in (0, 11):
            respuesta = self._crear_estanque_sbh(numero, linea, filas, origen='NACIONAL')
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
            self.assertEqual(saldo_peso_guia.linea_guardada(cita, 6798, '800111'), linea)
        self.assertEqual(self._crear_estanque_sbh(numero, 8, filas).status_code, 400)
        self.assertEqual(self._crear_estanque_sbh(numero, '', filas).status_code, 400)

    def test_contenedor_estanque_identidad_y_rechazo_de_cruce(self):
        from apps.home.services import saldo_peso_guia
        filas = self._filas_estanque()
        for numero, linea in [('MSBU1695899', 0), ('MSMU3406561', 11)]:
            respuesta = self._crear_estanque_sbh(numero, linea, filas)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
            self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, numero)
            self.assertEqual(saldo_peso_guia.linea_guardada(cita, 6798, '800111'), linea)
        for numero in ('MSMU3406561', 'INEXISTENTE'):
            respuesta = self._crear_estanque_sbh(numero, 0, filas)
            self.assertEqual(respuesta.status_code, 400, respuesta.content)

    def test_contenedor_importacion_respaldo_conflicto_y_duplicado(self):
        from apps.home.services import contenedor_estanque as ce
        filas = self._filas_estanque()
        filas[0].update(Contenedor='  ', U_CONTAINER='FCIU8466417')
        with patch.object(ce.sap_di_api, '_rows', return_value=filas):
            opciones = ce.lineas_articulo(2, '10001074', 6798, '800111')
            self.assertEqual(ce.resolver(opciones, 'fciu8466417')['line_num'], 0)
            filas[0]['Contenedor'] = 'OTRO'
            with self.assertRaisesRegex(ValueError, 'U_CONTAINER'):
                ce.resolver(ce.lineas_articulo(2, '10001074', 6798, '800111'), 'OTRO')
            filas[0].update(Contenedor='MSMU3406561', U_CONTAINER='')
            with self.assertRaisesRegex(ValueError, 'varias'):
                ce.resolver(ce.lineas_articulo(2, '10001074', 6798, '800111'), 'MSMU3406561')

    def test_importacion_pendiente_hasta_asociar_guia(self):
        from apps.home.services import contenedor_estanque as ce, saldo_peso_guia
        filas = self._filas_estanque()
        respuesta = self._crear_estanque_sbh('', '', filas)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
        self.assertEqual(ce.estado_actual(cita), ce.PENDIENTE)
        with self.assertRaisesRegex(ValueError, 'contenedor'):
            saldo_peso_guia.linea_guardada(cita, 6798, '800111')
        camion = SimpleNamespace(CPA_CLOTE_CONTENEDOR='MSMU3406561')
        with patch.object(ce.sap_di_api, '_rows', return_value=filas):
            with self.assertRaisesRegex(ValueError, 'guía'):
                ce.confirmar_guia(cita, camion, self.usuario, filas[0]['Contenedor'])
            self.assertEqual(ce.estado_actual(cita), ce.PENDIENTE)
            ce.confirmar_guia(cita, camion, self.usuario)
        cita.refresh_from_db()
        self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, 'MSMU3406561')
        self.assertEqual(saldo_peso_guia.linea_guardada(cita, 6798, '800111'), 11)

    def test_estanque_calidad_por_cliente_y_origen_con_y_sin_contenedor(self):
        from apps.home.services import contenedor_estanque as ce, ingreso_sap_sbh, saldo_peso_guia, sbh_ruta_calidad
        filas = self._filas_estanque()
        for origen, cliente, opcional in (
            ('IMPORTACION', 'C76957638', True),
            ('IMPORTACION', 'C-OTRO', False),
            ('NACIONAL', 'C76957638', False),
        ):
            for numero, linea in [(filas[0]['Contenedor'], 0), (filas[1]['Contenedor'], 11), ('', '')]:
                with self.subTest(origen=origen, cliente=cliente, linea=linea):
                    respuesta = self._crear_estanque_sbh(
                        numero, linea, filas, origen=origen, muestreo='Si', cliente=cliente,
                    )
                    self.assertEqual(respuesta.status_code, 200, respuesta.content)
                    cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
                    self.assertIs(cita.CI_BMUESTREO_PATIO, False)
                    self.assertEqual(cita.detalle_operacional.CDO_CTIPO_RECEPCION, origen)
                    self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, numero)
                    variante = sbh_ruta_calidad.IMPORTACION_CALIDAD_OPCIONAL if opcional else None
                    self.assertEqual(cita.CI_CVARIANTE_SECUENCIA, variante)
                    self.assertIs(sbh_ruta_calidad.calidad_opcional(cita), opcional)
                    self.assertIs(ingreso_sap_sbh.requiere_calidad_planta(cita), not opcional)
                    if numero:
                        self.assertEqual(saldo_peso_guia.linea_guardada(cita, 6798, '800111'), linea)
                    else:
                        self.assertEqual(ce.estado_actual(cita), ce.PENDIENTE)
                        with self.assertRaisesRegex(ValueError, 'contenedor'):
                            saldo_peso_guia.linea_guardada(cita, 6798, '800111')

    def test_nacional_estanque_no_admite_contenedor_de_otra_linea(self):
        filas = self._filas_estanque()
        respuesta = self._crear_estanque_sbh(filas[1]['Contenedor'], 0, filas, origen='NACIONAL')
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('contenedor', json.loads(respuesta.content)['message'])

    def test_estanque_nacional_sin_contenedor_resuelve_segun_guia(self):
        from apps.home.services import contenedor_estanque as ce, saldo_peso_guia
        filas = self._filas_estanque()
        respuesta = self._crear_estanque_sbh('', '', filas, origen='NACIONAL', muestreo=None)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
        self.assertIs(cita.CI_BMUESTREO_PATIO, False)
        camion = SimpleNamespace(CPA_CLOTE_CONTENEDOR=filas[1]['Contenedor'])
        with patch.object(ce.sap_di_api, '_rows', return_value=filas):
            ce.confirmar_guia(cita, camion, self.usuario)
        cita.refresh_from_db()
        self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, filas[1]['Contenedor'])
        self.assertEqual(saldo_peso_guia.linea_guardada(cita, 6798, '800111'), 11)

    def _caso_patio_estanque(self, origen, con_plan=True):
        from apps.home.models import CAMION_PATIO
        from django.utils import timezone

        self.usuario.is_superuser = True
        views.USERS_EMPRESA.objects.get_or_create(US_NID=self.usuario, EP_NID=self.sbh)
        secuencia = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO='RECEPCION_ESTANQUE_SBH')
        etapa = ETAPA.objects.create(
            US_NID=self.usuario,
            EP_NID=self.sbh,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='ASIGNACION_TEST',
            ET_CNOMBRE='Asignación estanque',
            ET_NCANTIDADMAXIMA=1,
            ET_BHABILITADO=True
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=self.usuario,
            EP_NID=self.sbh,
            SC_NID=secuencia,
            ET_NID=etapa,
            SE_NPASO=2,
            SE_BOBLIGATORIO=True,
            SE_BHABILITADO=True
        )
        filas = self._filas_estanque()
        numero = filas[1]['Contenedor']
        respuesta = self._crear_estanque_sbh(
            numero if con_plan else '', 11 if con_plan else '', filas, origen=origen,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cita = CITACION.objects.get(pk=json.loads(respuesta.content)['citaciones'][0])
        cita.CI_FFECHACITACION = timezone.now()
        cita.save(update_fields=['CI_FFECHACITACION'])
        camion = CAMION_PATIO.objects.create(
            EP_NID=self.sbh,
            US_GUARDIA_ID=self.usuario,
            CPA_CPATENTE='CRCD29',
            CPA_CTRANSPORTISTA_DECLARADO=self.proveedor.SN_CRAZONSOCIAL,
            CPA_CRUT_TRANSPORTISTA='76123456-0',
            CPA_CNUMERO_GUIA='12345',
            CPA_CRUT_CONDUCTOR='12345678-5',
            CPA_CNOMBRE_CONDUCTOR='Prueba local',
            CPA_CTIPO_RECEPCION=origen,
            CPA_CLOTE_CONTENEDOR=numero,
            CPA_CINSUMO_DECLARADO_GUIA='Aceite de Pescado',
            CPA_CESTADO=CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION
        )
        return cita, camion, filas

    def _post_patio_estanque(self, cita, camion, **extra):
        request = RequestFactory().post('/', {'citacion_id': cita.pk, **extra})
        request.user = self.usuario
        request.session = {}
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return views.CAMION_PATIO_ASOCIAR(request, camion.pk)

    def test_patio_estanque_no_premia_contenedor_en_otra_secuencia(self):
        from apps.home.services import contenedor_estanque
        cita, camion, _ = self._caso_patio_estanque('NACIONAL')
        cita.SC_NID = SECUENCIA.objects.get(EP_NID=self.sbh, SE_CCODIGO='RECEPCION_SERVICIO')
        self.assertIsNone(contenedor_estanque.contenedor_planificado(cita))
        camion.CPA_CLOTE_CONTENEDOR = ''
        base = views._score_citacion_camion_patio(camion, cita)[0]
        camion.CPA_CLOTE_CONTENEDOR = cita.detalle_operacional.CDO_CBL_CONTENEDOR
        self.assertEqual(views._score_citacion_camion_patio(camion, cita)[0], base)
        camion.CPA_CLOTE_CONTENEDOR = 'OTRO'
        contenedor_estanque.confirmar_guia(cita, camion, self.usuario)

    def test_patio_estanque_puntaje_contenedor_supera_bl_y_conserva_ambos(self):
        cita, camion, filas = self._caso_patio_estanque('IMPORTACION')
        numero = filas[1]['Contenedor']
        camion.CPA_CLOTE_CONTENEDOR = ' ' + numero.lower() + ' '
        con_numero = views._serializar_citacion_patio(camion, cita)
        self.assertEqual(con_numero['contenedor'], numero)
        self.assertTrue(con_numero['contenedor_coincide'])
        self.assertEqual(con_numero['bl'], cita.detalle_operacional.CDO_CBL)
        camion.CPA_CLOTE_CONTENEDOR = numero[:-1]
        parcial = views._serializar_citacion_patio(camion, cita)
        self.assertFalse(parcial['contenedor_coincide'])
        camion.CPA_CBL = cita.detalle_operacional.CDO_CBL
        solo_bl = views._serializar_citacion_patio(camion, cita)
        self.assertGreater(con_numero['score'], solo_bl['score'])
        self.assertGreater(solo_bl['score'], parcial['score'])
        self.assertFalse(solo_bl['contenedor_coincide'])

    def test_patio_estanque_rechazo_atomico_y_asociacion_con_guia_normalizada(self):
        from apps.home.services import contenedor_estanque as ce, saldo_peso_guia
        cita, camion, filas = self._caso_patio_estanque('IMPORTACION')
        numero = filas[1]['Contenedor']
        item = filas[1]
        camion.CPA_CBL = cita.detalle_operacional.CDO_CBL
        for valor in ('', filas[0]['Contenedor'], numero[:-1], numero[:3] + ' ' + numero[3:]):
            with self.subTest(patio=valor):
                camion.CPA_CLOTE_CONTENEDOR = valor
                camion.save()
                with patch.object(ce.sap_di_api, '_rows') as consulta:
                    respuesta = self._post_patio_estanque(cita, camion, contenedor_guia=numero)
                self.assertEqual(respuesta.status_code, 400, respuesta.content)
                self.assertIn('contenedor', json.loads(respuesta.content)['message'])
                consulta.assert_not_called()
                camion.refresh_from_db()
                cita.refresh_from_db()
                self.assertIsNone(camion.CI_NID_id)
                self.assertEqual(camion.CPA_CESTADO, camion.ESTADO_PENDIENTE_ASOCIACION)
                self.assertEqual(camion.CPA_CLOTE_CONTENEDOR, valor)
                self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, numero)
                self.assertEqual(saldo_peso_guia.linea_guardada(cita, item['DocEntry'], item['ItemCode']), 11)
        camion.CPA_CLOTE_CONTENEDOR = ' ' + numero.lower() + ' '
        camion.save()
        with patch.object(ce.sap_di_api, '_rows', return_value=filas):
            respuesta = self._post_patio_estanque(cita, camion)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        camion.refresh_from_db()
        self.assertEqual(camion.CI_NID_id, cita.pk)

    def test_patio_estanque_nacional_linea_pendiente_exige_registro_y_resolucion_unica(self):
        from apps.home.services import contenedor_estanque as ce, saldo_peso_guia
        cita, camion, filas = self._caso_patio_estanque('NACIONAL', con_plan=False)
        item = filas[1]
        numero = item['Contenedor']
        duplicada = dict(item, LineNum=13)
        for valor, respuesta_sap in [('', filas), (numero, filas + [duplicada])]:
            camion.CPA_CLOTE_CONTENEDOR = valor
            camion.save()
            with patch.object(ce.sap_di_api, '_rows', return_value=respuesta_sap):
                respuesta = self._post_patio_estanque(cita, camion, contenedor_guia=numero)
            self.assertEqual(respuesta.status_code, 400, respuesta.content)
            camion.refresh_from_db()
            cita.refresh_from_db()
            self.assertIsNone(camion.CI_NID_id)
            self.assertEqual(ce.estado_actual(cita), ce.PENDIENTE)
            with self.assertRaisesRegex(ValueError, 'contenedor'):
                saldo_peso_guia.linea_guardada(cita, item['DocEntry'], item['ItemCode'])
        with patch.object(ce.sap_di_api, '_rows', return_value=filas):
            respuesta = self._post_patio_estanque(cita, camion)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cita.refresh_from_db()
        self.assertEqual(cita.detalle_operacional.CDO_CBL_CONTENEDOR, numero)
        self.assertEqual(saldo_peso_guia.linea_guardada(cita, item['DocEntry'], item['ItemCode']), 11)
