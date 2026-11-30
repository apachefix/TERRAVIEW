from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.home.general_postgres import (
    get_citacion_item_code, get_list_citaciones_terminadas_proforma,
)
from apps.home.models import (
    CITACION_DESPACHO_DETALLE, CITACION_DOCUMENTO, CITACION_EXTRA, CITACION_PROFORMA, EMPRESA, EXTRA,
    EXTRA_PROFORMA, PARAMETRO, PERFIL, PERMISO, PROFORMA, SOCIONEGOCIO,
    SYSLOGGER, VISTA,
)
from apps.home.services.proforma_terramar import (
    ProformaTerramarError, agregar_extra, aprobar_borrador,
    borrar_carpeta_borrador, contexto_detalle_proforma, contexto_pdf_proforma,
    descartar_citacion_borrador, firma_borrado_carpeta,
)
from apps.home.services.proforma_service import (
    PERMISO_BORRAR_PROFORMA, evaluar_inicio_proforma,
)
from apps.home.tests.test_iniciar_proforma import IniciarProformaFixtureMixin


class ProformaTerramarFase4Tests(IniciarProformaFixtureMixin, TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.crear_datos_base()
        self.assertEqual(self.empresa.pk, 1)
        PERFIL.objects.filter(pk=self.perfil.pk).update(
            PR_CCODIGO='CONTROL_FLOTA', PR_CNOMBRE='Control Flota'
        )
        self.transporte = SOCIONEGOCIO.objects.create(
            EP_NID=self.empresa, SN_CRAZONSOCIAL='TRANSPORTE FASE 4',
            SN_CRUT='77.061.844-4', SN_CCODIGO_SAP='P77061844',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        self.citacion.CI_FFECHACITACION = timezone.make_aware(
            timezone.datetime(2026, 8, 10, 12, 0)
        )
        self.citacion.CI_CTIPO = 'RECEPCION'
        self.citacion.CI_CTIPO_FLETE = 'Flete nacional por costear'
        self.citacion.PRO_NID = self.transporte
        self.citacion.CI_NVALORTARIFA = Decimal('100000')
        self.citacion.save(update_fields=[
            'CI_FFECHACITACION', 'CI_CTIPO', 'CI_CTIPO_FLETE', 'PRO_NID', 'CI_NVALORTARIFA'
        ])
        PARAMETRO.objects.create(
            PM_CGRUPO='TIPO_FLETE', PM_CCODIGO='FLT001',
            PM_CDESCRIPCION='Flete nacional por costear',
            PM_CVALOR1='FLT001', PM_CVALOR2='10103005', PM_NVALOR1=1,
        )
        self.flete = self._documento('RECEPCION')
        CITACION_PROFORMA.objects.create(
            EP_NID=self.empresa, PRO_NID=self.flete, CI_NID=self.citacion,
            CIP_NSUBTOTAL=Decimal('100000'), CIP_BREGLA_MENSUAL=True,
        )
        self.extra = EXTRA.objects.create(
            EP_NID=self.empresa, US_NID=self.user, EXT_CNOMBRE='REDESTINACION',
            EXT_BHABILITADO=True, EXT_BINGRESO=True,
            EXT_CTIPO_CITACION='RECEPCION', EXT_NVALORBASE=Decimal('250000'),
            EXT_BPERMITECANTIDAD=False, EXT_BPERMITEEDITARVALOR=True,
            EXT_CCUENTASAP='50102020',
        )
        vista_borrar = VISTA.objects.create(
            US_NID=self.user, VI_CCODIGO=PERMISO_BORRAR_PROFORMA,
            VI_CNOMBRE='Borrar borrador', VI_BHABILITADO=True,
        )
        PERMISO.objects.create(
            US_NID=self.user, PR_NID=self.perfil,
            VI_NID=vista_borrar, PE_BHABILITADO=True,
        )
        self.client.force_login(self.user)
        session = self.client.session
        session['empresa_id'] = self.empresa.pk
        session.save()

    def _documento(self, tipo, estado='CREADO', borrador=True):
        return PROFORMA.objects.create(
            EP_NID=self.empresa, US_NID=self.user, SN_NID=self.transporte,
            PRO_CESTADO=estado, PRO_BBORRADOR=borrador, PRO_CTIPO=tipo,
            PRO_BSINEXTRAS=tipo in {'RECEPCION', 'DESPACHO'},
            PRO_BSOLOEXTRAS=tipo.endswith(' EXTRAS'),
            PRO_FPERIODO_INICIO=date(2026, 8, 1),
            PRO_FPERIODO_FIN=date(2026, 8, 31),
            PRO_NSUBTOTAL=Decimal('100000') if tipo == 'RECEPCION' else Decimal('0'),
            PRO_NIVA=Decimal('19000') if tipo == 'RECEPCION' else Decimal('0'),
            PRO_NTOTAL=Decimal('119000') if tipo == 'RECEPCION' else Decimal('0'),
            PRO_NINGRESO=Decimal('0'), PRO_NDESCUENTO=Decimal('0'),
        )

    def test_detalle_proforma_despacho_usa_guia_estructurada(self):
        self.citacion.CI_CTIPO = 'DESPACHO'
        self.citacion.CI_CNUMERODOCUMENTO = 'GUIA-LEGACY'
        self.citacion.save(update_fields=['CI_CTIPO', 'CI_CNUMERODOCUMENTO'])
        self.flete.PRO_CTIPO = 'DESPACHO'
        self.flete.save(update_fields=['PRO_CTIPO'])
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=self.citacion,
            EP_NID=self.empresa,
            US_NID=self.user,
            CDD_CGUIA='41062',
        )

        contexto = contexto_detalle_proforma(self.flete)

        self.assertEqual(contexto['filas'][0]['guia'], '41062')

    def test_descartar_citacion_recalcula_flete_extras_y_conserva_operacion(self):
        self.citacion.CI_BCONFORME = True
        self.citacion.save(update_fields=['CI_BCONFORME'])
        proveedor_id = self.citacion.PRO_NID_id
        snapshot = self._agregar()
        extras = snapshot.PRO_NID
        citacion_extra_id = snapshot.CIE_NID_id

        resultado = descartar_citacion_borrador(
            user=self.user,
            proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk,
        )

        self.flete.refresh_from_db()
        extras.refresh_from_db()
        self.citacion.refresh_from_db()
        self.assertEqual(resultado['extras_retirados'], 1)
        self.assertFalse(CITACION_PROFORMA.objects.filter(
            PRO_NID=self.flete, CI_NID=self.citacion,
        ).exists())
        vacia = self.client.get(reverse('proforma_terramar_detalle', args=[self.flete.pk]))
        self.assertContains(vacia, 'Esta Proforma no contiene citaciones.')
        self.assertFalse(EXTRA_PROFORMA.objects.filter(
            PRO_NID=extras, CIE_NID_id=citacion_extra_id,
        ).exists())
        self.assertTrue(CITACION_EXTRA.objects.filter(pk=citacion_extra_id).exists())
        self.assertTrue(self.citacion.CI_BHABILITADO)
        self.assertEqual(self.citacion.CI_CESTADO, 'TERMINADO')
        self.assertFalse(self.citacion.CI_BCONFORME)
        self.assertEqual(self.citacion.PRO_NID_id, proveedor_id)
        for documento in (self.flete, extras):
            self.assertEqual(documento.PRO_NSUBTOTAL, Decimal('0'))
            self.assertEqual(documento.PRO_NIVA, Decimal('0'))
            self.assertEqual(documento.PRO_NTOTAL, Decimal('0'))
        self.assertTrue(PROFORMA.objects.filter(pk=self.flete.pk).exists())
        self.assertTrue(PROFORMA.objects.filter(pk=extras.pk).exists())
        auditoria = SYSLOGGER.objects.get(LOG_COPERACION='DESCARTAR_CIT_PROFORMA')
        self.assertEqual(auditoria.LOG_CADD1, f'Proforma: {self.flete.pk}')
        self.assertEqual(auditoria.LOG_CADD2, f'Citacion: {self.citacion.pk}')
        self.assertIn('DESCARTAR_CITACION_PROFORMA', auditoria.LOG_CDESCRIPCION)

    def test_descartar_devuelve_citacion_al_selector_terminadas(self):
        self.camion.CPA_CTRANSPORTISTA_DECLARADO = self.transporte.SN_CRAZONSOCIAL
        self.camion.save(update_fields=['CPA_CTRANSPORTISTA_DECLARADO'])
        descartar_citacion_borrador(
            user=self.user,
            proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk,
        )

        filas = get_list_citaciones_terminadas_proforma(
            None, None, self.citacion.CI_CTIPO, self.empresa.pk,
        )

        self.assertIn(self.citacion.pk, [fila[0] for fila in filas])

    def test_descartar_rechaza_estado_aprobado_y_no_muestra_boton(self):
        self.flete.PRO_CESTADO = 'APROBADO'
        self.flete.save(update_fields=['PRO_CESTADO'])

        pantalla = self.client.get(reverse('proforma_terramar_detalle', args=[self.flete.pk]))

        self.assertNotContains(pantalla, 'form-descartar-citacion-proforma')
        respuesta = self.client.post(reverse(
            'proforma_terramar_descartar_citacion',
            args=[self.flete.pk, self.citacion.pk],
        ))
        self.assertEqual(respuesta.status_code, 409)
        with self.assertRaisesMessage(ProformaTerramarError, 'preparación'):
            descartar_citacion_borrador(
                user=self.user,
                proforma_id=self.flete.pk,
                citacion_id=self.citacion.pk,
            )
        self.assertTrue(CITACION_PROFORMA.objects.filter(
            PRO_NID=self.flete, CI_NID=self.citacion,
        ).exists())

    def test_descartar_boton_confirmacion_y_endpoint_post(self):
        pantalla = self.client.get(reverse('proforma_terramar_detalle', args=[self.flete.pk]))
        self.assertContains(pantalla, 'form-descartar-citacion-proforma')
        self.assertContains(pantalla, 'Sí, descartar')
        self.assertContains(pantalla, 'Esta acción no elimina la citación operacional.')
        ruta = reverse(
            'proforma_terramar_descartar_citacion',
            args=[self.flete.pk, self.citacion.pk],
        )
        self.assertEqual(self.client.get(ruta).status_code, 405)

        respuesta = self.client.post(ruta)

        self.assertRedirects(
            respuesta,
            reverse('proforma_terramar_detalle', args=[self.flete.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(CITACION_PROFORMA.objects.filter(
            PRO_NID=self.flete, CI_NID=self.citacion,
        ).exists())

    def test_descartar_hace_rollback_si_extras_no_son_editables(self):
        snapshot = self._agregar()
        extras = snapshot.PRO_NID
        extras.PRO_CESTADO = 'APROBADO'
        extras.save(update_fields=['PRO_CESTADO'])

        with self.assertRaisesMessage(ProformaTerramarError, 'Extras'):
            descartar_citacion_borrador(
                user=self.user,
                proforma_id=self.flete.pk,
                citacion_id=self.citacion.pk,
            )

        self.assertTrue(CITACION_PROFORMA.objects.filter(
            PRO_NID=self.flete, CI_NID=self.citacion,
        ).exists())
        self.assertTrue(EXTRA_PROFORMA.objects.filter(pk=snapshot.pk).exists())
        self.flete.refresh_from_db()
        self.assertEqual(self.flete.PRO_NSUBTOTAL, Decimal('100000'))

    def test_descartar_no_afecta_proforma_de_otra_carpeta(self):
        snapshot = self._agregar()
        otra = PROFORMA.objects.create(
            EP_NID=self.empresa,
            US_NID=self.user,
            SN_NID=self.transporte,
            PRO_CESTADO='CREADO',
            PRO_BBORRADOR=True,
            PRO_CTIPO='RECEPCION EXTRAS',
            PRO_FPERIODO_INICIO=date(2026, 9, 1),
            PRO_FPERIODO_FIN=date(2026, 9, 30),
            PRO_NSUBTOTAL=Decimal('250000'),
            PRO_NIVA=Decimal('47500'),
            PRO_NTOTAL=Decimal('297500'),
            PRO_NINGRESO=Decimal('250000'),
            PRO_NDESCUENTO=Decimal('0'),
            PRO_FFECHAEMISION=timezone.now(),
        )
        snapshot_otra = EXTRA_PROFORMA.objects.create(
            EP_NID=self.empresa,
            PRO_NID=otra,
            CIE_NID=snapshot.CIE_NID,
            EPR_NVALOR=snapshot.EPR_NVALOR,
            EPR_BINGRESO=snapshot.EPR_BINGRESO,
            EPR_BHABILITADO=True,
        )

        descartar_citacion_borrador(
            user=self.user,
            proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk,
        )

        otra.refresh_from_db()
        self.assertTrue(EXTRA_PROFORMA.objects.filter(pk=snapshot_otra.pk).exists())
        self.assertEqual(otra.PRO_NSUBTOTAL, Decimal('250000'))
        self.assertEqual(otra.PRO_NTOTAL, Decimal('297500'))

    def test_descartar_conserva_otra_asociacion_y_bandera_de_citacion(self):
        otra = self._documento('RECEPCION', estado='APROBADO')
        otra_asociacion = CITACION_PROFORMA.objects.create(
            EP_NID=self.empresa,
            PRO_NID=otra,
            CI_NID=self.citacion,
            CIP_NSUBTOTAL=Decimal('100000'),
            CIP_BREGLA_MENSUAL=False,
        )
        self.citacion.CI_BCONFORME = True
        self.citacion.save(update_fields=['CI_BCONFORME'])

        resultado = descartar_citacion_borrador(
            user=self.user,
            proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk,
        )

        self.citacion.refresh_from_db()
        self.assertTrue(resultado['conserva_otra_proforma'])
        self.assertTrue(CITACION_PROFORMA.objects.filter(pk=otra_asociacion.pk).exists())
        self.assertTrue(self.citacion.CI_BCONFORME)

    def test_pdf_flete_y_extras_comparten_guia_y_regeneran_composicion(self):
        self.citacion.CI_CTIPO = 'DESPACHO'
        self.citacion.CI_CNUMERODOCUMENTO = 'GUIA-LEGACY'
        self.citacion.save(update_fields=['CI_CTIPO', 'CI_CNUMERODOCUMENTO'])
        self.flete.PRO_CTIPO = 'DESPACHO'
        self.flete.save(update_fields=['PRO_CTIPO'])
        self.extra.EXT_CTIPO_CITACION = 'DESPACHO'
        self.extra.save(update_fields=['EXT_CTIPO_CITACION'])
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=self.citacion,
            EP_NID=self.empresa,
            US_NID=self.user,
            CDD_CGUIA='40962',
        )
        extras = self._agregar().PRO_NID

        html_flete = render_to_string(
            'home/PROFORMA/proforma_terramar_borrador_pdf.html',
            contexto_pdf_proforma(self.flete),
        )
        html_extras = render_to_string(
            'home/PROFORMA/proforma_terramar_borrador_pdf.html',
            contexto_pdf_proforma(extras),
        )
        self.assertIn('Guía/documento', html_flete)
        self.assertIn('40962', html_flete)
        self.assertIn(f'Citación #{self.citacion.pk}', html_extras)
        self.assertIn('Guía 40962', html_extras)

        descartar_citacion_borrador(
            user=self.user,
            proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk,
        )
        self.flete.refresh_from_db()
        extras.refresh_from_db()
        html_flete_regenerado = render_to_string(
            'home/PROFORMA/proforma_terramar_borrador_pdf.html',
            contexto_pdf_proforma(self.flete),
        )
        html_extras_regenerado = render_to_string(
            'home/PROFORMA/proforma_terramar_borrador_pdf.html',
            contexto_pdf_proforma(extras),
        )
        self.assertNotIn(f'Citación #{self.citacion.pk}', html_flete_regenerado)
        self.assertNotIn(f'Citación #{self.citacion.pk}', html_extras_regenerado)

    def test_pdf_historico_sin_guia_estructurada_conserva_fallback(self):
        self.citacion.CI_CTIPO = 'DESPACHO'
        self.citacion.CI_CNUMERODOCUMENTO = 'GUIA-HISTORICA'
        self.citacion.save(update_fields=['CI_CTIPO', 'CI_CNUMERODOCUMENTO'])
        self.flete.PRO_CTIPO = 'DESPACHO'
        self.flete.save(update_fields=['PRO_CTIPO'])
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=self.citacion,
            EP_NID=self.empresa,
            US_NID=self.user,
            CDD_CGUIA=None,
        )

        contexto = contexto_pdf_proforma(self.flete)

        self.assertEqual(contexto['citaciones'][0]['guia'], 'GUIA-HISTORICA')

    def _agregar(self):
        return agregar_extra(
            user=self.user, proforma_id=self.flete.pk,
            citacion_id=self.citacion.pk, extra_id=self.extra.pk,
            cantidad='1', valor_unitario='250000', editar_valor=True,
        )

    def test_a_flete_y_extra_quedan_en_documentos_independientes(self):
        snapshot = self._agregar()
        self.flete.refresh_from_db()
        extras = snapshot.PRO_NID
        extras.refresh_from_db()
        self.assertEqual(self.flete.PRO_NSUBTOTAL, Decimal('100000'))
        self.assertFalse(EXTRA_PROFORMA.objects.filter(PRO_NID=self.flete).exists())
        self.assertEqual(extras.PRO_CTIPO, 'RECEPCION EXTRAS')
        self.assertEqual(extras.PRO_NSUBTOTAL, Decimal('250000'))
        self.assertEqual(extras.PRO_NTOTAL, Decimal('297500'))

    def test_b_proforma_extras_no_crea_snapshot_de_flete(self):
        documento = self._agregar().PRO_NID
        self.assertFalse(CITACION_PROFORMA.objects.filter(PRO_NID=documento).exists())
        self.assertEqual(EXTRA_PROFORMA.objects.filter(PRO_NID=documento).count(), 1)

    def test_c_aprobar_flete_no_cierra_extras(self):
        extras = self._agregar().PRO_NID
        aprobar_borrador(user=self.user, proforma_id=self.flete.pk)
        self.flete.refresh_from_db(); extras.refresh_from_db()
        self.assertEqual(self.flete.PRO_CESTADO, 'APROBADO')
        self.assertEqual(extras.PRO_CESTADO, 'CREADO')

    def test_cuentas_terramar_separan_operacion_de_plano_cortina_y_precio(self):
        PARAMETRO.objects.create(
            PM_CGRUPO='TIPO_FLETE', PM_CCODIGO='FLT002',
            PM_CDESCRIPCION=' Flete Nacional ',
            PM_CVALOR1='FLT002', PM_CVALOR2='50102001', PM_NVALOR1=1,
        )
        self.assertEqual(
            get_citacion_item_code(' FLETE NACIONAL POR COSTEAR ', 1),
            ('FLT001', '10103005'),
        )
        self.assertEqual(
            get_citacion_item_code('FLETE NACIONAL', 1),
            ('FLT002', '50102001'),
        )
        self.flete.PRO_CTIPO = 'DESPACHO'
        self.flete.save(update_fields=['PRO_CTIPO'])
        linea = CITACION_PROFORMA.objects.get(PRO_NID=self.flete)
        for tipo_flete, precio in (
            ('Plano', Decimal('150000')),
            ('Cortina', Decimal('180000')),
        ):
            with self.subTest(tipo_flete=tipo_flete):
                self.citacion.CI_CTIPO = 'DESPACHO'
                self.citacion.CI_CTIPO_FLETE = tipo_flete
                self.citacion.CI_NVALORTARIFA = precio
                self.citacion.save(update_fields=[
                    'CI_CTIPO', 'CI_CTIPO_FLETE', 'CI_NVALORTARIFA',
                ])
                linea.CIP_NSUBTOTAL = precio
                linea.save(update_fields=['CIP_NSUBTOTAL'])
                self.assertEqual(linea.GET_ITEM_CODE(), ('FLT002', '50102001'))
                self.assertEqual(linea.CIP_NSUBTOTAL, precio)
                self.citacion.refresh_from_db()
                self.assertEqual(self.citacion.CI_CTIPO_FLETE, tipo_flete)
                self.assertEqual(self.citacion.CI_NVALORTARIFA, precio)

        self.citacion.CI_CTIPO = 'RECEPCION'
        self.citacion.CI_CTIPO_FLETE = None
        self.citacion.save(update_fields=['CI_CTIPO', 'CI_CTIPO_FLETE'])
        self.assertEqual(linea.GET_ITEM_CODE(), ('FLT001', '10103005'))

        PARAMETRO.objects.create(
            PM_CGRUPO='TIPO_FLETE', PM_CCODIGO='SBH001',
            PM_CDESCRIPCION='Flete con contrato',
            PM_CVALOR1='SBH001', PM_CVALOR2='50102040', PM_NVALOR1=2,
        )
        self.assertEqual(
            get_citacion_item_code('Flete con contrato', 2, 'DESPACHO'),
            ('SBH001', '50102040'),
        )
        self.assertEqual(get_citacion_item_code('Flete con contrato', 1), (None, None))

    def test_aprobacion_rechaza_parametro_o_codigo_sap_faltante(self):
        parametro = PARAMETRO.objects.get(PM_CCODIGO='FLT001')
        parametro.delete()
        with self.assertRaisesRegex(ProformaTerramarError, 'parámetro TIPO_FLETE'):
            aprobar_borrador(user=self.user, proforma_id=self.flete.pk)
        PARAMETRO.objects.create(
            PM_CGRUPO='TIPO_FLETE', PM_CCODIGO='FLT001',
            PM_CDESCRIPCION='Flete nacional por costear',
            PM_CVALOR1='FLT001', PM_CVALOR2='10103005', PM_NVALOR1=1,
        )
        self.transporte.SN_CCODIGO_SAP = ''
        self.transporte.save(update_fields=['SN_CCODIGO_SAP'])
        with self.assertRaisesRegex(ProformaTerramarError, 'código SAP'):
            aprobar_borrador(user=self.user, proforma_id=self.flete.pk)
        self.flete.refresh_from_db()
        self.assertEqual(self.flete.PRO_CESTADO, 'CREADO')

    def test_recepcion_sin_tipo_flete_operacional_aprueba_por_tipo_operacion(self):
        self.citacion.CI_CTIPO_FLETE = None
        self.citacion.save(update_fields=['CI_CTIPO_FLETE'])

        aprobar_borrador(user=self.user, proforma_id=self.flete.pk)

        self.flete.refresh_from_db()
        self.assertEqual(self.flete.PRO_CESTADO, 'APROBADO')
        self.assertEqual(
            CITACION_PROFORMA.objects.get(PRO_NID=self.flete).GET_ITEM_CODE(),
            ('FLT001', '10103005'),
        )

    def test_autorizacion_rechaza_cuenta_invalida_antes_de_crear_oc(self):
        self.flete.PRO_CESTADO = 'APROBADO'
        self.flete.save(update_fields=['PRO_CESTADO'])
        self.user.is_superuser = True
        self.user.save(update_fields=['is_superuser'])
        PARAMETRO.objects.filter(PM_CCODIGO='FLT001').update(PM_CVALOR2='')
        with patch('apps.home.views.CREAR_OC') as crear_oc:
            respuesta = self.client.post(reverse('proforma_autorizar_ajax', args=[self.flete.pk]))
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('cuenta contable SAP', respuesta.json()['error'])
        crear_oc.assert_not_called()

    def test_aprobacion_rechaza_snapshot_de_flete_no_positivo(self):
        CITACION_PROFORMA.objects.filter(PRO_NID=self.flete).update(CIP_NSUBTOTAL=Decimal('0'))
        self.flete.PRO_NSUBTOTAL = Decimal('0')
        self.flete.PRO_NIVA = Decimal('0')
        self.flete.PRO_NTOTAL = Decimal('0')
        self.flete.save(update_fields=['PRO_NSUBTOTAL', 'PRO_NIVA', 'PRO_NTOTAL'])
        with self.assertRaisesRegex(ProformaTerramarError, 'subtotal de flete no positivo'):
            aprobar_borrador(user=self.user, proforma_id=self.flete.pk)

    def test_extras_conservan_cuenta_propia_en_snapshot(self):
        casos = (
            ('SOBRESTADIA', '50102014'),
            ('RETORNO VACIO', '50102013'),
            ('REDESTINACION', '50102020'),
        )
        for nombre, cuenta in casos:
            with self.subTest(nombre=nombre):
                extra = self.extra
                if nombre != 'REDESTINACION':
                    extra = EXTRA.objects.create(
                        EP_NID=self.empresa, US_NID=self.user,
                        EXT_CNOMBRE=nombre, EXT_BHABILITADO=True,
                        EXT_BINGRESO=True, EXT_CTIPO_CITACION='RECEPCION',
                        EXT_NVALORBASE=Decimal('1000'),
                        EXT_BPERMITECANTIDAD=False,
                        EXT_BPERMITEEDITARVALOR=True,
                        EXT_CCUENTASAP=cuenta,
                    )
                snapshot = agregar_extra(
                    user=self.user, proforma_id=self.flete.pk,
                    citacion_id=self.citacion.pk, extra_id=extra.pk,
                    cantidad='1', valor_unitario='1000', editar_valor=True,
                )
                self.assertEqual(snapshot.CIE_NID.EXT_NID.EXT_CCUENTASAP, cuenta)

    def test_d_aprobar_extras_no_cierra_flete(self):
        extras = self._agregar().PRO_NID
        aprobar_borrador(user=self.user, proforma_id=extras.pk)
        self.flete.refresh_from_db(); extras.refresh_from_db()
        self.assertEqual(extras.PRO_CESTADO, 'APROBADO')
        self.assertEqual(self.flete.PRO_CESTADO, 'CREADO')

    def test_e_historico_y_nuevo_borrador_de_misma_categoria_coexisten(self):
        self.flete.PRO_CESTADO = 'AUTORIZADO'; self.flete.PRO_BBORRADOR = False
        self.flete.save(update_fields=['PRO_CESTADO', 'PRO_BBORRADOR'])
        nuevo = self._documento('RECEPCION')
        self.assertNotEqual(nuevo.pk, self.flete.pk)
        self.assertEqual(PROFORMA.objects.filter(PRO_CTIPO='RECEPCION').count(), 2)

    def test_f_extra_nuevo_despues_de_autorizado_abre_otro_borrador(self):
        anterior = self._agregar().PRO_NID
        anterior.PRO_CESTADO = 'AUTORIZADO'; anterior.PRO_BBORRADOR = False
        anterior.save(update_fields=['PRO_CESTADO', 'PRO_BBORRADOR'])
        nuevo = self._agregar().PRO_NID
        self.assertNotEqual(nuevo.pk, anterior.pk)
        self.assertEqual(anterior.extra_proforma_set.count(), 1)
        self.assertEqual(nuevo.extra_proforma_set.count(), 1)

    def test_g_contextos_pdf_no_mezclan_categorias(self):
        extras = self._agregar().PRO_NID
        pdf_flete = contexto_pdf_proforma(self.flete)
        pdf_extras = contexto_pdf_proforma(extras)
        self.assertEqual(pdf_flete['extras'], [])
        self.assertEqual(pdf_flete['totales_pdf']['extras_ingreso'], 0)
        self.assertEqual(pdf_extras['subtotal_transporte'], 0)
        self.assertFalse(any(fila['asociacion'] for fila in pdf_extras['citaciones']))

    def test_h_lista_e_historico_filtran_categoria(self):
        extras = self._agregar().PRO_NID
        lista = self.client.get(reverse('prof_listall'), {'_empresa_id': 1, 'categoria': 'EXTRAS'})
        self.assertSetEqual({p.pk for p in lista.context['object_list']}, {extras.pk})
        extras.PRO_CESTADO = 'APROBADO'; extras.save(update_fields=['PRO_CESTADO'])
        lista = self.client.get(reverse('prof_listall'), {'_empresa_id': 1, 'categoria': 'EXTRAS'})
        self.assertSetEqual({p.pk for p in lista.context['object_list']}, {extras.pk})
        historico = self.client.get(reverse('proforma_historico'), {'_empresa_id': 1, 'categoria': 'EXTRAS'})
        self.assertSetEqual({p.pk for p in historico.context['object_list']}, set())
        extras.PRO_CESTADO = 'AUTORIZADO'
        extras.PRO_BBORRADOR = False
        extras.PRO_DOC_ENTRY = 9100
        extras.PRO_DOC_NUM = '9200'
        extras.save(update_fields=['PRO_CESTADO', 'PRO_BBORRADOR', 'PRO_DOC_ENTRY', 'PRO_DOC_NUM'])
        historico = self.client.get(reverse('proforma_historico'), {'_empresa_id': 1, 'categoria': 'EXTRAS'})
        self.assertSetEqual({p.pk for p in historico.context['object_list']}, {extras.pk})

    def test_lista_vigente_inicia_en_recepcion_y_pestanas_separan_operaciones(self):
        recepcion_extra = self._documento('RECEPCION EXTRAS')
        despacho = self._documento('DESPACHO')
        despacho_extra = self._documento('DESPACHO EXTRAS')
        ruta = reverse('prof_listall')

        inicial = self.client.get(ruta, {'_empresa_id': 1})
        recepcion = self.client.get(ruta, {'tipo': 'RECEPCION', '_empresa_id': 1})
        salida = self.client.get(ruta, {'tipo': 'DESPACHO', '_empresa_id': 1})

        for respuesta in (inicial, recepcion, salida):
            self.assertEqual(respuesta.status_code, 200)
            self.assertTemplateUsed(respuesta, 'home/PROFORMA/proforma_mensual_listall.html')
        self.assertSetEqual(
            {p.pk for p in inicial.context['object_list']},
            {self.flete.pk, recepcion_extra.pk},
        )
        self.assertSetEqual(
            {p.pk for p in recepcion.context['object_list']},
            {self.flete.pk, recepcion_extra.pk},
        )
        self.assertSetEqual(
            {p.pk for p in salida.context['object_list']},
            {despacho.pk, despacho_extra.pk},
        )
        self.assertContains(inicial, 'aria-current="page">Recepción')
        self.assertContains(salida, 'aria-current="page">Despacho')
        self.assertContains(salida, f'href="{ruta}?tipo=RECEPCION&amp;_empresa_id=1"')
        self.assertContains(salida, f'href="{ruta}?tipo=DESPACHO&amp;_empresa_id=1"')
        self.assertNotContains(salida, 'id="filtro-tipo"')

    def test_lista_vigente_combina_pestana_categoria_y_filtros(self):
        recepcion_extra = self._documento('RECEPCION EXTRAS')
        despacho = self._documento('DESPACHO', estado='APROBADO')
        despacho_extra = self._documento('DESPACHO EXTRAS')
        esperados = {
            ('RECEPCION', 'FLETE'): self.flete.pk,
            ('RECEPCION', 'EXTRAS'): recepcion_extra.pk,
            ('DESPACHO', 'FLETE'): despacho.pk,
            ('DESPACHO', 'EXTRAS'): despacho_extra.pk,
        }
        for (tipo, categoria), proforma_id in esperados.items():
            with self.subTest(tipo=tipo, categoria=categoria):
                respuesta = self.client.get(reverse('prof_listall'), {
                    '_empresa_id': 1, 'tipo': tipo, 'categoria': categoria,
                    'periodo': '2026-08', 'transporte': self.transporte.pk,
                })
                self.assertSetEqual(
                    {p.pk for p in respuesta.context['object_list']},
                    {proforma_id},
                )
                for filtro in ('categoria=' + categoria, 'periodo=2026-08',
                               'transporte=' + str(self.transporte.pk), '_empresa_id=1'):
                    self.assertIn(filtro, respuesta.context['tab_query'])

        filtrada = self.client.get(reverse('prof_listall'), {
            '_empresa_id': 1, 'tipo': 'DESPACHO', 'estado': 'APROBADO',
            'transporte': self.transporte.pk,
        })
        self.assertSetEqual(
            {p.pk for p in filtrada.context['object_list']}, {despacho.pk},
        )
        self.assertIn('estado=APROBADO', filtrada.context['tab_query'])

    def test_lista_vigente_no_recupera_autorizadas(self):
        autorizado = self._documento('DESPACHO', estado='AUTORIZADO', borrador=False)
        respuesta = self.client.get(
            reverse('prof_listall'), {'tipo': 'DESPACHO', '_empresa_id': 1},
        )
        self.assertNotIn(autorizado.pk, [p.pk for p in respuesta.context['object_list']])

    def test_i_un_activo_por_categoria_y_dos_categorias_coexisten(self):
        extras = self._documento('RECEPCION EXTRAS')
        self.assertTrue(extras.pk)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._documento('RECEPCION')

    def test_borrador_mixto_legacy_queda_bloqueado_hasta_transicion(self):
        cie = CITACION_EXTRA.objects.create(
            EP_NID=self.empresa, US_NID=self.user, EXT_NID=self.extra,
            CI_NID=self.citacion, CIE_NVALOR=Decimal('250000'),
            CIE_BINGRESO=True, CIE_NCANTIDAD=1,
            CIE_NVALORUNITARIO=Decimal('250000'),
        )
        EXTRA_PROFORMA.objects.create(
            EP_NID=self.empresa, PRO_NID=self.flete, CIE_NID=cie,
            EPR_NVALOR=Decimal('250000'), EPR_BINGRESO=True,
            EPR_NCANTIDAD=1, EPR_NVALORUNITARIO=Decimal('250000'),
        )
        with self.assertRaisesMessage(ProformaTerramarError, 'mezcla Fletes y Extras'):
            aprobar_borrador(user=self.user, proforma_id=self.flete.pk)
        with self.assertRaisesMessage(ProformaTerramarError, 'mezcla Fletes y Extras'):
            contexto_pdf_proforma(self.flete)
    def test_borrar_flete_libera_citaciones_y_conserva_operacion(self):
        self.citacion.CI_BCONFORME = True
        self.citacion.save(update_fields=['CI_BCONFORME'])
        documento = CITACION_DOCUMENTO.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa,
            CD_CTIPO='GUIA', CD_CRUTA_ARCHIVO='prueba/guia.pdf',
            CD_CNOMBRE_ARCHIVO='guia.pdf', US_SUBE_NID=self.user,
            CD_BACTIVO=True,
        )
        planificacion_id = self.citacion.PL_NID_id
        camion_ids = list(self.citacion.camion_patio_set.values_list('pk', flat=True)) if hasattr(self.citacion, 'camion_patio_set') else []
        resultado = borrar_carpeta_borrador(
            user=self.user, proforma_id=self.flete.pk,
            firma=firma_borrado_carpeta(self.flete), confirmacion='BORRAR',
        )
        self.citacion.refresh_from_db()
        self.assertEqual(resultado['cantidad_citaciones'], 1)
        self.assertFalse(PROFORMA.objects.filter(pk=self.flete.pk).exists())
        self.assertFalse(CITACION_PROFORMA.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(self.citacion.CI_BCONFORME)
        self.assertEqual(self.citacion.CI_CESTADO, 'TERMINADO')
        self.assertEqual(self.citacion.PL_NID_id, planificacion_id)
        self.assertTrue(CITACION_DOCUMENTO.objects.filter(pk=documento.pk).exists())
        if camion_ids:
            from apps.home.models import CAMION_PATIO
            self.assertSetEqual(set(CAMION_PATIO.objects.filter(pk__in=camion_ids).values_list('pk', flat=True)), set(camion_ids))

    def test_borrar_extras_libera_snapshots_y_conserva_extra_operacional(self):
        snapshot = self._agregar()
        documento = snapshot.PRO_NID
        citacion_extra_id = snapshot.CIE_NID_id
        resultado = borrar_carpeta_borrador(
            user=self.user, proforma_id=documento.pk,
            firma=firma_borrado_carpeta(documento), confirmacion='BORRAR',
        )
        self.assertEqual(resultado['cantidad_extras'], 1)
        self.assertFalse(PROFORMA.objects.filter(pk=documento.pk).exists())
        self.assertFalse(EXTRA_PROFORMA.objects.filter(CIE_NID_id=citacion_extra_id).exists())
        self.assertTrue(CITACION_EXTRA.objects.filter(pk=citacion_extra_id).exists())
        self.assertTrue(CITACION_EXTRA.objects.filter(
            pk=citacion_extra_id, extra_proforma__isnull=True
        ).exists())

    def test_borrar_autorizada_por_post_manipulado_es_rechazado(self):
        firma = firma_borrado_carpeta(self.flete)
        self.flete.PRO_CESTADO = 'AUTORIZADO'
        self.flete.PRO_BBORRADOR = False
        self.flete.save(update_fields=['PRO_CESTADO', 'PRO_BBORRADOR'])
        respuesta = self.client.post(
            reverse('proforma_terramar_borrar_carpeta', args=[self.flete.pk]),
            {'firma_borrado': firma, 'confirmacion': 'BORRAR'},
        )
        self.assertEqual(respuesta.status_code, 409)
        self.assertTrue(PROFORMA.objects.filter(pk=self.flete.pk).exists())
        self.assertTrue(CITACION_PROFORMA.objects.filter(PRO_NID=self.flete).exists())

    def test_borrar_detecta_cambio_concurrente_y_hace_rollback(self):
        firma = firma_borrado_carpeta(self.flete)
        cie = CITACION_EXTRA.objects.create(
            EP_NID=self.empresa, US_NID=self.user, EXT_NID=self.extra,
            CI_NID=self.citacion, CIE_NVALOR=Decimal('250000'),
            CIE_BINGRESO=True,
        )
        snapshot = EXTRA_PROFORMA.objects.create(
            EP_NID=self.empresa, PRO_NID=self.flete, CIE_NID=cie,
            EPR_NVALOR=Decimal('250000'), EPR_BINGRESO=True,
        )
        with self.assertRaisesMessage(ProformaTerramarError, 'cambió'):
            borrar_carpeta_borrador(
                user=self.user, proforma_id=self.flete.pk,
                firma=firma, confirmacion='BORRAR',
            )
        self.assertTrue(PROFORMA.objects.filter(pk=self.flete.pk).exists())
        self.assertTrue(EXTRA_PROFORMA.objects.filter(pk=snapshot.pk).exists())

    def test_borrar_requiere_permiso_funcional_y_post(self):
        detalle = self.client.get(reverse('proforma_terramar_detalle', args=[self.flete.pk]))
        self.assertContains(detalle, 'Borrar carpeta')
        self.assertEqual(
            self.client.get(reverse('proforma_terramar_borrar_carpeta', args=[self.flete.pk])).status_code,
            405,
        )
        PERMISO.objects.filter(VI_NID__VI_CCODIGO=PERMISO_BORRAR_PROFORMA).update(PE_BHABILITADO=False)
        respuesta = self.client.post(
            reverse('proforma_terramar_borrar_carpeta', args=[self.flete.pk]),
            {'firma_borrado': firma_borrado_carpeta(self.flete), 'confirmacion': 'BORRAR'},
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertTrue(PROFORMA.objects.filter(pk=self.flete.pk).exists())
    def test_j_sbh_permanece_fuera_de_alcance(self):
        sbh = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='SBH-F4',
            EP_CBASEDATOS='sbh', EP_CUSUARIOSBD='sbh', EP_CPORT='5432',
        )
        documento = PROFORMA.objects.create(
            EP_NID=sbh, US_NID=self.user, PRO_CESTADO='CREADO',
            PRO_BBORRADOR=True, PRO_CTIPO='RECEPCION',
            PRO_FPERIODO_INICIO=date(2026, 8, 1), PRO_FPERIODO_FIN=date(2026, 8, 31),
            PRO_NSUBTOTAL=0, PRO_NIVA=0, PRO_NTOTAL=0,
            PRO_NINGRESO=0, PRO_NDESCUENTO=0,
        )
        with self.assertRaisesMessage(ProformaTerramarError, 'no existe'):
            from apps.home.services.proforma_terramar import obtener_proforma_terramar
            obtener_proforma_terramar(documento.pk, self.user)
