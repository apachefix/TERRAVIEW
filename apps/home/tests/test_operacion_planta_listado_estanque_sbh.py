from datetime import datetime
from decimal import Decimal
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.home import views
from apps.home.models import (
    CAMION_PATIO, CITACION, CITACION_DETALLE_OPERACIONAL, CITACION_DESPACHO_DETALLE,
    CITACION_DESPACHO_CARGA, CITACION_DESPACHO_ACUERDO_OPERACIONAL,
    CITACION_DESPACHO_ACUERDO_ESTANQUE, CITACION_PROSESA_RELACION, CITACION_ITEM, ITEM, SECUENCIA, SOCIONEGOCIO,
)
from apps.home.tests import test_operaciones_terminadas as fixture


COLUMNAS = ['ACCIONES', 'FECHA CITACIÓN', 'CLIENTE', 'INGREDIENTE', 'N° GUÍA', 'PATENTE',
            'NOMBRE CONDUCTOR', 'ESTANQUE DESTINO', 'ESTADO / ETAPA ACTUAL', 'NÚMERO CITACIÓN']


class ListadoOperacionSbhTests(TestCase):
    crear_citacion = classmethod(fixture.OperacionesTerminadasTests.crear_citacion.__func__)
    empresa = classmethod(fixture.OperacionesTerminadasTests.empresa.__func__)
    habilitar = classmethod(fixture.OperacionesTerminadasTests.habilitar.__func__)
    log = classmethod(fixture.OperacionesTerminadasTests.log.__func__)
    confirmar = classmethod(fixture.OperacionesTerminadasTests.confirmar.__func__)

    @classmethod
    def setUpTestData(cls):
        fixture.OperacionesTerminadasTests.setUpTestData.__func__(cls)
        cls.recepcion = cls.citaciones[(2, 'RECEPCION', 'activa')]
        cls.despacho = cls.citaciones[(2, 'DESPACHO', 'activa')]
        cls.proveedor = SOCIONEGOCIO.objects.create(EP_NID=cls.sbh, SN_CRAZONSOCIAL='Proveedor distinto QA',
            SN_CRUT='76000000-1', SN_CTIPO='S')
        cls.cliente = SOCIONEGOCIO.objects.create(EP_NID=cls.sbh, SN_CRAZONSOCIAL='Cliente maestro QA',
            SN_CRUT='76000000-2', SN_CTIPO='C')
        cls.recepcion.PRO_NID = cls.proveedor
        cls.recepcion.SN_NID = cls.cliente
        cls.recepcion.CI_CNUMERODOCUMENTO = '60204-QA'
        cls.recepcion.CI_FFECHACITACION = datetime(2026, 11, 2, 10, tzinfo=ZoneInfo('America/Santiago'))
        cls.recepcion.save()
        CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=cls.recepcion, EP_NID=cls.sbh,
            CDO_CORIGEN='planificacion', CDO_CINSUMO='ACEITE DE CANOLA', CDO_CESTANQUE_DESTINO='TK03')
        views.guardar_dato_operacion_codigo(cls.recepcion, views.PLAN_CLIENTE_SAP, 'Cliente Plan QA', cls.operador)
        views.guardar_dato_operacion_codigo(cls.recepcion, 'ING_NOMBRE_CONDUCTOR', 'Conductor Recepción QA', cls.operador)
        views.guardar_dato_operacion_codigo(cls.recepcion, 'ETA3_ESTANQUE', 'TK05', cls.operador)
        CAMION_PATIO.objects.create(EP_NID=cls.sbh, CI_NID=cls.recepcion, CPA_CPATENTE='VDDS10',
            CPA_CNOMBRE_CONDUCTOR='Conductor patio QA', CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            US_GUARDIA_ID=cls.guardia)
        cls.despacho.CI_CNUMERODOCUMENTO = '78543-QA'
        cls.despacho.CI_FFECHACITACION = datetime(2026, 12, 3, 10, tzinfo=ZoneInfo('America/Santiago'))
        cls.despacho.save()
        CITACION_DESPACHO_DETALLE.objects.create(CI_NID=cls.despacho, EP_NID=cls.sbh,
            CDD_CSAP_CLIENTE_NOMBRE='Cliente Despacho QA', CDD_CCONDUCTOR='Conductor Despacho QA', CDD_CPATENTE='CVFC21')
        carga = CITACION_DESPACHO_CARGA.objects.create(CI_NID=cls.despacho, US_NID=cls.operador,
            cantidad_total=Decimal('27'), zona_carga='QA')
        acuerdo = CITACION_DESPACHO_ACUERDO_OPERACIONAL.objects.create(carga=carga, sap_abs_id=4717,
            numero_acuerdo='4717', cliente_codigo='QA-C', cliente_nombre='Cliente Despacho QA',
            cantidad=Decimal('27'), orden=1)
        for orden, bodega in enumerate(('TK01', 'TK06'), 1):
            CITACION_DESPACHO_ACUERDO_ESTANQUE.objects.create(acuerdo=acuerdo, warehouse_code=bodega,
                item_code='QA-1', item_name='ACEITE GRANEL QA', linea_acuerdo='0', unidad_medida='MT',
                cantidad=Decimal('13.5'), orden=orden)
        cls.incompleta = cls.crear_citacion(cls.sbh, cls.recepcion.PL_NID, cls.recepcion.SC_NID, 'RECEPCION', 50)
        cls.incompleta.CI_CNUMERODOCUMENTO = ''
        cls.incompleta.PRO_NID = cls.proveedor
        cls.incompleta.CI_FFECHACITACION = datetime(2026, 10, 29, 10, tzinfo=ZoneInfo('America/Santiago'))
        cls.incompleta.save()
        cls.habilitar(cls.incompleta)
        secuencia_p2 = SECUENCIA.objects.create(US_NID=cls.operador, EP_NID=cls.sbh, SE_CTIPO='RECEPCION',
            SE_CCODIGO=views.SECUENCIA_RECEPCION_PROSESA_PISO_2, SE_CNOMBRE='Retiro QA')
        cls.piso2 = cls.crear_citacion(cls.sbh, cls.recepcion.PL_NID, secuencia_p2, 'RECEPCION', 51)
        cls.piso2.CI_CNUMERODOCUMENTO = ''
        cls.piso2.save(update_fields=['CI_CNUMERODOCUMENTO'])
        CITACION_PROSESA_RELACION.objects.create(EP_NID=cls.sbh, CI_NID_ORIGEN=cls.recepcion, CI_NID_RETIRO=cls.piso2,
            US_NID=cls.operador)

    def test_fuentes_precargadas_sin_consultas_por_fila(self):
        ids = [self.recepcion.pk, self.despacho.pk, self.incompleta.pk, self.piso2.pk]
        filas = list(views.preparar_queryset_listado_operacion_sbh(CITACION.objects.filter(pk__in=ids)))
        with self.assertNumQueries(0):
            datos = {fila.pk: views.resolver_valores_listado_operacion_sbh(fila) for fila in filas}
        r = datos[self.recepcion.pk]
        self.assertEqual(r, {'cliente_operacional': 'Cliente Plan QA', 'ingrediente_operacional': 'ACEITE DE CANOLA',
            'numero_documento_listado': '60204-QA', 'patente_operacional': 'VDDS10', 'operacion_conductor': 'Conductor Recepción QA',
            'estanque_destino': 'TK05'})
        d = datos[self.despacho.pk]
        self.assertEqual(d, {'cliente_operacional': 'Cliente Despacho QA', 'ingrediente_operacional': 'ACEITE GRANEL QA',
            'numero_documento_listado': '78543-QA', 'patente_operacional': 'CVFC21', 'operacion_conductor': 'Conductor Despacho QA',
            'estanque_destino': 'TK01, TK06'})
        self.assertEqual(set(datos[self.incompleta.pk].values()), {'Sin información'})
        self.assertEqual(datos[self.piso2.pk]['numero_documento_listado'], '60204-QA')
        self.assertNotIn('Proveedor distinto QA', r.values())

    def test_ingrediente_y_conductor_desde_fuentes_alternativas(self):
        cita = self.incompleta
        camion = CAMION_PATIO.objects.create(EP_NID=self.sbh, CI_NID=cita, CPA_CPATENTE='QA9999',
            CPA_CNOMBRE_CONDUCTOR='Conductor declarado QA', CPA_CINSUMO_DECLARADO_GUIA='Producto patio',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION, US_GUARDIA_ID=self.guardia)
        def resolver():
            fila = views.preparar_queryset_listado_operacion_sbh(CITACION.objects.filter(pk=cita.pk)).get()
            with self.assertNumQueries(0):
                return views.resolver_valores_listado_operacion_sbh(fila)
        self.assertEqual(resolver()['ingrediente_operacional'], 'Producto patio')
        self.assertEqual(resolver()['operacion_conductor'], camion.CPA_CNOMBRE_CONDUCTOR)
        views.guardar_dato_operacion_codigo(cita, 'ING_INSUMO_DECLARADO_GUIA', 'Producto ingresado', self.operador)
        self.assertEqual(resolver()['ingrediente_operacional'], 'Producto ingresado')
        item = ITEM.objects.create(EP_NID=self.sbh, IT_CCODIGO='QA-ITEM', IT_CNOMBRE='Categoría QA')
        CITACION_ITEM.objects.create(EP_NID=self.sbh, CI_NID=cita, IT_NID=item)
        self.assertEqual(resolver()['ingrediente_operacional'], 'Categoría QA')

    def test_bandejas_activas_y_filtros_aislados(self):
        self.client.force_login(self.operador)
        url = reverse('cit_listall_recepciones')
        for tipo, cita, cliente in (('RECEPCION', self.recepcion, 'Cliente Plan QA'),
                                    ('DESPACHO', self.despacho, 'Cliente Despacho QA')):
            with self.subTest(tipo=tipo):
                respuesta = self.client.get(url, {'_empresa_id': 2, 'tipo': tipo, 'contexto': 'operacion_planta',
                    'secuencia': cita.SC_NID_id})
                self.assertEqual(respuesta.status_code, 200)
                self.assertTrue(respuesta.context['listado_operacional_sbh'])
                self.assertFalse(respuesta.context['ocultar_cliente_operacion_recepcion'])
                self.assertContains(respuesta, cliente)
                self.assertContains(respuesta, f'/operacion-planta/{cita.pk}/')
                self.assertEqual([c.pk for c in respuesta.context['object_list'] if c.pk == cita.pk], [cita.pk])
        for empresa, tipo, contexto in ((1, 'RECEPCION', 'operacion_planta'), (2, 'SERVICIO', 'operacion_planta'),
                (2, 'RECEPCION', 'operacion_planta_terminadas'), (2, 'DESPACHO', 'operacion_planta_terminadas')):
            respuesta = self.client.get(url, {'_empresa_id': empresa, 'tipo': tipo, 'contexto': contexto})
            self.assertEqual(respuesta.status_code, 200)
            self.assertFalse(respuesta.context['listado_operacional_sbh'])
        self.client.force_login(self.solo_terramar)
        respuesta = self.client.get(url, {'_empresa_id': 2, 'tipo': 'RECEPCION', 'contexto': 'operacion_planta'})
        self.assertNotContains(respuesta, 'Cliente Plan QA', status_code=respuesta.status_code)


class ListadoOperacionSbhTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = Path('apps/templates/home/CITACION/cit_listall.html').read_text(encoding='utf-8')
        inicio = cls.template.index('<thead>')
        fin = cls.template.index('</thead>', inicio) + len('</thead>')
        cls.encabezado = Template(cls.template[inicio:fin])

    def test_presentacion_solo_empresa_y_pestanas_activas(self):
        for tipo in ('RECEPCION', 'DESPACHO'):
            self.assertTrue(views.es_presentacion_listado_operacion_sbh(2, tipo, True, False))
            self.assertFalse(views.es_presentacion_listado_operacion_sbh(1, tipo, True, False))
            self.assertFalse(views.es_presentacion_listado_operacion_sbh(2, tipo, True, True))
            self.assertFalse(views.es_presentacion_listado_operacion_sbh(2, tipo, False, False))
        self.assertFalse(views.es_presentacion_listado_operacion_sbh(2, 'SERVICIO', True, False))

    def test_encabezado_sbh_en_orden_y_controles_datatables(self):
        for tipo in ('RECEPCION', 'DESPACHO'):
            html = self.encabezado.render(Context({'listado_operacional_sbh': True, 'contexto_operacion_planta': True,
                'tipo_citacion_actual': tipo}))
            columnas = [texto.strip() for texto in re.findall(r'<th(?: [^>]*)?>(.*?)</th>', html)]
            self.assertEqual(columnas, COLUMNAS)
            self.assertIn('data-orderable="false" data-searchable="false"', html)
        self.assertIn('data-order="{{ object.CI_FFECHACITACION|date:', self.template)
        self.assertIn('.tabla-operacion-sbh .col-ingrediente', self.template)

    def test_otros_flujos_conservan_encabezado_anterior(self):
        html = self.encabezado.render(Context({'listado_operacional_sbh': False,
            'ocultar_cliente_operacion_recepcion': False}))
        for columna in ('NÚMERO PLANIFICACION', 'TIPO DOCUMENTO', 'NÚMERO DOCUMENTO', 'NÚMERO CUPO', 'NOMBRE SECUENCIA'):
            self.assertIn(columna, html)
        self.assertNotIn('INGREDIENTE', html)
