import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.despacho_sbh_transporte import (
    obtener_alternativas_transporte_sbh,
    mensaje_sin_alternativas_sbh,
    resolver_destino_despacho_sap,
    validar_alternativa_transporte_sbh,
)
from apps.home.models import (
    COMUNA,
    CONDUCTOR,
    EMPRESA,
    PROVINCIA,
    REGION,
    RUTA,
    SOCIONEGOCIO,
    TARIFA_GLOBAL,
)


class TransporteInteligenteDespachoSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sbh = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-9',
            EP_CBASEDATOS='sbh', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )
        cls.terramar = EMPRESA.objects.create(
            id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='1-9',
            EP_CBASEDATOS='terramar', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )
        cls.usuario = get_user_model().objects.create_user('planificador_transporte_sbh')
        region = REGION.objects.create(RG_CNOMBRE='Biobío', RG_CCODIGO='VIII')
        provincia = PROVINCIA.objects.create(
            RG_NID=region, PV_CNOMBRE='Prueba', PV_CCODIGO='PRUEBA'
        )
        cls.coronel = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Coronel', COM_CCODIGO='COR'
        )
        cls.osorno = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Osorno', COM_CCODIGO='OSO'
        )
        cls.calbuco = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Calbuco', COM_CCODIGO='CAL'
        )
        cls.castro = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Castro', COM_CCODIGO='CAS'
        )
        cls.llanquihue = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Llanquihue', COM_CCODIGO='LLA'
        )

        def ruta(pk, nombre, origen, destino, empresa=None, habilitada=True):
            return RUTA.objects.create(
                id=pk, EP_NID=empresa or cls.sbh,
                RG_NID_INICIO=region, PV_NID_INICIO=provincia, COM_NID_INICIO=origen,
                RG_NID_TERMINO=region, PV_NID_TERMINO=provincia, COM_NID_TERMINO=destino,
                RUT_NTIEMPOMAXIMOENTREGA=Decimal('1'),
                RUT_NTIEMPOESTADIAPLANTA=Decimal('1'),
                RUT_CNOMBRE=nombre, RUT_CCODIGO=f'R-{pk}',
                RUT_BHABILITADO=habilitada,
            )

        cls.ruta_69 = ruta(69, 'CORONEL -> OSORNO', cls.coronel, cls.osorno)
        cls.ruta_81 = ruta(81, 'CORONEL -> OSORNO (ACEITES)', cls.coronel, cls.osorno)
        cls.ruta_73 = ruta(73, 'LLANQUIHUE -> OSORNO', cls.llanquihue, cls.osorno)
        cls.ruta_71 = ruta(71, 'CORONEL -> CALBUCO (PARGUA)', cls.coronel, cls.calbuco)
        cls.ruta_99 = ruta(99, 'CORONEL -> PARGUA (ACEITES)', cls.coronel, cls.calbuco)
        cls.ruta_calbuco = ruta(100, 'CORONEL -> CALBUCO', cls.coronel, cls.calbuco)
        cls.ruta_72 = ruta(72, 'CORONEL -> CASTRO', cls.coronel, cls.castro)
        cls.ruta_101 = ruta(
            101, 'CORONEL -> CASTRO (ACEITES)', cls.coronel, cls.castro
        )
        cls.ruta_coronel = ruta(104, 'CORONEL LOCAL', cls.coronel, cls.coronel)
        cls.ruta_deshabilitada = ruta(
            102, 'CORONEL -> OSORNO INACTIVA', cls.coronel, cls.osorno, habilitada=False
        )
        cls.ruta_empresa_1 = ruta(
            103, 'CORONEL -> OSORNO TERRAMAR', cls.coronel, cls.osorno,
            empresa=cls.terramar,
        )

        cls.transportista_1 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.sbh, SN_CRAZONSOCIAL='SPHAGNUM', SN_CRUT='76000001-1',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.transportista_2 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.sbh, SN_CRAZONSOCIAL='POLO SUR', SN_CRUT='76000002-2',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.transportista_inhabilitado = SOCIONEGOCIO.objects.create(
            EP_NID=cls.sbh, SN_CRAZONSOCIAL='INACTIVO', SN_CRUT='76000003-3',
            SN_CTIPO='S', SN_BHABILITADO=False,
        )
        cls.transportista_empresa_1 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.terramar, SN_CRAZONSOCIAL='TERRAMAR TRANS', SN_CRUT='76000004-4',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )

        def tarifa(pk, ruta_obj, transportista, valor, habilitada=True, empresa=None):
            return TARIFA_GLOBAL.objects.create(
                id=pk, EP_NID=empresa or cls.sbh, RUT_NID=ruta_obj,
                SN_NID=transportista, TAR_NVALOR=Decimal(str(valor)),
                TAR_CNOMBRETARIFA=f'Tarifa {pk}', TAR_CTIPOTARIFA='FLETE',
                TAR_CDIVISA='CLP', TAR_BHABILITADO=habilitada,
            )

        cls.tarifa_69 = tarifa(900, cls.ruta_69, cls.transportista_1, 546840)
        cls.tarifa_81 = tarifa(901, cls.ruta_81, cls.transportista_2, 579400)
        cls.tarifa_duplicada = tarifa(902, cls.ruta_69, cls.transportista_1, 600000)
        tarifa(903, cls.ruta_69, cls.transportista_2, 500000, habilitada=False)
        tarifa(904, cls.ruta_deshabilitada, cls.transportista_2, 400000)
        tarifa(905, cls.ruta_81, cls.transportista_inhabilitado, 300000)
        tarifa(906, cls.ruta_73, cls.transportista_2, 200000)
        tarifa(907, cls.ruta_71, cls.transportista_1, 689920)
        tarifa(908, cls.ruta_99, cls.transportista_2, 731450)
        tarifa(909, cls.ruta_calbuco, cls.transportista_1, 100000)
        tarifa(910, cls.ruta_coronel, cls.transportista_1, 150000)
        tarifa(911, cls.ruta_empresa_1, cls.transportista_empresa_1, 1, empresa=cls.terramar)
        cls.tarifa_castro_300 = tarifa(
            912, cls.ruta_72, cls.transportista_1, 300000
        )
        cls.tarifa_castro_100 = tarifa(
            913, cls.ruta_101, cls.transportista_2, 100000
        )
        cls.tarifa_castro_200 = tarifa(
            914, cls.ruta_72, cls.transportista_2, 200000
        )
        tarifa(1080, cls.ruta_81, cls.transportista_1, 26880)
        tarifa(1112, cls.ruta_81, cls.transportista_1, 27015)
        tarifa(1134, cls.ruta_81, cls.transportista_1, 25000)

        cls.conductor_otro_transportista = CONDUCTOR.objects.create(
            EP_NID=cls.terramar, SN_NID=cls.transportista_empresa_1, US_NID=cls.usuario,
            CON_CNOMBRE='Conductor', CON_CAPELLIDO='Global', CON_CRUT='11111111-1',
            CON_BHABILITADO=True,
        )

    @staticmethod
    def direccion(codigo, ciudad='', comuna_sap=''):
        return {
            'cliente_codigo': 'C001', 'direccion_codigo': codigo,
            'tipo_direccion': 'S', 'calle': '', 'ciudad': ciudad,
            'comuna_sap': comuna_sap,
        }

    def test_castro_resuelve_county_antes_que_city(self):
        destino = resolver_destino_despacho_sap(
            self.direccion('DESTINO CASTRO', ciudad='CHILOE', comuna_sap='CASTRO')
        )
        self.assertEqual(destino['comuna_id'], self.castro.id)
        self.assertEqual(destino['comuna_nombre'], 'Castro')

    def test_county_valido_tiene_prioridad_sobre_city(self):
        destino = resolver_destino_despacho_sap(
            self.direccion('DESTINO DESCONOCIDO', ciudad='Osorno', comuna_sap='Castro')
        )
        self.assertEqual(destino['comuna_id'], self.castro.id)

    def test_county_vacio_intenta_address_sin_prefijo(self):
        destino = resolver_destino_despacho_sap(
            self.direccion('  destino   cástro  ', ciudad='CHILOE')
        )
        self.assertEqual(destino['comuna_id'], self.castro.id)

    def test_county_y_address_fallidos_intentan_city(self):
        destino = resolver_destino_despacho_sap(
            self.direccion(
                'DESTINO DESCONOCIDO', ciudad='Osorno', comuna_sap='DESCONOCIDA'
            )
        )
        self.assertEqual(destino['comuna_id'], self.osorno.id)

    def test_osorno_solo_considera_origen_coronel_y_ordena_sin_deduplicar(self):
        destino = resolver_destino_despacho_sap(self.direccion('OSORNO'))
        alternativas = obtener_alternativas_transporte_sbh(destino)
        self.assertEqual([item['tarifa_id'] for item in alternativas], [900, 901, 902])
        self.assertEqual({item['ruta_id'] for item in alternativas}, {69, 81})
        self.assertNotIn(73, {item['ruta_id'] for item in alternativas})

    def test_pargua_resuelve_calbuco_y_restringe_rutas_al_alias(self):
        destino = resolver_destino_despacho_sap(
            self.direccion('PARGUA', ciudad='Osorno', comuna_sap='Osorno')
        )
        self.assertEqual(destino['comuna_id'], self.calbuco.id)
        self.assertEqual(destino['alias_ruta'], 'PARGUA')
        alternativas = obtener_alternativas_transporte_sbh(destino)
        self.assertEqual({item['ruta_id'] for item in alternativas}, {71, 99})
        self.assertNotIn(100, {item['ruta_id'] for item in alternativas})

    def test_coronel_usa_inicio_y_termino_coronel(self):
        destino = resolver_destino_despacho_sap(self.direccion('CORONEL'))
        alternativas = obtener_alternativas_transporte_sbh(destino)
        self.assertEqual([item['ruta_id'] for item in alternativas], [104])

    def test_castro_encuentra_rutas_72_y_101_ordenadas_por_valor(self):
        destino = resolver_destino_despacho_sap(
            self.direccion('DESTINO CASTRO', ciudad='CHILOE', comuna_sap='CASTRO')
        )
        alternativas = obtener_alternativas_transporte_sbh(destino)
        self.assertEqual({item['ruta_id'] for item in alternativas}, {72, 101})
        self.assertEqual(
            [item['tarifa_id'] for item in alternativas], [913, 914, 912]
        )
        self.assertEqual(
            [Decimal(item['tarifa_valor']) for item in alternativas],
            sorted(Decimal(item['tarifa_valor']) for item in alternativas),
        )

    def test_terramar_es_condicion_y_el_destino_sin_ruta_se_explica_para_empresa_2(self):
        COMUNA.objects.create(
            PV_NID=self.coronel.PV_NID, COM_CNOMBRE='Puerto Montt', COM_CCODIGO='PMT',
        )
        direccion = self.direccion('DESPACHO', ciudad='PUERTO MONTT', comuna_sap='PUERTO MONTT')
        request = RequestFactory().get('/api/despacho-sbh/alternativas-transporte/', {
            'cliente_codigo': 'C001', 'direccion_codigo': 'DESPACHO', '_empresa_id': '2',
            'condicion_entrega': 'Terramar', 'bodega': 'SBH',
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, '_usuario_puede_consultar_transporte_despacho_sbh', return_value=True,
        ), patch.object(views, 'consultar_direcciones_despacho_sap', return_value=[direccion]) as sap:
            response = views.API_DESPACHO_SBH_ALTERNATIVAS_TRANSPORTE(request)
        sap.assert_called_once_with('C001', empresa_id=2)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['alternativas'], [])
        self.assertIn('Falta registrar la ruta de Coronel a Puerto Montt', payload['message'])
        self.assertIn('SBH (empresa 2)', payload['message'])

    def test_distingue_ruta_inactiva_y_tarifa_no_disponible(self):
        destino = resolver_destino_despacho_sap(self.direccion('OSORNO'))
        RUTA.objects.filter(pk__in=[self.ruta_69.id, self.ruta_81.id]).update(RUT_BHABILITADO=False)
        self.assertIn('deshabilitada', mensaje_sin_alternativas_sbh(destino))
        RUTA.objects.filter(pk=self.ruta_69.id).update(RUT_BHABILITADO=True)
        TARIFA_GLOBAL.objects.filter(RUT_NID=self.ruta_69).update(TAR_BHABILITADO=False)
        self.assertEqual(obtener_alternativas_transporte_sbh(destino), [])
        self.assertIn('tarifa', mensaje_sin_alternativas_sbh(destino))

    def test_endpoint_castro_devuelve_alternativas_no_vacias(self):
        direccion = self.direccion(
            'DESTINO CASTRO', ciudad='CHILOE', comuna_sap='CASTRO'
        )
        direccion['cliente_codigo'] = 'C96677260'
        request = RequestFactory().get('/api/despacho-sbh/alternativas-transporte/', {
            'cliente_codigo': 'C96677260', 'direccion_codigo': 'DESTINO CASTRO',
        })
        request.user = self.usuario
        with patch('apps.home.views.Verificar_empresa', return_value=2), patch(
            'apps.home.views._usuario_puede_consultar_transporte_despacho_sbh', return_value=True,
        ), patch(
            'apps.home.views.consultar_direcciones_despacho_sap', return_value=[direccion],
        ):
            response = views.API_DESPACHO_SBH_ALTERNATIVAS_TRANSPORTE(request)
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['alternativas'])
        self.assertEqual(
            {item['ruta_id'] for item in payload['alternativas']}, {72, 101}
        )

    def test_excluye_anomalias_inactivos_y_empresa_uno(self):
        destino = resolver_destino_despacho_sap(self.direccion('OSORNO'))
        ids = {item['tarifa_id'] for item in obtener_alternativas_transporte_sbh(destino)}
        self.assertTrue({1080, 1112, 1134, 903, 904, 905, 906, 911}.isdisjoint(ids))

    def test_revalidacion_rechaza_mezcla_tarifa_ruta_transportista(self):
        destino = resolver_destino_despacho_sap(self.direccion('OSORNO'))
        tarifa, error = validar_alternativa_transporte_sbh(
            destino_resuelto=destino,
            transportista_id=self.transportista_1.id,
            ruta_id=self.ruta_81.id,
            tarifa_id=self.tarifa_69.id,
        )
        self.assertIsNone(tarifa)
        self.assertIn('no corresponde', error)

    def test_conductor_habilitado_sigue_independiente_del_transportista(self):
        item = {
            'cliente_codigo': 'C001',
            'direccion_despacho_sap_codigo': 'OSORNO',
            'condicion_entrega': 'Terramar',
            'empresa_transporte_id': str(self.transportista_1.id),
            'ruta_id': str(self.ruta_69.id),
            'tarifa_id': str(self.tarifa_69.id),
            'conductor_id': str(self.conductor_otro_transportista.id),
            'salida_documento': 'FE',
        }
        resolver = lambda cliente, empresa_id=None: [self.direccion('OSORNO')]
        views.validar_transportes_borradores_despacho_sbh(
            [item], self.sbh.id, resolver_direcciones=resolver
        )
        self.assertEqual(item['conductor_id'], str(self.conductor_otro_transportista.id))
        self.assertEqual(item['empresa_transporte_id'], str(self.transportista_1.id))
        self.assertEqual(item['ruta_id'], str(self.ruta_69.id))
        self.assertEqual(item['tarifa_id'], str(self.tarifa_69.id))

    def test_endpoint_no_autoselecciona_y_devuelve_unidades_reales(self):
        request = RequestFactory().get('/api/despacho-sbh/alternativas-transporte/', {
            'cliente_codigo': 'C001', 'direccion_codigo': 'OSORNO',
        })
        request.user = self.usuario
        with patch('apps.home.views.Verificar_empresa', return_value=2), patch(
            'apps.home.views._usuario_puede_consultar_transporte_despacho_sbh', return_value=True,
        ), patch(
            'apps.home.views.consultar_direcciones_despacho_sap',
            return_value=[self.direccion('OSORNO')],
        ):
            response = views.API_DESPACHO_SBH_ALTERNATIVAS_TRANSPORTE(request)
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['tarifa_id'] for item in payload['alternativas']], [900, 901, 902])
        self.assertNotIn('selected', payload)
        self.assertEqual(
            set(payload['alternativas'][0]),
            {
                'transportista_id', 'transportista_nombre', 'transportista_rut',
                'ruta_id', 'ruta_nombre', 'origen', 'destino', 'tarifa_id',
                'tarifa_valor', 'tarifa_moneda',
            },
        )
