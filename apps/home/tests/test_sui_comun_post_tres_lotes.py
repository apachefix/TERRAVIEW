import copy
import json
from django.test import TestCase, SimpleTestCase
from apps.home.tests import test_apertura_lote_registro as fixture
from apps.home.tests import test_muestreo_patio as patio
from apps.home.services import apertura_lote as apertura


class SuiComunPostTresLotesTests(TestCase):
    setUpTestData=classmethod(fixture.AperturaLoteRegistroTests.setUpTestData.__func__)
    crear_citacion=fixture.AperturaLoteRegistroTests.crear_citacion
    request=fixture.AperturaLoteRegistroTests.request

    def setUp(self):
        self.nueva_recepcion()

    def nueva_recepcion(self):
        fixture.AperturaLoteRegistroTests.setUp(self)
        self.truck=patio.MuestreoPatioTests.camion(self,self.citacion)
        from apps.home.models import DATO_OPERACION
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).delete()

    def datos(self,sui):
        d=fixture.AperturaLoteRegistroTests.detalle(self)
        for group in d['grupos']:group['filas']=group['filas'][:1]
        d['sui_comun']=sui
        return {**d,'accion':'guardar'}

    def filas(self,d):return [f for g in d['grupos'] for f in g['filas']]

    def confirmar(self,valor):
        return self.request({'accion':'confirmar_sui','sui_comun':valor})

    def test_2244_y_002244_se_guardan_textuales_en_tres_lotes(self):
        for value in ('2244','002244'):
            self.nueva_recepcion()
            self.assertEqual(self.confirmar(value).status_code,200)
            d=self.datos('MANIPULADO')
            expected=[{k:v for k,v in f.items() if k!='sui_reporte'} for f in self.filas(d)]
            response=self.request(d)
            self.assertEqual(response.status_code,200,response.content)
            saved=apertura.cargar(self.citacion)
            self.assertEqual(saved['sui_comun'],value)
            self.assertEqual([f['sui_reporte'] for f in self.filas(saved)],[value]*3)
            self.assertEqual([{k:v for k,v in f.items() if k!='sui_reporte'} for f in self.filas(saved)],expected)
            self.assertContains(self.request(metodo='get'),'value="'+value+'" readonly')

    def test_no_minimo_ni_longitud_fija_ni_conversion_a_numero(self):
        for value in ('1','A','0000'):
            self.nueva_recepcion()
            self.assertEqual(self.confirmar(value).status_code,200)
            self.assertEqual(self.request(self.datos('OTRO')).status_code,200)
            self.assertEqual(apertura.cargar(self.citacion)['sui_comun'],value)

    def test_limite_tecnico_separa_vacio_y_exceso_sin_truncar(self):
        empty=self.confirmar('')
        self.assertEqual(empty.status_code,400)
        exact='0'*26+'2244'
        self.assertEqual(self.confirmar(exact).status_code,200)
        response=self.confirmar(exact+'9')
        self.assertEqual(response.status_code,400)
        self.assertIn('30 caracteres',json.loads(response.content)['message'])
        self.assertNotEqual(json.loads(empty.content)['message'],json.loads(response.content)['message'])
        self.assertEqual(apertura.estado_sui(self.citacion)['sui_comun'],exact)

    def test_numero_json_se_rechaza_como_tipo_incorrecto_y_no_como_vacio(self):
        response=self.confirmar(2244)
        self.assertEqual(response.status_code,400)
        self.assertIn('texto',json.loads(response.content)['message'])
        self.assertFalse(apertura.estado_sui(self.citacion)['sui_confirmado'])

    def test_campo_unico_precarga_ingreso_y_bloquea_solo_tras_confirmar(self):
        self.truck.CPA_CSUI='2244';self.truck.save(update_fields=['CPA_CSUI'])
        response=self.request(metodo='get')
        self.assertContains(response,'id="sui-comun"',count=1)
        self.assertContains(response,'value="2244" required')
        self.assertFalse(apertura.estado_sui(self.citacion)['sui_confirmado'])
        self.assertEqual(self.confirmar('002244').status_code,200)
        self.assertEqual(self.request(self.datos('OTRO')).status_code,200)
        self.assertEqual([f['sui_reporte'] for f in self.filas(apertura.cargar(self.citacion))],['002244']*3)
        self.truck.refresh_from_db();self.assertEqual(self.truck.CPA_CSUI,'2244')
        self.assertContains(self.request(metodo='get'),'value="002244" readonly')

    def test_sui_omitido_requiere_confirmar_aunque_exista_en_ingreso(self):
        self.truck.CPA_CSUI='002244';self.truck.save(update_fields=['CPA_CSUI'])
        data=self.datos('');data.pop('sui_comun')
        self.assertEqual(self.request(data).status_code,400)
        self.assertEqual(self.confirmar('002244').status_code,200)
        response=self.request(data)
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual([f['sui_reporte'] for f in self.filas(apertura.cargar(self.citacion))],['002244']*3)


class SuiTresLotesPayloadTests(SimpleTestCase):
    def test_tres_lotes_sap_simulados_reciben_2244_o_002244(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from apps.home.models import INGRESO_SAP_SBH
        from apps.home.services import ingreso_sap_sbh as ingreso
        import uuid
        cita=SimpleNamespace(EP_NID_id=2,CI_CTIPO='RECEPCION',CI_CNUMERODOCUMENTO='123',
                             SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'))
        for value in ('2244','002244'):
            filas=[dict(id=str(uuid.uuid4()),sui_reporte='IGNORADO',sernapesca='P'+str(i),cantidad=q,
                        elaboracion='2026-09-01',vencimiento='2027-03-01') for i,q in enumerate(('10','10','2'))]
            detalle=dict(numero_guia='123',unidad='MT',sui_comun=value,grupos=[dict(id=str(uuid.uuid4()),filas=filas)])
            preview={'payload':{'DocumentLines':[dict(ItemCode='800104',Quantity=22,WarehouseCode='TK09',BaseEntry=6878,BaseLine=0)]},'selected_line':{'UoMCode':'MT'}}
            with patch.object(apertura,'requisito',return_value=True),patch.object(apertura,'cargar',return_value=detalle), \
                 patch.object(apertura,'estado_sui',return_value={'sui_comun':value,'sui_confirmado':True}), \
                 patch.object(ingreso.sap,'build_goods_receipt_draft_preview',return_value=preview), \
                 patch.object(ingreso.sap,'load_hana_config',return_value={'CompanyDB':'SBO_TST_SBH_USD'}), \
                 patch.object(ingreso,'codigos_hana',return_value={'ODBN':set(),'OBTN':set()}), \
                 patch.object(ingreso,'codigos_terraview',return_value=set()), \
                 patch.object(INGRESO_SAP_SBH.objects,'exclude',return_value=[]):
                payload=ingreso.construir(cita,codigos_candidatos=['QA-1','QA-2','QA-3'])
            self.assertEqual(payload['DocumentLines'][0]['U_SUI'],value)
            self.assertEqual([b['U_SUI'] for b in payload['DocumentLines'][0]['BatchNumbers']],[value]*3)
            self.assertEqual([b['Quantity'] for b in payload['DocumentLines'][0]['BatchNumbers']],[10,10,2])
