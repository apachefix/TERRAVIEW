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

    def test_subflujos_persisten_documentos_editados_y_descartan_guia(self):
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

    def test_lote_heterogeneo_resuelve_y_persiste_cada_linea_independiente(self):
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

    def test_ambiguedad_indica_citacion_y_aborta_lote_completo(self):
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
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'consultar_saldo_linea_pedido_sap', side_effect=[
                 {'DocStatus': 'O', 'DocEntry': 701, 'DocNum': 45001, 'LineNum': 0,
                  'ItemCode': 'ITEM-26', 'OpenQty': '10'},
                 ValueError('No se pudo identificar una línea SAP única para planificar.'),
             ]):
            response = views.CREAR_PLANIFICACION_CITACION(request)

        self.assertEqual(response.status_code, 400)
        mensaje = json.loads(response.content)['message']
        self.assertIn('Citación 2', mensaje)
        self.assertIn('ITEM-AMBIGUO', mensaje)
        self.assertIn('45002', mensaje)
        self.assertIn('sin identificar', mensaje)
        self.assertEqual((PLANIFICACION.objects.count(), CITACION.objects.count()), antes)

    def test_doble_post_con_misma_clave_no_multiplica_registros(self):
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

    def test_planificacion_existente_admite_otra_secuencia_del_mismo_partial(self):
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
