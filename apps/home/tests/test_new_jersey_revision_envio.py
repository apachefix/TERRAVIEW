"""Validación AR → CD: datos sintéticos, sin SAP ni registros operacionales."""
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (CAMION_PATIO, COMUNA, DATO_OPERACION, ETAPA_LOG,
    NOTIFICACION, OPERACION_PLANTA_LOG, PROVINCIA, REGION, RUTA, SOCIONEGOCIO, TARIFA_GLOBAL)
from apps.home.services import apertura_lote_new_jersey as apertura
from apps.home.tests import test_new_jersey_ingreso_unificado as fixture


class RevisionEnvioNewJerseyTests(TestCase):
    setUpTestData = classmethod(fixture.IngresoUnificadoNewJerseyTests.setUpTestData.__func__)
    crear_citacion = fixture.IngresoUnificadoNewJerseyTests.crear_citacion
    sap_get = fixture.IngresoUnificadoNewJerseyTests.sap_get
    sap_post = fixture.IngresoUnificadoNewJerseyTests.sap_post
    datos = fixture.IngresoUnificadoNewJerseyTests.datos

    def etapa_cd(self):
        # La fixture de ingreso se usa aquí en la etapa ANTERIOR de AR.
        ETAPA_LOG.objects.filter(CI_NID=self.citacion, EL_FFECHAFIN=None).update(EL_FFECHAFIN=timezone.now())
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, SC_NID=self.secuencia,
            ET_NID=self.etapas[1], US_INICIO_ID=self.actor, EL_FFECHAINICIO=timezone.now())
        self.citacion.CI_CESTADO = 'EN PROCESO'
        self.citacion.save(update_fields=['CI_CESTADO'])

    def setUp(self):
        fixture.IngresoUnificadoNewJerseyTests.setUp(self)
        saldo = patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6880, 'LineNum': 0, 'ItemCode': '950105', 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': 30, 'unitMsr': 'MT',
        })
        self.consultar_saldo = saldo.start()
        self.addCleanup(saldo.stop)
        self.preparar_ruta()
        self.http = Client()
        self.http.force_login(self.actor)

    def preparar_ruta(self):
        region = REGION.objects.create(RG_CNOMBRE='Región QA', RG_CCODIGO='QA')
        provincia = PROVINCIA.objects.create(RG_NID=region, PV_CNOMBRE='Provincia QA', PV_CCODIGO='QA')
        comuna = COMUNA.objects.create(PV_NID=provincia, COM_CNOMBRE='Comuna QA', COM_CCODIGO='QA')
        transportista = SOCIONEGOCIO.objects.create(EP_NID=self.empresas[2], SN_CCODIGO_SAP='T-QA',
            SN_CRAZONSOCIAL='TRANSPORTISTA QA', SN_CRUT='77061844-4', SN_CTIPO='S', SN_BHABILITADO=True)
        ruta = RUTA.objects.create(EP_NID=self.empresas[2], RG_NID_INICIO=region, PV_NID_INICIO=provincia,
            COM_NID_INICIO=comuna, RG_NID_TERMINO=region, PV_NID_TERMINO=provincia, COM_NID_TERMINO=comuna,
            RUT_NTIEMPOMAXIMOENTREGA=1, RUT_NTIEMPOESTADIAPLANTA=1,
            RUT_CNOMBRE='RUTA QA GUARDADA', RUT_CCODIGO='QA', RUT_BHABILITADO=True)
        tarifa = TARIFA_GLOBAL.objects.create(EP_NID=self.empresas[2], RUT_NID=ruta, SN_NID=transportista,
            US_NID=self.actor, TAR_NVALOR=1, TAR_CNOMBRETARIFA='QA', TAR_CTIPOTARIFA='FLETE',
            TAR_CDIVISA='CLP', TAR_BHABILITADO=True)
        self.citacion.RUT_NID, self.citacion.TAR_NID, self.citacion.SN_NID = ruta, tarifa, transportista
        self.citacion.save()
        self.camion.transporte_a_cargo = 'TERRAMAR'
        self.camion.CPA_CTRANSPORTISTA_DECLARADO = transportista.SN_CRAZONSOCIAL
        self.camion.CPA_CRUT_TRANSPORTISTA = transportista.SN_CRUT
        self.camion.save()
        for codigo, valor in [('AR_RUTA_ID', ruta.pk), ('AR_TARIFA_ID', tarifa.pk),
                              ('AR_RUTA_TRANSPORTISTA', ruta.RUT_CNOMBRE)]:
            views.guardar_dato_operacion_codigo(self.citacion, codigo, str(valor), self.actor,
                etiqueta=codigo, etapa=self.etapas[1])

    def envio(self, contenedor='CONT-QA', peso='20'):
        return self.http.post(reverse('pla_citacion_aprobar_asistente', args=[self.citacion.pk]),
                              {'peso_informado_guia': peso, 'lote_contenedor': contenedor})

    def test_precarga_contenedor_del_detalle_y_patio_sin_usar_grupos(self):
        url = reverse('pla_citacion_revision_asistente', args=[self.citacion.pk])
        self.camion.CPA_CLOTE_CONTENEDOR = ''
        self.camion.save()
        datos = self.http.get(url).json()
        self.assertEqual(datos['campos_validacion']['lote_contenedor'], 'CONT-QA')
        self.assertEqual(datos['datos_edicion_asistente']['lote_contenedor'], 'CONT-QA')
        self.assertTrue(datos['ruta_transportista_guardada'])
        self.assertEqual(datos['apertura_new_jersey']['resumen']['total_mt'], '20')
        self.assertEqual(Decimal(datos['peso_informado_guia']), Decimal('20'))
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = ''
        detalle.save()
        self.camion.CPA_CLOTE_CONTENEDOR = 'PATIO-REAL'
        self.camion.save()
        self.assertEqual(self.http.get(url).json()['campos_validacion']['lote_contenedor'], 'PATIO-REAL')

    def test_con_calidad_sin_contenedor_no_envia_ni_inventa_valor(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = ''
        detalle.save()
        response = self.envio('')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field'], 'lote_contenedor')
        self.assertEqual(response.json()['message'], 'Ingresa el lote o contenedor para enviar a Asistente_C_D')
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])
        self.assertFalse(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
        self.sap_client.post_purchase_delivery_note.assert_not_called()
        detalle.refresh_from_db()
        self.assertEqual(detalle.CDO_CBL_CONTENEDOR, '')
        self.assertEqual(views._lote_contenedor_revision_new_jersey_p1(self.citacion), '')
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO__in=['ING_LOTE_CONTENEDOR', 'AR_LOTE_CONTENEDOR']).exclude(DO_CVALOR='').exists())

    def test_sin_calidad_conserva_envio_con_contenedor_vacio(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD'
        self.secuencia.save()
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = ''
        detalle.save()
        self.comprobar_envio_unico('')
        self.assertEqual(views._lote_contenedor_revision_new_jersey_p1(self.citacion), '')

    def test_contenedor_registrado_se_conserva_con_post_vacio(self):
        self.comprobar_envio_unico('')
        self.assertEqual(views._lote_contenedor_revision_new_jersey_p1(self.citacion), 'CONT-QA')

    def test_contenedor_ingresado_se_guarda(self):
        self.comprobar_envio_unico('CONT-INGRESADO')
        self.citacion.detalle_operacional.refresh_from_db()
        self.assertEqual(views._lote_contenedor_revision_new_jersey_p1(self.citacion), 'CONT-INGRESADO')

    def test_contenedor_de_patio_precarga_y_llega_al_detalle_para_sap(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CBL_CONTENEDOR = ''
        detalle.save()
        self.camion.CPA_CLOTE_CONTENEDOR = 'CONT-PATIO'
        self.camion.save()
        self.comprobar_envio_unico('')
        detalle.refresh_from_db()
        self.assertEqual(detalle.CDO_CBL_CONTENEDOR, 'CONT-PATIO')
        from apps.integrations.sap_b1.sap_recepcion import resolver_datos_ingreso_mercaderia_sbh
        self.assertEqual(resolver_datos_ingreso_mercaderia_sbh(self.citacion)['recepcion']['contenedor'], 'CONT-PATIO')

    def test_sin_apertura_no_envia_con_contenedor_guardado(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA).delete()
        response = self.envio('')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field'], 'apertura_new_jersey')
        self.assertIn('Guarda la apertura', response.json()['message'])
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])

    def test_total_distinto_rechaza_antes_de_guardar_o_avanzar(self):
        response = self.envio(peso='19')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field'], 'apertura_new_jersey')
        self.assertIn('20 MT', response.json()['message'])
        self.assertIn('19 MT', response.json()['message'])
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])

    @override_settings(BODEGA_VIRTUAL_NEW_JERSEY='B_NJ_QA')
    def test_guia_inicial_sobre_saldo_avisa_y_conserva_peso_y_apertura(self):
        self.consultar_saldo.return_value['OpenQty'] = 19
        respuesta = self.envio()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('1000 kg', respuesta.json()['aviso_saldo'])
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

        def leer(path, *args):
            datos = self.sap_get(path, *args)
            if path.startswith('PurchaseOrders('):
                datos['DocumentLines'][0]['RemainingOpenQuantity'] = 19
            return datos

        self.sap_client.get_json.side_effect = leer
        self.http.force_login(self.cd)
        url = reverse('pla_citacion_new_jersey_p1_ingreso_sap', args=[self.citacion.pk])
        for vez in range(2):
            ingreso = self.http.post(url, {
                '_empresa_id': 2, 'almacen': 'SBH', 'estanque': 'TK18', 'documentos_revisados': '1',
            })
            self.assertEqual(ingreso.status_code, 200, ingreso.content)
            if vez == 0:
                self.assertIn('1000 kg', ingreso.json()['aviso_saldo'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()
        self.assertNotIn('Comments', self.posted)
        self.assertEqual(self.posted['Reference2'], str(self.citacion.pk))
        linea = self.posted['DocumentLines'][0]
        self.assertEqual(linea['Quantity'], 20)
        self.assertEqual(sum(lote['Quantity'] for lote in linea['BatchNumbers']), 20)

    def test_envia_una_vez_notifica_cd_sin_ingreso_sap(self):
        self.comprobar_envio_unico('CONT-QA')

    def comprobar_envio_unico(self, contenedor):
        primera = self.envio(contenedor)
        self.assertEqual(primera.status_code, 200, primera.content)
        self.assertEqual(self.envio(contenedor).status_code, 409)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd,
            NOT_CURL__contains=f'citacion={self.citacion.pk}').count(), 1)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.CAMPO_ASIGNACIONES).exists())
        self.sap_client.post_purchase_delivery_note.assert_not_called()
