import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO_NO_PLANIFICADO, CITACION, CITACION_ITEM,
    COMUNA, CONDUCTOR, DETALLE_SECUENCIA, EMPRESA, ETAPA, ITEM,
    OPERACION_NEW_JERSEY, PLANIFICACION, PROVINCIA, REGION, RUTA, SECUENCIA, SOCIONEGOCIO,
    TARIFA_GLOBAL,
)


class AgregarCitacionesMultiflujoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_superuser(
            username='planificador_multiflujo', password='test-pass', email='test@example.invalid',
        )
        cls.empresas = {}
        cls.planes = {}
        fecha = timezone.make_aware(datetime(2026, 10, 5, 9, 0))
        casos = (
            (2, 'RECEPCION', 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD', 'recepcion_sbh'),
            (2, 'RECEPCION', 'RECEPCION_TRANSFERENCIA_SBH', 'transferencia_sbh'),
            (2, 'DESPACHO', 'EST_SBH_CLIENTE', 'despacho_sbh'),
            (1, 'RECEPCION', 'RECEPCION_TERRAMAR', 'recepcion_terramar'),
            (1, 'DESPACHO', 'DESPACHO_TERRAMAR', 'despacho_terramar'),
        )
        for empresa_id, tipo, codigo, formulario in casos:
            empresa = cls.empresas.get(empresa_id)
            if empresa is None:
                empresa = EMPRESA.objects.create(
                    id=empresa_id, EP_CRAZONSOCIAL=(
                        'TERRAMAR CHILE' if empresa_id == 1 else 'ACEITES SBH'
                    ),
                    EP_CRUT=f'{empresa_id}-9', EP_CBASEDATOS='test',
                    EP_CUSUARIOSBD='test', EP_CPORT='5432',
                )
                cls.empresas[empresa_id] = empresa
            calendario = CALENDARIO.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, CA_NDIA=5, CA_NMES=10,
                CA_NANO=2026, CA_NCANTIDADCUPOS=16,
            )
            plan = PLANIFICACION.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, CAL_NID=calendario,
                PL_CTIPOCUPO=tipo, PL_FFECHAINICIO=fecha,
                PL_NCANTIDADCUPOS=16, PL_NCANTIDADSOBRECUPO=30,
            )
            secuencia = SECUENCIA.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, SE_CTIPO=tipo,
                SE_CCODIGO=codigo, SE_CNOMBRE=codigo, SE_BHABILITADO=True,
            )
            etapa = ETAPA.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, ET_CTIPO='OPERACION',
                ET_CCODIGO=f'ET_{codigo}', ET_CNOMBRE='Etapa 0',
                ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
            )
            DETALLE_SECUENCIA.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, SC_NID=secuencia,
                ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
            )
            citacion = CITACION.objects.create(
                EP_NID=empresa, US_NID=cls.usuario, PL_NID=plan,
                SC_NID=secuencia, CI_FFECHACITACION=fecha,
                CI_NCUPO=1, CI_CTIPO=tipo, CI_CESTADO='PENDIENTE',
            )
            item = ITEM.objects.create(
                EP_NID=empresa, IT_CCODIGO=f'ITEM-{formulario}',
                IT_CNOMBRE=f'Producto {formulario}',
            )
            CITACION_ITEM.objects.create(EP_NID=empresa, CI_NID=citacion, IT_NID=item)
            cls.planes[formulario] = plan
        if not ITEM.objects.filter(pk=26).exists():
            ITEM.objects.create(
                id=26, EP_NID=cls.empresas[1], IT_CCODIGO='ITEM-26',
                IT_CNOMBRE='Producto base',
            )

    def setUp(self):
        self.factory = RequestFactory()
        catalogo = patch('apps.home.sap_di_api.consultar_destinos_activos_sbh', return_value=[
            {'WhsCode': 'TK18', 'WhsName': 'Estanque 18', 'Inactive': 'N'},
        ])
        catalogo.start()
        self.addCleanup(catalogo.stop)

    def test_dispatcher_distingue_cinco_formularios_y_rechaza_mezcla(self):
        for formulario, plan in self.planes.items():
            with self.subTest(formulario=formulario):
                self.assertEqual(views.resolver_formulario_etapa0(plan), formulario)
        plan = self.planes['transferencia_sbh']
        otra = self.planes['recepcion_sbh']
        CITACION.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, PL_NID=plan,
            SC_NID=CITACION.objects.get(PL_NID=otra).SC_NID,
            CI_FFECHACITACION=plan.PL_FFECHAINICIO,
            CI_NCUPO=2, CI_CTIPO='RECEPCION', CI_CESTADO='PENDIENTE',
        )
        self.assertEqual(views.resolver_formulario_etapa0(plan), '')

    def test_carpeta_renderiza_solo_su_modal_sin_legacy(self):
        modales = {
            'recepcion_sbh': 'ModalCrearCitacion',
            'transferencia_sbh': 'ModalCrearRecepcionTransferencia',
            'despacho_sbh': 'ModalCrearDespacho',
            'recepcion_terramar': 'ModalCrearRecepcionTerramar',
            'despacho_terramar': 'ModalCrearDespachoTerramar',
        }
        for formulario, plan in self.planes.items():
            with self.subTest(formulario=formulario):
                request = self.factory.get(f'/pla_listone/{plan.pk}', {'_empresa_id': plan.EP_NID_id})
                request.user = self.usuario
                with patch.object(views, 'Verificar_empresa', return_value=plan.EP_NID_id), \
                     patch.object(views, 'obtener_clientes_aceite', return_value=[]):
                    response = views.PLANIFICACION_LISTONE(request, plan.pk)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('Agregar citaciones', html)
                self.assertIn(f'id="{modales[formulario]}"', html)
                self.assertNotIn('<iframe', html)
                for otro, modal_id in modales.items():
                    if otro != formulario:
                        self.assertNotIn(f'id="{modal_id}"', html)
                detalle = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
                for legacy in ('Importar citaciones', 'Asignar cupos masivo',
                               'Descargar reporte', 'ModalAgregarCitacionesVenta',
                               'ModalAgregarCitacionesCompra'):
                    self.assertFalse(legacy in detalle, legacy)
                if formulario == 'despacho_sbh':
                    self.assertIn('id="despacho_sap_busqueda"', html)
                    self.assertIn('id="despacho_direccion_sap"', html)
                    self.assertEqual(html.count('id="ModalCrearDespacho"'), 1)

    def test_despacho_terramar_existente_ofrece_ambos_flujos_compatibles(self):
        plan = self.planes['despacho_terramar']
        original = CITACION.objects.get(PL_NID=plan).SC_NID
        bodega = SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Despacho Bodega externa', SE_BHABILITADO=True,
        )
        ajena = SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Recepcion Bodega externa', SE_BHABILITADO=True,
        )
        deshabilitada = SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR', SE_CNOMBRE='Inactiva',
            SE_BHABILITADO=False,
        )
        otra_empresa = SECUENCIA.objects.create(
            EP_NID=self.empresas[2], US_NID=self.usuario, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Empresa 2', SE_BHABILITADO=True,
        )
        for vista, url, parametros in (
            (views.PLANIFICACION_LISTONE, f'/pla_listone/{plan.pk}', {'_empresa_id': 1}),
            (views.PLANIFICACION_ADDONE, '/pla_addone/', {
                '_empresa_id': 1, 'planificacion_existente_id': plan.pk, 'tipo': 'DESPACHO',
            }),
        ):
            with self.subTest(vista=vista.__name__):
                request = self.factory.get(url, parametros)
                request.user = self.usuario
                with patch.object(views, 'Verificar_empresa', return_value=1), \
                     patch.object(views, 'obtener_clientes_aceite', return_value=[]):
                    response = (vista(request, plan.pk) if vista == views.PLANIFICACION_LISTONE
                                else vista(request))
                self.assertEqual(response.status_code, 200)
                opciones = response.content.decode().split(
                    'id="despacho_terramar_flujo_operacional"', 1
                )[1].split('</select>', 1)[0]
                for secuencia in (original, bodega):
                    self.assertIn(f'<option value="{secuencia.pk}"', opciones)
                for secuencia in (ajena, deshabilitada, otra_empresa):
                    self.assertNotIn(f'<option value="{secuencia.pk}"', opciones)

    def test_recepcion_terramar_existente_ofrece_ambos_flujos_desde_cada_carpeta(self):
        plan_principal = self.planes['recepcion_terramar']
        principal = CITACION.objects.get(PL_NID=plan_principal).SC_NID
        bodega = SECUENCIA.objects.create(
            EP_NID=plan_principal.EP_NID, US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Recepción Bodega Externa', SE_BHABILITADO=True,
        )
        etapa = DETALLE_SECUENCIA.objects.get(SC_NID=principal, SE_NPASO=1).ET_NID
        DETALLE_SECUENCIA.objects.create(
            EP_NID=plan_principal.EP_NID, US_NID=self.usuario, SC_NID=bodega,
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )
        plan_bodega = PLANIFICACION.objects.create(
            EP_NID=plan_principal.EP_NID, US_NID=self.usuario,
            CAL_NID=plan_principal.CAL_NID, PL_CTIPOCUPO='RECEPCION',
            PL_FFECHAINICIO=plan_principal.PL_FFECHAINICIO,
            PL_NCANTIDADCUPOS=16, PL_NCANTIDADSOBRECUPO=30,
        )
        citacion_bodega = CITACION.objects.create(
            EP_NID=plan_bodega.EP_NID, US_NID=self.usuario, PL_NID=plan_bodega,
            SC_NID=bodega, CI_FFECHACITACION=plan_bodega.PL_FFECHAINICIO,
            CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='PENDIENTE',
        )
        item = CITACION_ITEM.objects.get(CI_NID__PL_NID=plan_principal).IT_NID
        CITACION_ITEM.objects.create(
            EP_NID=plan_bodega.EP_NID, CI_NID=citacion_bodega, IT_NID=item,
        )
        deshabilitada = SECUENCIA.objects.create(
            EP_NID=plan_principal.EP_NID, US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR', SE_CNOMBRE='Recepción inactiva',
            SE_BHABILITADO=False,
        )
        otra_empresa = SECUENCIA.objects.create(
            EP_NID=self.empresas[2], US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Recepción Empresa 2', SE_BHABILITADO=True,
        )

        for plan in (plan_principal, plan_bodega):
            for vista, url, parametros in (
                (views.PLANIFICACION_LISTONE, f'/pla_listone/{plan.pk}', {'_empresa_id': 1}),
                (views.PLANIFICACION_ADDONE, '/pla_addone/', {
                    '_empresa_id': 1, 'planificacion_existente_id': plan.pk,
                    'tipo': 'RECEPCION',
                }),
            ):
                with self.subTest(plan=plan.pk, vista=vista.__name__):
                    request = self.factory.get(url, parametros)
                    request.user = self.usuario
                    with patch.object(views, 'Verificar_empresa', return_value=1), \
                         patch.object(views, 'obtener_clientes_aceite', return_value=[]):
                        response = (vista(request, plan.pk) if vista == views.PLANIFICACION_LISTONE
                                    else vista(request))
                    self.assertEqual(response.status_code, 200)
                    opciones = response.content.decode().split(
                        'id="rt_secuencia"', 1
                    )[1].split('</select>', 1)[0]
                    for secuencia in (principal, bodega):
                        self.assertIn(f'<option value="{secuencia.pk}"', opciones)
                    for secuencia in (deshabilitada, otra_empresa):
                        self.assertNotIn(f'<option value="{secuencia.pk}"', opciones)

    def test_modal_recepcion_terramar_usa_scroll_y_select2_dentro_del_modal(self):
        formulario = Path(
            'apps/templates/home/PLANIFICACION/_etapa0_recepcion_terramar_form.html'
        ).read_text(encoding='utf-8')
        scripts = Path(
            'apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html'
        ).read_text(encoding='utf-8')
        self.assertIn('class="modal fade etapa0-modal" id="ModalCrearRecepcionTerramar"', formulario)
        self.assertIn('modal-dialog modal-dialog-scrollable modal-xl', formulario)
        self.assertIn('<form id="form_recepcion_terramar"><div class="modal-body">', formulario)
        self.assertIn('<div class="modal-footer modal-footer-custom">', formulario)
        self.assertIn("dropdownParent:$('#ModalCrearRecepcionTerramar')", scripts)

    def test_boton_abre_formulario_etapa0_de_su_carpeta(self):
        aperturas = {
            'recepcion_sbh': ('ModalCrearCitacion', 'abrirModalRecepcion'),
            'transferencia_sbh': ('ModalCrearRecepcionTransferencia', 'abrirModalRecepcionTransferencia'),
            'despacho_sbh': ('ModalCrearDespacho', 'abrirModalDespacho'),
            'recepcion_terramar': ('ModalCrearRecepcionTerramar', 'abrirModalRecepcionTerramar'),
            'despacho_terramar': ('ModalCrearDespachoTerramar', 'abrirModalDespachoTerramar'),
        }
        for formulario, plan in self.planes.items():
            with self.subTest(formulario=formulario):
                request = self.factory.get(f'/pla_listone/{plan.pk}', {'_empresa_id': plan.EP_NID_id})
                request.user = self.usuario
                with patch.object(views, 'Verificar_empresa', return_value=plan.EP_NID_id), \
                     patch.object(views, 'obtener_clientes_aceite', return_value=[]):
                    response = views.PLANIFICACION_LISTONE(request, plan.pk)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                modal_id, apertura = aperturas[formulario]
                self.assertIn('onclick="abrirModalEtapa0Planificacion()"', html)
                self.assertEqual(html.count('function abrirModalEtapa0Planificacion()'), 1)
                self.assertIn(f'id="{modal_id}"', html)
                self.assertIn(f"const modalId = '{modal_id}';", html)
                self.assertIn(f'{apertura}();', html)
                self.assertIn(f"const PLANIFICACION_EXISTENTE_ID = '{plan.pk}';", html)
                self.assertIn(f'Agregar citaciones - Planificación #{plan.pk}', html)
                if formulario == 'transferencia_sbh':
                    self.assertIn('modal-dialog modal-dialog-scrollable modal-lg', html)

    def test_recepcion_sbh_agrega_dos_citaciones_sin_cupos_en_misma_carpeta(self):
        plan = self.planes['recepcion_sbh']
        plan.PL_NCANTIDADCUPOS = 1
        plan.PL_NCANTIDADSOBRECUPO = 0
        plan.save(update_fields=['PL_NCANTIDADCUPOS', 'PL_NCANTIDADSOBRECUPO'])
        secuencia = CITACION.objects.get(PL_NID=plan).SC_NID
        antes = (PLANIFICACION.objects.count(),
                 CITACION.objects.filter(PL_NID=plan).count(),
                 CAMION_PATIO_NO_PLANIFICADO.objects.count(),
                 plan.PL_NCANTIDADCUPOS, plan.PL_NCANTIDADSOBRECUPO)
        item = {
            'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'muestreo_patio': 'No',
            'secuencia_id': secuencia.pk, 'almacen_destino': 'SBH',
            'estanque_destino': 'TK18', 'codigo': 'ITEM-recepcion_sbh',
            'insumo': 'Producto recepcion_sbh',
            'proveedor': 'manual:Proveedor prueba',
        }
        request = self.factory.post('/crear-planificacion-citacion/', {
            'planificacion_existente_id': str(plan.pk),
            'flujo': 'INGRESO_MERCADERIA',
            'cantidad_sobrecupo': '999',
            'citaciones_json': json.dumps([item, dict(item)]),
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.CREAR_PLANIFICACION_CITACION(request)
        self.assertEqual(response.status_code, 200, response.content)
        resultado = json.loads(response.content)
        self.assertTrue(resultado['success'])
        self.assertEqual(resultado['planificacion_id'], plan.pk)
        self.assertEqual(len(resultado['citaciones']), 2)
        nuevas = CITACION.objects.filter(pk__in=resultado['citaciones'])
        self.assertEqual(nuevas.count(), 2)
        self.assertTrue(all(
            (nueva.PL_NID_id, nueva.EP_NID_id, nueva.SC_NID_id)
            == (plan.pk, 2, secuencia.pk)
            for nueva in nuevas
        ))
        self.assertFalse(nuevas.filter(CI_BSOBRECUPO=True).exists())
        plan.refresh_from_db()
        self.assertEqual((PLANIFICACION.objects.count(),
                          CITACION.objects.filter(PL_NID=plan).count(),
                          CAMION_PATIO_NO_PLANIFICADO.objects.count(),
                          plan.PL_NCANTIDADCUPOS, plan.PL_NCANTIDADSOBRECUPO),
                         (antes[0], antes[1] + 2, antes[2], 1, 0))

    def _secuencia_recepcion_sbh(self, codigo):
        secuencia = SECUENCIA.objects.create(
            EP_NID=self.empresas[2], US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO=codigo, SE_CNOMBRE=codigo, SE_BHABILITADO=True,
        )
        etapa = ETAPA.objects.create(
            EP_NID=self.empresas[2], US_NID=self.usuario, ET_CTIPO='OPERACION',
            ET_CCODIGO=f'ET_{codigo}', ET_CNOMBRE='Etapa 0',
            ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            EP_NID=self.empresas[2], US_NID=self.usuario, SC_NID=secuencia,
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )
        return secuencia

    def _render_recepcion_sbh(self, plan):
        request = self.factory.get(f'/pla_listone/{plan.pk}', {'_empresa_id': 2})
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            return views.PLANIFICACION_LISTONE(request, plan.pk)

    def test_modal_multiflujo_comparte_contexto_y_excluye_transferencia_y_servicio(self):
        plan = self.planes['recepcion_sbh']
        codigos = (
            'RECEPCION_ESTANQUE_SBH', 'RECEPCION_PROSESA_PISO_1',
            'RECEPCION_PROSESA_PISO_2', 'RECEPCION_SERVICIO',
        )
        secuencias = {codigo: self._secuencia_recepcion_sbh(codigo) for codigo in codigos}
        response = self._render_recepcion_sbh(plan)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('const ES_INGRESO_MERCADERIA_SBH = true;', html)
        self.assertIn('id="flujo_operacional_visual"', html)
        self.assertIn('id="prosesa_piso2_busqueda"', html)
        self.assertIn('id="modalidad_new_jersey"', html)
        for codigo in codigos[:3]:
            self.assertIn(f'"{secuencias[codigo].pk}": "{codigo}"', html)
        for codigo in ('RECEPCION_SERVICIO', 'RECEPCION_TRANSFERENCIA_SBH'):
            self.assertNotIn(f'": "{codigo}"', html)
        self.assertIn('Contenedor a Piso con Calidad', html)
        self.assertNotIn('Contenedor a Piso sin Calidad</option>', html)
        self.assertIn('Flujos en esta planificación:', html)
        self.assertIn('NEW JERSEY</span>', html)
        request = self.factory.get('/pla_addone/', {
            '_empresa_id': 2, 'tipo': 'RECEPCION',
            'flujo': 'INGRESO_MERCADERIA', 'planificacion_existente_id': plan.pk,
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            alta = views.PLANIFICACION_ADDONE(request)
        self.assertEqual(alta.status_code, 200)
        html_alta = alta.content.decode()
        self.assertIn('const ES_INGRESO_MERCADERIA_SBH = true;', html_alta)
        self.assertIn(f'"{secuencias["RECEPCION_PROSESA_PISO_2"].pk}": "RECEPCION_PROSESA_PISO_2"', html_alta)

    def test_carpeta_vacia_acepta_ingreso_y_muestra_estado_sin_flujos(self):
        original = self.planes['recepcion_sbh']
        plan = PLANIFICACION.objects.create(
            EP_NID=original.EP_NID, US_NID=self.usuario, CAL_NID=original.CAL_NID,
            PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=original.PL_FFECHAINICIO,
            PL_NCANTIDADCUPOS=16, PL_NCANTIDADSOBRECUPO=30,
        )
        self.assertEqual(views.resolver_formulario_etapa0(plan), 'recepcion_sbh')
        response = self._render_recepcion_sbh(plan)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Sin flujos agregados', response.content.decode())
        self.assertIn('Agregar citaciones', response.content.decode())
        secuencia = self._secuencia_recepcion_sbh('RECEPCION_ESTANQUE_SBH')
        item = {
            'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
            'tipo_origen_recepcion': 'NACIONAL', 'muestreo_patio': 'No', 'secuencia_id': secuencia.pk,
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
            'codigo': 'ITEM-recepcion_sbh', 'insumo': 'Producto recepcion_sbh',
            'proveedor': 'manual:Proveedor prueba',
        }
        response = self._agregar(plan, item, {'flujo': 'INGRESO_MERCADERIA'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CITACION.objects.filter(PL_NID=plan).count(), 1)
        self.assertIn('ESTANQUE SBH</span>', self._render_recepcion_sbh(plan).content.decode())

    def test_proveedor_servicio_no_acepta_alta_generica(self):
        plan = self.planes['recepcion_sbh']
        servicio = self._secuencia_recepcion_sbh('RECEPCION_SERVICIO')
        response = self._agregar(plan, {
            'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
            'secuencia_id': servicio.pk,
        }, {'flujo': 'INGRESO_MERCADERIA'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CITACION.objects.filter(PL_NID=plan).count(), 1)

    def test_variante_solo_nueva_importacion_estanque_sbh(self):
        from apps.home.services import sbh_ruta_calidad as ruta
        plan = self.planes['recepcion_sbh']
        estanque = self._secuencia_recepcion_sbh('RECEPCION_ESTANQUE_SBH')
        otra = self._secuencia_recepcion_sbh('RECEPCION_PROSESA_PISO_1')
        for secuencia, tipo, cliente, esperada in (
            (estanque, 'IMPORTACION', 'C76957638', ruta.IMPORTACION_CALIDAD_OPCIONAL),
            (estanque, 'IMPORTACION', 'C-OTRO', None),
            (estanque, 'IMPORTACION', '', None),
            (estanque, 'NACIONAL', 'C76957638', None),
            (otra, 'IMPORTACION', 'C76957638', None),
        ):
            with self.subTest(secuencia=secuencia.SE_CCODIGO, tipo=tipo, cliente=cliente):
                respuesta = self._agregar(plan, {
                    'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
                    'tipo_origen_recepcion': tipo, 'secuencia_id': secuencia.pk,
                    'almacen_destino': 'SBH' if secuencia == estanque else 'PROSESA',
                    'estanque_destino': 'TK18' if secuencia == estanque else 'PROSESA_PISO',
                    'codigo': 'ITEM-recepcion_sbh', 'insumo': 'Producto recepcion_sbh',
                    'proveedor': 'manual:Proveedor prueba', 'muestreo_patio': 'No',
                    'cliente': cliente, 'cliente_codigo': 'C76957638', 'cliente_nombre': 'ACEITES SBH SPA',
                    'CI_CVARIANTE_SECUENCIA': ruta.IMPORTACION_CALIDAD_OPCIONAL,
                }, {'flujo': 'INGRESO_MERCADERIA'}, guardar_detalle=True)
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                nueva = CITACION.objects.filter(PL_NID=plan).latest('id')
                self.assertEqual(nueva.detalle_operacional.CDO_CTIPO_RECEPCION, tipo)
                self.assertEqual(ruta.calidad_opcional(nueva), bool(esperada))
                self.assertEqual(nueva.SC_NID, secuencia)
                self.assertEqual(nueva.CI_CVARIANTE_SECUENCIA, esperada)

    def test_agregar_citaciones_cruza_secuencias_normales(self):
        codigos = (
            'RECEPCION_ESTANQUE_SBH', 'RECEPCION_PROSESA_PISO_1',
            'RECEPCION_PROSESA_PISO_2',
        )
        secuencias = {codigo: self._secuencia_recepcion_sbh(codigo) for codigo in codigos}
        new_jersey = CITACION.objects.get(PL_NID=self.planes['recepcion_sbh']).SC_NID
        secuencias[new_jersey.SE_CCODIGO] = new_jersey
        escenarios = (
            ('RECEPCION_ESTANQUE_SBH', new_jersey.SE_CCODIGO),
            ('RECEPCION_ESTANQUE_SBH', 'RECEPCION_PROSESA_PISO_1'),
            ('RECEPCION_PROSESA_PISO_1', 'RECEPCION_ESTANQUE_SBH'),
            (new_jersey.SE_CCODIGO, 'RECEPCION_ESTANQUE_SBH'),
        )
        original = self.planes['recepcion_sbh']
        for origen, destino in escenarios:
            with self.subTest(origen=origen, destino=destino):
                plan = PLANIFICACION.objects.create(
                    EP_NID=original.EP_NID, US_NID=self.usuario, CAL_NID=original.CAL_NID,
                    PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=original.PL_FFECHAINICIO,
                    PL_NCANTIDADCUPOS=16, PL_NCANTIDADSOBRECUPO=30,
                )
                CITACION.objects.create(
                    EP_NID=original.EP_NID, US_NID=self.usuario, PL_NID=plan,
                    SC_NID=secuencias[origen], CI_FFECHACITACION=original.PL_FFECHAINICIO,
                    CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='PENDIENTE',
                )
                almacen, estanque = (
                    ('PROSESA', 'PROSESA_PISO') if destino == 'RECEPCION_PROSESA_PISO_1'
                    else ('PATIO SBH', 'PATIO_LF') if destino == new_jersey.SE_CCODIGO
                    else ('SBH', 'TK18')
                )
                response = self._agregar(plan, {
                    'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
                    'tipo_origen_recepcion': 'NACIONAL', 'muestreo_patio': 'No',
                    'secuencia_id': secuencias[destino].pk,
                    'almacen_destino': almacen, 'estanque_destino': estanque,
                    'codigo': 'ITEM-recepcion_sbh', 'insumo': 'Producto recepcion_sbh',
                    'proveedor': 'manual:Proveedor prueba',
                }, {'flujo': 'INGRESO_MERCADERIA'})
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(CITACION.objects.filter(PL_NID=plan).count(), 2)
                self.assertEqual(CITACION.objects.filter(PL_NID=plan).order_by('-id').first().SC_NID_id,
                                 secuencias[destino].pk)

    def test_line_numero_cero_y_cambio_de_flujo_estan_protegidos(self):
        script = Path('apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        self.assertIn("item.linenum !== undefined && item.linenum !== null ? item.linenum : ''", script)
        self.assertIn("line_num: getValue('line_num')", script)
        self.assertIn("setValue('line_num', datos.base_line !== null", script)
        self.assertIn('if (secuenciaDestinoAnterior) {', script)
        self.assertIn('limpiarDatosProducto(true);', script)
        self.assertIn('invalidarDatosProsesaPiso2();', script)

    def test_line_num_y_linenum_cero_llegan_a_validacion_sap(self):
        plan = self.planes['recepcion_sbh']
        secuencia = CITACION.objects.get(PL_NID=plan).SC_NID
        for clave in ('line_num', 'linenum'):
            with self.subTest(clave=clave):
                item = {
                    'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
                    'tipo_origen_recepcion': 'NACIONAL', 'muestreo_patio': 'No', 'secuencia_id': secuencia.pk,
                    'almacen_destino': 'PATIO SBH', 'estanque_destino': 'PATIO_LF',
                    'codigo': 'ITEM-recepcion_sbh', 'insumo': 'Producto recepcion_sbh',
                    'proveedor': 'manual:Proveedor prueba', 'pedido': '1001',
                    'docentry': '6618', clave: 0,
                }
                with patch.object(views, 'consultar_saldo_linea_pedido_sap', return_value={
                    'DocEntry': 6618, 'DocNum': 1001, 'LineNum': 0,
                    'OpenQty': '19.35', 'DocStatus': 'O',
                }) as consulta:
                    response = self._agregar(plan, item, {'flujo': 'INGRESO_MERCADERIA'})
                self.assertEqual(response.status_code, 200, response.content)
                consulta.assert_called_once_with('6618', 'ITEM-recepcion_sbh', 0, empresa_id=2)
                nueva_id = json.loads(response.content)['citaciones'][0]
                self.assertEqual(OPERACION_NEW_JERSEY.objects.get(
                    procesos__CI_NID_id=nueva_id,
                ).ONJ_CBASE_LINE, '0')

    def test_modal_temporal_abre_resumen_y_resumen_ejecuta_post(self):
        script = Path(
            'apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html'
        ).read_text(encoding='utf-8')
        self.assertIn('function cerrarModalEtapa0YMostrarResumen(selectorModal)', script)
        for selector in (
            '#ModalCrearCitacion',
            '#ModalCrearRecepcionTransferencia',
            '#ModalCrearDespacho',
            '#ModalCrearRecepcionTerramar',
            '#ModalCrearDespachoTerramar',
        ):
            with self.subTest(selector=selector):
                self.assertIn(
                    "cerrarModalEtapa0YMostrarResumen('" + selector + "')",
                    script,
                )
        self.assertIn("resumen.modal('show')", script)
        self.assertIn("url: '/crear-planificacion-citacion/'", script)
        self.assertIn(
            "formData.append('planificacion_existente_id', PLANIFICACION_EXISTENTE_ID)",
            script,
        )

    def test_post_muestra_errores_claros_para_datos_obligatorios(self):
        plan = self.planes['recepcion_sbh']
        request = self.factory.post('/crear-planificacion-citacion/', {
            'planificacion_existente_id': str(plan.pk),
            'flujo': 'INGRESO_MERCADERIA',
            'citaciones_json': '[]',
        })
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.CREAR_PLANIFICACION_CITACION(request)
        self.assertFalse(json.loads(response.content)['success'])
        self.assertIn('al menos una citación', json.loads(response.content)['message'])

        response = self._agregar(plan, {
            'tipo_operacion': 'RECEPCION',
            'secuencia_id': CITACION.objects.get(PL_NID=plan).SC_NID_id,
        }, {'flujo': 'INGRESO_MERCADERIA'})
        self.assertFalse(json.loads(response.content)['success'])
        self.assertIn('fecha de llegada', json.loads(response.content)['message'])

    def test_post_rechaza_empresa_tipo_flujo_y_modal_ajenos(self):
        plan = self.planes['transferencia_sbh']
        data = {
            'planificacion_existente_id': str(plan.pk),
            'flujo': 'INGRESO_MERCADERIA',
            'citaciones_json': json.dumps([{
                'fecha_llegada': '2026-10-05', 'tipo_operacion': 'RECEPCION',
                'secuencia_id': CITACION.objects.get(PL_NID=plan).SC_NID_id,
            }]),
        }
        request = self.factory.post('/crear-planificacion-citacion/', data)
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2):
            self.assertEqual(views.CREAR_PLANIFICACION_CITACION(request).status_code, 400)
        data['flujo'] = 'TRANSFERENCIA'
        data['citaciones_json'] = json.dumps([{
            'fecha_llegada': '2026-10-05', 'tipo_operacion': 'DESPACHO',
        }])
        request = self.factory.post('/crear-planificacion-citacion/', data)
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=2):
            self.assertEqual(views.CREAR_PLANIFICACION_CITACION(request).status_code, 400)
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(views.CREAR_PLANIFICACION_CITACION(request).status_code, 404)
        self.assertEqual(CAMION_PATIO_NO_PLANIFICADO.objects.count(), 0)

    def test_no_permite_otra_secuencia_aunque_comparta_modal(self):
        plan = self.planes['despacho_sbh']
        otra = SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SE_CTIPO='DESPACHO',
            SE_CCODIGO='BODEGA_EXTERNA_CLIENTE', SE_CNOMBRE='Bodega externa',
            SE_BHABILITADO=True,
        )
        response = self._agregar(plan, {
            'fecha_llegada': '2026-10-05', 'tipo_operacion': 'DESPACHO',
            'secuencia_id': otra.pk,
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('secuencia', json.loads(response.content)['message'].lower())
        self.assertEqual(CITACION.objects.filter(PL_NID=plan).count(), 1)

    def test_producto_despacho_esta_despues_de_numero_y_no_colisiona_no_planificado(self):
        detalle = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        despacho = detalle.split('<table id="basic-btn"', 1)[1].split('</table>', 1)[0]
        cabecera = despacho.split('</thead>', 1)[0]
        self.assertLess(cabecera.index('<th>NUMERO CITACIÓN</th>'),
                        cabecera.index('<th>PRODUCTO</th>'))
        self.assertLess(cabecera.index('<th>PRODUCTO</th>'),
                        cabecera.index('<th>FECHA CITACION</th>'))
        fila = despacho.split('<td>{{ object.0 }}</td>', 1)[1]
        self.assertLess(fila.index('<td>{{ object.15 }}</td>'),
                        fila.index("<td>{{ object.1|date:'d/m/Y' }}</td>"))
        self.assertIn('id="ModalCrearDespachoNoPlanificado"', detalle)
        self.assertIn('id="np_form_crear_despacho"', detalle)
        self.assertNotIn('id="ModalCrearDespacho"', detalle)

    def _agregar(self, plan, item, extra=None, *, guardar_detalle=False):
        data = {
            'planificacion_existente_id': str(plan.pk),
            'citaciones_json': json.dumps([item]),
            'cantidad_sobrecupo': '999',
            **(extra or {}),
        }
        request = self.factory.post('/crear-planificacion-citacion/', data)
        request.user = self.usuario
        guardar = views.guardar_detalle_operacional_citacion if guardar_detalle else None
        with patch.object(views, 'Verificar_empresa', return_value=plan.EP_NID_id), \
             patch.object(views, 'guardar_detalle_operacional_citacion', wraps=guardar), \
             patch.object(views, 'guardar_detalle_despacho_citacion'), \
             patch.object(views, 'guardar_detalle_despacho_terramar_citacion'), \
             patch.object(views, 'guardar_cliente_planificacion_despacho_terramar'), \
             patch.object(views, 'guardar_datos_planificacion_operacional'), \
             patch.object(views, 'obtener_snapshot_recepcion_transferencia_sap', return_value={
                 'codigo_sap': '950066', 'insumo': 'Aceite de alga',
                 'codigo_propietario': 'VITAPRO', 'propiedad_producto': 'VITAPRO',
                 'stock_disponible': 487.26, 'unidad': 'KG',
             }), \
             patch.object(views, 'consultar_clientes_sap', return_value={
                 'clientes': [{'cardcode': 'C001', 'cardname': 'Cliente prueba'}],
             }), \
             patch.object(views, 'validar_lote_borradores_sbh', return_value={'advertencias_stock': []}), \
             patch.object(views, 'validar_transportes_borradores_despacho_sbh'), \
             patch.object(views, 'validar_asignaciones_sap_planificadas'), \
             patch.object(views, 'validar_programacion_despacho_sbh_item'):
            response = views.CREAR_PLANIFICACION_CITACION(request)
        return response

    def test_agregar_transferencia_en_misma_carpeta(self):
        plan = self.planes['transferencia_sbh']
        secuencia = CITACION.objects.get(PL_NID=plan).SC_NID
        antes = (PLANIFICACION.objects.count(),
                 CAMION_PATIO_NO_PLANIFICADO.objects.count())
        item = {
            'flujo': 'TRANSFERENCIA', 'tipo_operacion': 'RECEPCION',
            'fecha_llegada': '2026-10-05', 'estanque_origen': 'PROSEG10',
            'codigo': '950066', 'codigo_sap': '950066',
            'insumo': 'Aceite de alga', 'cantidad_camion': 1,
            'cantidad_a_mover': 1,
            'almacen_destino': 'SBH', 'estanque_destino': 'TK18',
        }
        response = self._agregar(plan, item, {'flujo': 'TRANSFERENCIA'})
        self.assertEqual(response.status_code, 200, response.content)
        resultado = json.loads(response.content)
        self.assertTrue(resultado['success'], response.content)
        nueva = CITACION.objects.get(pk=resultado['citaciones'][0])
        self.assertEqual((nueva.PL_NID_id, nueva.EP_NID_id, nueva.SC_NID_id),
                         (plan.pk, 2, secuencia.pk))
        self.assertFalse(nueva.CI_BSOBRECUPO)
        self.assertEqual((PLANIFICACION.objects.count(),
                          CAMION_PATIO_NO_PLANIFICADO.objects.count()), antes)
        plan.refresh_from_db()
        self.assertEqual((plan.PL_NCANTIDADCUPOS, plan.PL_NCANTIDADSOBRECUPO), (16, 30))

    def test_agregar_despacho_sbh_en_misma_carpeta(self):
        plan = self.planes['despacho_sbh']
        secuencia = CITACION.objects.get(PL_NID=plan).SC_NID
        antes = (PLANIFICACION.objects.count(),
                 CITACION.objects.filter(PL_NID=plan).count(),
                 CAMION_PATIO_NO_PLANIFICADO.objects.count())
        item = {
            'tipo_operacion': 'DESPACHO', 'fecha_llegada': '2026-10-05',
            'secuencia_id': secuencia.pk, 'cliente': 'C001',
            'cliente_codigo': 'C001', 'cliente_nombre': 'Cliente prueba',
            'insumo': 'Aceite', 'codigo': '950066',
            'pedido': 'OC-1', 'condicion_entrega': 'Cliente',
            'empresa_transporte': 'Transportes cliente', 'conductor': 'Juan prueba',
            'patente': 'ABCD12', 'salida_documento': 'Guía de despacho',
            'tipo_carga': 'Cisterna',
        }
        response = self._agregar(plan, item)
        self.assertEqual(response.status_code, 200, response.content)
        resultado = json.loads(response.content)
        self.assertTrue(resultado['success'], response.content)
        nueva = CITACION.objects.get(pk=resultado['citaciones'][0])
        self.assertEqual((nueva.PL_NID_id, nueva.EP_NID_id, nueva.SC_NID_id),
                         (plan.pk, 2, secuencia.pk))
        self.assertEqual(nueva.CI_CTIPO_FLETE, 'Cisterna')
        self.assertFalse(nueva.CI_BSOBRECUPO)
        self.assertEqual((PLANIFICACION.objects.count(),
                          CITACION.objects.filter(PL_NID=plan).count(),
                          CAMION_PATIO_NO_PLANIFICADO.objects.count()),
                         (antes[0], antes[1] + 1, antes[2]))
        plan.refresh_from_db()
        self.assertEqual((plan.PL_NCANTIDADCUPOS, plan.PL_NCANTIDADSOBRECUPO), (16, 30))

    def test_agregar_despacho_terramar_en_misma_carpeta(self):
        plan = self.planes['despacho_terramar']
        secuencia = CITACION.objects.get(PL_NID=plan).SC_NID
        producto = ITEM.objects.filter(EP_NID_id=1).first()
        antes = (PLANIFICACION.objects.count(), CAMION_PATIO_NO_PLANIFICADO.objects.count())
        item = {
            'tipo_operacion': 'DESPACHO', 'despacho_terramar': True,
            'fecha_llegada': '2026-10-05', 'hora_citacion': '09:00',
            'secuencia_id': secuencia.pk, 'cliente': 'C001',
            'cliente_codigo': 'C001', 'cliente_nombre': 'Cliente prueba',
            'destino': 'Puerto', 'contenedor_crt': 'CRT-1',
            'item_id': producto.pk, 'insumo': producto.IT_CNOMBRE,
            'bodega': 'Bodega', 'tipo_camion': 'Plano', 'pallet': 'SI',
            'relleno': 'NO', 'peso_1': '1000', 'maxis_1': '1',
            'transporte_a_cargo': 'Cliente',
            'condicion_entrega': 'Cliente', 'empresa_transporte': 'Transportes cliente',
            'conductor': 'Juan prueba', 'telefono_codigo_pais': '+56',
            'telefono_conductor': '912345678', 'patente': 'ABCD12',
            'salida_documento': 'Guía de despacho',
        }
        response = self._agregar(plan, item)
        self.assertEqual(response.status_code, 200, response.content)
        resultado = json.loads(response.content)
        self.assertTrue(resultado['success'], response.content)
        nueva = CITACION.objects.get(pk=resultado['citaciones'][0])
        self.assertEqual((nueva.PL_NID_id, nueva.EP_NID_id, nueva.SC_NID_id),
                         (plan.pk, 1, secuencia.pk))
        self.assertEqual((PLANIFICACION.objects.count(),
                          CAMION_PATIO_NO_PLANIFICADO.objects.count()), antes)
        plan.refresh_from_db()
        self.assertEqual((plan.PL_NCANTIDADCUPOS, plan.PL_NCANTIDADSOBRECUPO), (16, 30))

    def test_agregar_recepcion_terramar_cruza_flujo_en_misma_carpeta(self):
        plan = self.planes['recepcion_terramar']
        secuencia_actual = CITACION.objects.get(PL_NID=plan).SC_NID
        secuencia = SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Recepción Bodega Externa', SE_BHABILITADO=True,
        )
        etapa = DETALLE_SECUENCIA.objects.get(
            SC_NID=secuencia_actual, SE_NPASO=1,
        ).ET_NID
        DETALLE_SECUENCIA.objects.create(
            EP_NID=plan.EP_NID, US_NID=self.usuario, SC_NID=secuencia,
            ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
        )
        producto = ITEM.objects.create(
            EP_NID=plan.EP_NID, IT_CCODIGO='200001',
            IT_CNOMBRE='Producto recepción Terramar',
        )
        region = REGION.objects.create(RG_CNOMBRE='Biobío', RG_CCODIGO='08')
        provincia = PROVINCIA.objects.create(
            RG_NID=region, PV_CNOMBRE='Concepción', PV_CCODIGO='081',
        )
        comuna_origen = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Coronel', COM_CCODIGO='08101',
        )
        comuna_destino = COMUNA.objects.create(
            PV_NID=provincia, COM_CNOMBRE='Chillán', COM_CCODIGO='16101',
        )
        ruta = RUTA.objects.create(
            EP_NID=plan.EP_NID,
            RG_NID_INICIO=region, PV_NID_INICIO=provincia,
            COM_NID_INICIO=comuna_origen,
            RG_NID_TERMINO=region, PV_NID_TERMINO=provincia,
            COM_NID_TERMINO=comuna_destino,
            RUT_NTIEMPOMAXIMOENTREGA=1, RUT_NTIEMPOESTADIAPLANTA=1,
            RUT_CNOMBRE='Coronel - Chillán', RUT_CCODIGO='R-TEST',
            RUT_BHABILITADO=True,
        )
        transportista = SOCIONEGOCIO.objects.create(
            EP_NID=plan.EP_NID, SN_CCODIGO_SAP='TR-TEST',
            SN_CRAZONSOCIAL='Transportes Terramar', SN_CRUT='11-1',
            SN_CTIPO='S', SN_BHABILITADO=True,
        )
        conductor = CONDUCTOR.objects.create(
            EP_NID=plan.EP_NID, SN_NID=transportista, US_NID=self.usuario,
            CON_CNOMBRE='Juan', CON_CAPELLIDO='Prueba', CON_CRUT='22-2',
            CON_CTELEFONO='912345678', CON_CCODIGO_PAIS_TELEFONO='+56',
            CON_BHABILITADO=True,
        )
        tarifa = TARIFA_GLOBAL.objects.create(
            EP_NID=plan.EP_NID, RUT_NID=ruta, US_NID=self.usuario,
            MODIFICADO_POR=self.usuario, SN_NID=transportista,
            TAR_NVALOR=1000, TAR_NVALORPREVIO=1000,
            TAR_CNOMBRETARIFA='Tarifa prueba', TAR_CTIPOTARIFA='FLETE',
            TAR_CDIVISA='CLP', TAR_BHABILITADO=True,
        )
        antes = (PLANIFICACION.objects.count(),
                 CITACION.objects.filter(PL_NID=plan).count(),
                 CAMION_PATIO_NO_PLANIFICADO.objects.count())
        item = {
            'recepcion_terramar': True, 'tipo_operacion': 'RECEPCION',
            'fecha_llegada': '2026-10-05', 'hora_citacion': '09:00',
            'secuencia_id': secuencia.pk, 'item_id': producto.pk,
            'codigo': producto.IT_CCODIGO, 'codigo_sap': producto.IT_CCODIGO,
            'insumo': producto.IT_CNOMBRE, 'bodega': 'Bodega 1',
            'numero_guia': 'GUIA-1', 'contenedor_crt': 'CRT-1',
            'transporte_a_cargo': 'Terramar',
            'empresa_transporte': transportista.SN_CRAZONSOCIAL,
            'empresa_transporte_id': transportista.pk,
            'conductor': 'Juan Prueba', 'conductor_id': conductor.pk,
            'ruta_id': ruta.pk, 'tarifa_id': tarifa.pk,
            'telefono_codigo_pais': '+56',
            'telefono_conductor': '912345678', 'patente': 'ABCD12',
        }
        response = self._agregar(plan, item)
        self.assertEqual(response.status_code, 200, response.content)
        resultado = json.loads(response.content)
        self.assertTrue(resultado['success'], response.content)
        nueva = CITACION.objects.get(pk=resultado['citaciones'][0])
        self.assertEqual((nueva.PL_NID_id, nueva.EP_NID_id, nueva.SC_NID_id),
                         (plan.pk, 1, secuencia.pk))
        self.assertFalse(nueva.CI_BSOBRECUPO)
        self.assertEqual((PLANIFICACION.objects.count(),
                          CITACION.objects.filter(PL_NID=plan).count(),
                          CAMION_PATIO_NO_PLANIFICADO.objects.count()),
                         (antes[0], antes[1] + 1, antes[2]))

