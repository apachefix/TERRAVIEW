import json
from contextlib import ExitStack
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.home import catalogo_insumos_terramar as catalogo, views
from apps.home.models import CITACION, CITACION_ITEM, EMPRESA, ITEM, PLANIFICACION
from .test_crear_planificacion_terramar_ruta import CrearPlanificacionTerramarRutaTests


# Aprobación únicamente SINTÉTICA: no habilita grupos en configuración real.
@override_settings(TERRAMAR_RECEPCION_SAP_GRUPOS_APROBADOS=(103,))
class CatalogoRecepcionTerramarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        CrearPlanificacionTerramarRutaTests.setUpTestData.__func__(cls)

    payload = CrearPlanificacionTerramarRutaTests.payload
    autenticar = CrearPlanificacionTerramarRutaTests.autenticar

    def setUp(self):
        self.autenticar()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(catalogo, 'company_value', return_value='synthetic'))
        self.schema = self.stack.enter_context(patch.object(catalogo, 'get_sap_company_db', return_value='SBOTERRACHILE'))
        self.sap = self.stack.enter_context(patch.object(catalogo, '_rows', side_effect=self.filas_sap))
        self.stack.enter_context(patch.object(views, 'guardar_detalle_operacional_citacion'))
        self.stack.enter_context(patch.object(views, 'guardar_detalle_despacho_citacion'))
        self.stack.enter_context(patch.object(views, 'guardar_datos_planificacion_operacional'))
        self.stack.enter_context(patch.object(views, 'guardar_ruta_transportista_revision'))

    @staticmethod
    def filas_sap(sql, params, **kwargs):
        termino = str(params[-1]).strip('%').upper()
        fila = {'ItemCode': '599999', 'ItemName': 'HARINA DE CERDO Y VISCERA DE AVE 50%',
                'ItmsGrpCod': 103, 'PrchseItem': 'Y', 'InvntItem': 'Y'}
        return [fila] if termino in fila['ItemCode'] or termino in fila['ItemName'] else []

    def buscar(self, termino):
        return self.client.get(reverse('catalogo_recepcion_terramar'), {'q': termino})

    def guardar(self, *, plan=None, seleccion='sap:599999', extra=None):
        data = self.payload()
        filas = json.loads(data['citaciones_json'])
        filas[0].update(item_id=seleccion, codigo_sap='599999', insumo='NOMBRE FALSIFICADO')
        if plan:
            fecha = plan.PL_FFECHAINICIO.strftime('%Y-%m-%d')
            filas[0]['fecha_llegada'] = fecha
            data['planificacion_existente_id'] = plan.pk
        if extra:
            filas.append(dict(filas[0], **extra))
        data['citaciones_json'] = json.dumps(filas)
        return self.client.post(reverse('crear_planificacion_citacion'), data)

    def crear(self):
        response = self.guardar()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['success'], response.content)
        return CITACION.objects.get(pk=response.json()['citaciones'][0])

    def test_buscar_codigo_y_nombre_no_escribe_y_guarda_nombre_sap(self):
        for termino in ('599999', 'CERDO Y VISCERA'):
            response = self.buscar(termino)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['results'][0]['id'], 'sap:599999')
            self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())
        citacion = self.crear()
        local = CITACION_ITEM.objects.get(CI_NID=citacion).IT_NID
        self.assertEqual(local.EP_NID_id, 1)
        self.assertEqual(local.IT_CNOMBRE, 'HARINA DE CERDO Y VISCERA DE AVE 50%')

    def test_existente_reutiliza_item_y_planificacion(self):
        original = self.crear()
        planes = PLANIFICACION.objects.count()
        response = self.guardar(plan=original.PL_NID)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['success'], response.content)
        nueva = CITACION.objects.get(pk=response.json()['citaciones'][0])
        self.assertEqual(nueva.PL_NID_id, original.PL_NID_id)
        self.assertEqual(PLANIFICACION.objects.count(), planes)
        self.assertEqual(nueva.CI_NCUPO, original.CI_NCUPO + 1)
        self.assertEqual(ITEM.objects.filter(EP_NID_id=1, IT_CCODIGO='599999').count(), 1)
        self.assertEqual(CITACION_ITEM.objects.get(CI_NID=nueva).IT_NID_id,
                         CITACION_ITEM.objects.get(CI_NID=original).IT_NID_id)

    def test_sql_parametrizado_acotado_y_destino_solo_empresa_1(self):
        self.buscar("cerdo' OR 1=1 --%_")
        sql, parametros = self.sap.call_args.args
        self.assertIn('SELECT TOP 30', sql)
        self.assertIn('"SBOTERRACHILE"."OITM"', sql)
        self.assertIn('"PrchseItem" = ?', sql)
        self.assertIn('"InvntItem" = ?', sql)
        self.assertNotIn("cerdo'", sql.lower())
        self.assertIn("%CERDO' OR 1=1 --!%!_%", parametros)
        self.assertEqual(self.sap.call_args.kwargs, {'empresa_id': 1})

    def test_sin_regla_no_amplia_catalogo_aunque_sap_devuelva_grupo_103(self):
        with override_settings(TERRAMAR_RECEPCION_SAP_GRUPOS_APROBADOS=()):
            self.assertEqual(self.buscar('599999').json()['results'], [])
            response = self.guardar()
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn('pendiente', self.buscar('599999').json()['aviso'])
        self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())

    def test_no_elegibles_rechazados_en_backend(self):
        for cambio in ({'ItmsGrpCod': 999}, {'PrchseItem': 'N'}, {'InvntItem': 'N'}):
            with self.subTest(cambio=cambio):
                fila = self.filas_sap('', ['599999'])[0] | cambio
                self.sap.side_effect = None
                self.sap.return_value = [fila]
                self.assertEqual(self.guardar().status_code, 400)
        self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())
        self.assertEqual(CITACION.objects.count(), 0)
        self.assertEqual(PLANIFICACION.objects.count(), 0)

    def test_empresa_ajena_y_codigo_adulterado_rechazados(self):
        otra = EMPRESA.objects.create(id=2, EP_CRAZONSOCIAL='SBH', EP_CRUT='2-7',
                                     EP_CBASEDATOS='synthetic', EP_CUSUARIOSBD='x', EP_CPORT='0')
        item = ITEM.objects.create(EP_NID=otra, IT_CCODIGO='599999', IT_CNOMBRE='Otra empresa')
        self.assertEqual(self.guardar(seleccion=str(item.pk)).status_code, 400)
        with self.assertRaises(catalogo.CatalogoInsumosError):
            catalogo.validar_insumo(1, 'sap:599999', '500031')
        with self.assertRaises(catalogo.CatalogoInsumosError):
            catalogo.validar_insumo(2, 'sap:599999')
        with patch.object(views, 'Verificar_empresa', return_value=2):
            self.assertEqual(self.buscar('599999').status_code, 400)

    def test_caida_sap_conserva_locales_y_rechaza_nuevos_sin_huerfanos(self):
        self.sap.side_effect = OSError('SAP simulado no responde')
        response = self.buscar('Harina')
        self.assertIn(str(self.item.pk), [x['id'] for x in response.json()['results']])
        self.assertIn('No se pudo consultar', response.json()['aviso'])
        self.assertEqual(self.guardar().status_code, 503)
        self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())
        self.assertEqual(PLANIFICACION.objects.count(), 0)
        local = self.payload()
        response = self.client.post(reverse('crear_planificacion_citacion'), local)
        self.assertTrue(response.json()['success'], response.content)

    def test_destino_qa_y_credenciales_globales_no_son_respaldo(self):
        self.schema.return_value = 'TESTTERRACHILE'
        self.assertEqual(self.guardar().status_code, 503)
        self.sap.assert_not_called()
        self.schema.return_value = 'SBOTERRACHILE'
        with patch.object(catalogo, 'company_value', return_value=''):
            self.assertEqual(self.guardar().status_code, 503)
        self.sap.assert_not_called()

    def test_fallo_de_guardado_revierte_item_citacion_y_plan(self):
        with patch.object(views, 'guardar_detalle_operacional_citacion', side_effect=RuntimeError('fallo sintético')):
            response = self.guardar()
        self.assertFalse(response.json()['success'])
        self.assertEqual(CITACION.objects.count(), 0)
        self.assertEqual(PLANIFICACION.objects.count(), 0)
        self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())

    def datos_edicion(self, citacion, seleccion):
        return {'item_id': seleccion, 'secuencia_id': citacion.SC_NID_id,
                'fecha_llegada': '2026-08-10', 'hora_citacion': '09:30',
                'numero_guia': 'GUIA-EDIT', 'transporte_a_cargo': 'Cliente'}

    def test_edicion_cambia_a_elegible_y_conserva_historico_sin_consultar_sap(self):
        citacion = self.crear()
        url = reverse('editar_citacion_recepcion_terramar', args=[citacion.pk])
        historico = ITEM.objects.create(EP_NID=self.empresa, IT_CCODIGO='HISTORICO', IT_CNOMBRE='Antiguo')
        CITACION_ITEM.objects.filter(CI_NID=citacion).update(IT_NID=historico)
        with patch.object(catalogo, 'consultar_sap', side_effect=AssertionError('histórico no requiere SAP')):
            self.assertIn(str(historico.pk), [x['id'] for x in self.client.get(url).json()['insumos']])
            response = self.client.post(url, self.datos_edicion(citacion, str(historico.pk)))
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CITACION_ITEM.objects.get(CI_NID=citacion).IT_NID_id, historico.pk)
        response = self.client.post(url, self.datos_edicion(citacion, 'sap:599999'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CITACION_ITEM.objects.get(CI_NID=citacion).IT_NID.IT_CCODIGO, '599999')

    def test_fallo_edicion_revierte_importacion(self):
        citacion = self.crear()
        relacion = CITACION_ITEM.objects.get(CI_NID=citacion)
        relacion.IT_NID = self.item
        relacion.save()
        ITEM.objects.filter(IT_CCODIGO='599999').delete()
        with patch.object(views, 'guardar_dato_operacion_codigo', side_effect=RuntimeError('fallo sintético')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('editar_citacion_recepcion_terramar', args=[citacion.pk]),
                                 self.datos_edicion(citacion, 'sap:599999'))
        self.assertFalse(ITEM.objects.filter(IT_CCODIGO='599999').exists())
        relacion.refresh_from_db()
        self.assertEqual(relacion.IT_NID_id, self.item.pk)

    def test_servicio_materializa_solo_en_transaccion_y_reutiliza(self):
        validado = catalogo.validar_insumo(1, 'sap:599999')
        with transaction.atomic():
            uno = catalogo.materializar_insumo(1, validado)
            dos = catalogo.materializar_insumo(1, validado)
        self.assertEqual(uno.pk, dos.pk)
