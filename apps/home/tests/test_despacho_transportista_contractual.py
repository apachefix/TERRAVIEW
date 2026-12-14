"""Validacion de identidad contractual de despacho. Todos los registros son fixtures sintéticos."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.db import transaction
from django.db.migrations.recorder import MigrationRecorder
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION, CITACION,
    CITACION_DESPACHO_DETALLE, COMUNA, DATO_OPERACION, EMPRESA,
    OPERACION_PLANTA_LOG, PROVINCIA, REGION, RUTA, SOCIONEGOCIO,
    SYSLOGGER, TARIFA_GLOBAL,
)
from apps.home.services import camion_patio_modalidad as reglas
from apps.home.services.proforma_mensual import resolver_transporte_mensual
from apps.home.services.proforma_service import evaluar_lote_inicio_proforma
from apps.home.services.proforma_terramar import (
    ProformaTerramarError, _validar_contractual_carpeta,
)
from apps.home.tests.test_iniciar_proforma import IniciarProformaFixtureMixin


class DespachoContractualTests(IniciarProformaFixtureMixin, TestCase):
    def setUp(self):
        self.crear_datos_base()
        self.assertEqual(self.empresa.pk, 1)
        region = REGION.objects.create(RG_CNOMBRE='Región sintética')
        provincia = PROVINCIA.objects.create(RG_NID=region, PV_CNOMBRE='Provincia sintética')
        comuna = COMUNA.objects.create(PV_NID=provincia, COM_CNOMBRE='Comuna sintética')
        self.ruta = RUTA.objects.create(
            EP_NID=self.empresa, RG_NID_INICIO=region, RG_NID_TERMINO=region,
            PV_NID_INICIO=provincia, PV_NID_TERMINO=provincia,
            COM_NID_INICIO=comuna, COM_NID_TERMINO=comuna,
            RUT_CNOMBRE='Ruta sintética', RUT_CCODIGO='QA',
            RUT_NTIEMPOMAXIMOENTREGA=1, RUT_NTIEMPOESTADIAPLANTA=1,
        )
        self.citaciones, self.patios, self.socios = {}, {}, {}
        casos = (
            (7101, 7401, 7301, 7501, 'SINT11', 'TRANSPORTES SINTETICOS ALFA'),
            (7102, 7402, 7302, 7502, 'SINT22', 'TRANSPORTES SINTETICOS BETA'),
            (7103, 7403, 7303, 7503, 'SINT33', 'TRANSPORTES SINTETICOS GAMMA'),
        )
        for numero, patio_id, socio_id, tarifa_id, patente, nombre in casos:
            socio = SOCIONEGOCIO.objects.create(
                id=socio_id, EP_NID=self.empresa, SN_CRAZONSOCIAL=nombre,
                SN_CTIPO='S', SN_BHABILITADO=True,
            )
            tarifa = TARIFA_GLOBAL.objects.create(
                id=tarifa_id, EP_NID=self.empresa, SN_NID=socio, RUT_NID=self.ruta,
                TAR_NVALOR=1000, TAR_CNOMBRETARIFA='Tarifa sintética',
                TAR_CTIPOTARIFA='DESPACHO', TAR_CDIVISA='CLP',
            )
            citacion = CITACION.objects.create(
                id=numero, EP_NID=self.empresa, PL_NID=self.citacion.PL_NID,
                SC_NID=self.citacion.SC_NID, US_NID=self.user,
                PRO_NID=socio, TAR_NID=tarifa, RUT_NID=self.ruta,
                CI_CTIPO='DESPACHO', CI_CESTADO='Despacho Programado',
                CI_NCUPO=numero, CI_FFECHACITACION=timezone.now(),
                CI_FFECHAREGISTRO=timezone.now(), CI_NVALORTARIFA=1000,
            )
            CITACION_DESPACHO_DETALLE.objects.create(
                CI_NID=citacion, EP_NID=self.empresa, US_NID=self.user,
                CDD_CPATENTE=patente, CDD_CEMPRESA_TRANSPORTE=nombre,
            )
            patio = CAMION_PATIO.objects.create(
                id=patio_id, EP_NID=self.empresa, CPA_CPATENTE=patente,
                CPA_CNOMBRE_CONDUCTOR='Conductor sintético', CPA_CRUT_CONDUCTOR='12345678-5',
                CPA_CTRANSPORTISTA_DECLARADO=nombre, transporte_a_cargo='Terramar',
                CPA_CTIPO_DOCUMENTO='GD', US_GUARDIA_ID=self.user,
            )
            CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
                CPA_NID=patio, CI_NID=citacion, PL_NID=citacion.PL_NID,
                EP_NID=self.empresa, US_NID=self.user,
                CPTR_CPATENTE_CONSULTADA=patente, CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH',
                CPTR_BCARGADO_DESDE_PLANIFICACION=True,
            )
            self.citaciones[numero], self.patios[patio_id], self.socios[socio_id] = citacion, patio, socio

    def validar(self, patio=7401, citacion=7101):
        return reglas.exigir_camion_patio_valido(
            self.patios[patio], citacion=self.citaciones[citacion], validar_coherencia=True,
        )

    def asociar(self, patio, citacion, origen='ASOCIACION_MANUAL'):
        return views._asociar_camion_patio_a_citacion(
            camion=self.patios[patio], citacion=self.citaciones[citacion],
            usuario=self.user, empresa=self.empresa, origen=origen,
        )

    def test_mismo_transportista_permita_asociacion_y_conserva_snapshot(self):
        def preparar(citacion, camion, usuario):
            for operacion in ('ING_CAMION', 'AVANZA_AR'):
                SYSLOGGER.objects.create(
                    US_NID=usuario, EP_NID=self.empresa, LOG_COPERACION=operacion,
                    LOG_CADD1=str(citacion.pk),
                )
            return SimpleNamespace()
        with (
            transaction.atomic(),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_copiar_datos_camion_patio_a_citacion', return_value=['dato sintético']),
            patch.object(views, '_preparar_citacion_patio_para_revision_ar', side_effect=preparar),
        ):
            self.asociar(7401, 7101)
        self.patios[7401].refresh_from_db()
        self.assertEqual(self.patios[7401].CI_NID_id, 7101)
        self.assertEqual(self.patios[7401].CPA_CESTADO, 'ASOCIADO_CITACION')
        self.assertEqual(self.patios[7401].CPA_CTRANSPORTISTA_DECLARADO, self.socios[7301].SN_CRAZONSOCIAL)

    def test_cruce_circular_bloqueado_sin_mutar_datos_ni_trazas(self):
        for patio, citacion in ((7403, 7101), (7401, 7102), (7402, 7103)):
            with self.subTest(patio=patio, citacion=citacion):
                with self.assertRaisesMessage(reglas.ModalidadTransporteInvalida, 'Planificado:'):
                    self.asociar(patio, citacion)
                self.patios[patio].refresh_from_db()
                self.assertIsNone(self.patios[patio].CI_NID_id)
                self.assertEqual(self.patios[patio].CPA_CESTADO, 'PENDIENTE_ASOCIACION')
                self.assertNotEqual(self.patios[patio].trazabilidad_planificacion.CI_NID_id, citacion)
        self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='CAMION_PATIO_ASOC').exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID_id__in=self.citaciones).exists())

    def test_sin_tarifa_bloquea_otro_contractual_por_pro_nid(self):
        citacion = self.citaciones[7102]
        citacion.TAR_NID = None
        citacion.save(update_fields=['TAR_NID'])
        with self.assertRaisesMessage(reglas.ModalidadTransporteInvalida, 'TRANSPORTES SINTETICOS BETA'):
            self.validar(7401, 7102)

    def test_sin_tarifa_permite_el_transportista_de_pro_nid(self):
        self.citaciones[7101].TAR_NID = None
        self.assertTrue(self.validar().valido)

    def test_tarifa_de_otro_socio_bloquea_aunque_fisico_coincida_con_pro(self):
        self.citaciones[7101].TAR_NID = self.citaciones[7102].TAR_NID
        with self.assertRaisesMessage(reglas.ModalidadTransporteInvalida, 'tarifa'):
            self.validar()

    def test_asociacion_manual_post_bloquea_el_cruce(self):
        request = RequestFactory().post('/camiones-patio/7401/asociar/', {'citacion_id': 7102})
        request.user = self.user
        with (
            patch.object(views, 'Verificar_empresa', return_value=1),
            patch.object(views, 'usuario_puede_asociar_camion_patio', return_value=True),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
        ):
            respuesta = views.CAMION_PATIO_ASOCIAR(request, 7401)
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('no coincide', respuesta.content.decode())
        self.patios[7401].refresh_from_db()
        self.assertIsNone(self.patios[7401].CI_NID_id)

    def test_asociacion_automatica_bloquea_el_cruce(self):
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            self.asociar(7401, 7102, 'REGISTRO_AUTOMATICO_TERRAMAR')
        self.patios[7401].refresh_from_db()
        self.assertIsNone(self.patios[7401].CI_NID_id)

    def test_reasignacion_a_otro_contractual_preserva_la_relacion_anterior(self):
        patio = self.patios[7401]
        patio.CI_NID = self.citaciones[7101]
        patio.save(update_fields=['CI_NID'])
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            self.asociar(7401, 7102, 'REASIGNACION')
        patio.refresh_from_db()
        self.assertEqual(patio.CI_NID_id, 7101)

    def inyectar_historico_cruzado(self):
        # Se inyecta exclusivamente en SQLite de pruebas, sin usar endpoints.
        CAMION_PATIO.objects.filter(pk=7401).update(
            CI_NID_id=7102, CPA_CESTADO='ASOCIADO_CITACION',
        )

    def test_cierre_bloquea_historico_sin_actualizar_estado(self):
        self.inyectar_historico_cruzado()
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            views._cerrar_ciclo_camion_patio(self.citaciones[7102], timezone.now())
        self.patios[7401].refresh_from_db()
        self.assertEqual(self.patios[7401].CPA_CESTADO, 'ASOCIADO_CITACION')
        self.assertEqual(self.patios[7401].CPA_CTRANSPORTISTA_DECLARADO, self.socios[7301].SN_CRAZONSOCIAL)

    def test_cierre_permite_coincidencia(self):
        CAMION_PATIO.objects.filter(pk=7401).update(CI_NID_id=7101, CPA_CESTADO='ASOCIADO_CITACION')
        views._cerrar_ciclo_camion_patio(self.citaciones[7101], timezone.now())
        self.patios[7401].refresh_from_db()
        self.assertEqual(self.patios[7401].CPA_CESTADO, 'SALIDA_CONFIRMADA')

    def test_normalizacion_de_salida_no_libera_un_historico_cruzado(self):
        self.inyectar_historico_cruzado()
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citaciones[7102], EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID, US_NID=self.user,
            OPL_CPASO=views.PASO_CONFIRMAR_SALIDA, OPL_CESTADO='COMPLETADO',
        )
        self.patios[7401].refresh_from_db()
        self.assertTrue(views._camion_patio_es_ciclo_activo(self.patios[7401]))
        self.patios[7401].refresh_from_db()
        self.assertEqual(self.patios[7401].CPA_CESTADO, 'ASOCIADO_CITACION')

    def test_fallback_historico_solo_desde_socio_de_tarifa(self):
        MigrationRecorder.Migration.objects.create(
            app='home', name='0102_proforma_periodo_mensual_terramar',
            applied=timezone.now() - timedelta(days=1),
        )
        citacion = self.citaciones[7101]
        citacion.PRO_NID = None
        citacion.CI_FFECHAREGISTRO = timezone.now() - timedelta(days=2)
        self.assertEqual(self.validar().transportista_id, 7301)
        citacion.TAR_NID = None
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            self.validar()

    def test_nueva_sin_pro_nid_no_usa_fallback_de_tarifa(self):
        self.citaciones[7101].PRO_NID = None
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            self.validar()

    def test_nombre_ambiguo_no_se_resuelve_con_first(self):
        SOCIONEGOCIO.objects.create(
            EP_NID=self.empresa, SN_CRAZONSOCIAL=self.socios[7301].SN_CRAZONSOCIAL,
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        with self.assertRaisesMessage(reglas.ModalidadTransporteInvalida, 'forma única'):
            self.validar()

    def test_asociacion_no_completa_transportista_fisico_desde_destino(self):
        patio, citacion = self.patios[7401], self.citaciones[7101]
        patio.CPA_CTRANSPORTISTA_DECLARADO = ''
        with patch.object(views, '_payload_citacion_terramar_patio', return_value={
            'empresa_transporte_nombre': self.socios[7301].SN_CRAZONSOCIAL,
        }):
            faltantes = views._datos_faltantes_camion_patio_despacho_terramar(patio, citacion)
        self.assertNotIn('CPA_CTRANSPORTISTA_DECLARADO', faltantes)
        with self.assertRaises(reglas.ModalidadTransporteInvalida):
            self.asociar(7401, 7101)
        self.assertEqual(patio.CPA_CTRANSPORTISTA_DECLARADO, '')

    def test_cliente_no_regresa(self):
        self.patios[7401].transporte_a_cargo = 'CLIENTE'
        self.assertTrue(self.validar(7401, 7102).valido)

    def test_despacho_servicio_conserva_su_excepcion_manual(self):
        self.citaciones[7101].SC_NID.SE_CCODIGO = 'DESPACHO_SERVICIO'
        self.citaciones[7101].PRO_NID = None
        self.citaciones[7101].TAR_NID = None
        self.assertFalse(reglas.es_despacho_contractual_terramar(1, self.citaciones[7101]))
        resultado = reglas.validar_modalidad_transporte(
            modalidad='TERRAMAR', transportista_declarado='Transportista externo',
            empresa_id=1, citacion=self.citaciones[7101], validar_coherencia=True,
            permitir_transportista_manual=True,
        )
        self.assertTrue(resultado.valido)

    def test_recepcion_no_cambia_su_regla_sin_tarifa(self):
        citacion = self.citaciones[7102]
        citacion.CI_CTIPO, citacion.TAR_NID = 'RECEPCION', None
        self.assertTrue(self.validar(7401, 7102).valido)

    def test_sbh_no_cambia_su_regla_sin_tarifa(self):
        empresa = EMPRESA.objects.create(id=2, EP_CRAZONSOCIAL='SBH sintética')
        SOCIONEGOCIO.objects.create(
            EP_NID=empresa, SN_CTIPO='S', SN_BHABILITADO=True,
            SN_CRAZONSOCIAL=self.socios[7301].SN_CRAZONSOCIAL,
        )
        self.patios[7401].EP_NID = empresa
        citacion = self.citaciones[7102]
        citacion.EP_NID, citacion.TAR_NID = empresa, None
        self.assertTrue(self.validar(7401, 7102).valido)

    def test_proforma_rechaza_historico_cruzado_y_no_toma_nombre_fisico(self):
        self.inyectar_historico_cruzado()
        citacion = self.citaciones[7102]
        citacion.CI_CESTADO = 'TERMINADO'
        resultado = evaluar_lote_inicio_proforma([citacion], self.user, 1, self.socios[7301].SN_CRAZONSOCIAL)
        self.assertFalse(resultado['ok'])
        self.assertEqual(resultado['codigo'], 'TRANSPORTISTA_NO_COINCIDE_PROVEEDOR')

    def test_proforma_resuelve_pro_nid_y_valida_tarifa(self):
        citacion = self.citaciones[7101]
        resultado = resolver_transporte_mensual(
            citaciones=[citacion], empresa_id=1,
            transportista_esperado=self.socios[7301].SN_CRAZONSOCIAL,
        )
        self.assertTrue(resultado['ok'])
        self.assertEqual(resultado['fuentes'][7101], 'CITACION.PRO_NID')
        citacion.TAR_NID = self.citaciones[7102].TAR_NID
        resultado = resolver_transporte_mensual(
            citaciones=[citacion], empresa_id=1,
            transportista_esperado=self.socios[7301].SN_CRAZONSOCIAL,
        )
        self.assertFalse(resultado['ok'])
        self.assertEqual(resultado['codigo'], 'TRANSPORTISTA_NO_COINCIDE_TARIFA')

    def test_carpeta_proforma_rechaza_socio_de_tarifa_contradictorio(self):
        citacion = self.citaciones[7101]
        citacion.TAR_NID = self.citaciones[7102].TAR_NID
        with self.assertRaises(ProformaTerramarError):
            _validar_contractual_carpeta(SimpleNamespace(SN_NID_id=7301), citacion)
