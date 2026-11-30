from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from apps.home import views


class ResolverGuiaSeguimientoTests(SimpleTestCase):
    def citacion(
        self,
        *,
        empresa_id,
        tipo='RECEPCION',
        guia_citacion='',
        guia_detalle='',
        guias_patio=(),
        datos=(),
        secuencia='RECEPCION_TERRAMAR',
    ):
        return SimpleNamespace(
            EP_NID_id=empresa_id,
            CI_CTIPO=tipo,
            CI_CNUMERODOCUMENTO=guia_citacion,
            PL_NID=SimpleNamespace(PL_CTIPOCUPO=tipo),
            SC_NID=SimpleNamespace(SE_CCODIGO=secuencia),
            detalle_operacional=SimpleNamespace(CDO_CGUIA=guia_detalle),
            camiones_guia_seguimiento=[
                SimpleNamespace(CPA_CNUMERO_GUIA=guia) for guia in guias_patio
            ],
            datos_guia_seguimiento=[
                SimpleNamespace(
                    CAMP_NID=SimpleNamespace(CA_CCODIGO=codigo),
                    DO_CVALOR=valor,
                )
                for codigo, valor in datos
            ],
        )

    def test_recepcion_sbh_prioriza_guia_del_camion_sobre_valor_antiguo(self):
        citacion = self.citacion(
            empresa_id=2,
            guia_citacion='GUIA-ANTIGUA',
            guia_detalle='GUIA-SUGERIDA',
            guias_patio=('GUIA-SBH-REAL',),
            secuencia='RECEPCION_ESTANQUE_SBH',
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'GUIA-SBH-REAL',
        )

    def test_recepcion_terramar_usa_guia_real_del_camion(self):
        citacion = self.citacion(
            empresa_id=1,
            guias_patio=('GUIA-TERRAMAR-1',),
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'GUIA-TERRAMAR-1',
        )

    def test_despacho_muestra_documento_emitido_de_la_citacion(self):
        citacion = self.citacion(
            empresa_id=1,
            tipo='DESPACHO',
            guia_citacion='GD-SALIDA-900',
            guias_patio=('DOCUMENTO-INGRESO',),
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'GD-SALIDA-900',
        )

    def test_despacho_sin_guia_muestra_sin_registrar(self):
        citacion = self.citacion(empresa_id=2, tipo='DESPACHO')

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'Sin registrar',
        )

    def test_despacho_no_confunde_documento_de_ingreso_patio_con_salida(self):
        citacion = self.citacion(
            empresa_id=2,
            tipo='DESPACHO',
            guias_patio=('DOCUMENTO-INGRESO',),
            datos=(('CI_CNUMERODOCUMENTO', 'DOCUMENTO-INGRESO'),),
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'Sin registrar',
        )

    def test_despacho_prioriza_documento_salida_aunque_ingreso_sea_mas_reciente(self):
        citacion = self.citacion(
            empresa_id=1,
            tipo='DESPACHO',
            datos=(
                ('CI_CNUMERODOCUMENTO', 'DOCUMENTO-INGRESO-RECIENTE'),
                ('DS_DOCUMENTO_NUMERO', 'GUIA-SALIDA-REAL'),
            ),
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'GUIA-SALIDA-REAL',
        )

    def test_dato_operacional_mas_reciente_tiene_prioridad(self):
        citacion = self.citacion(
            empresa_id=2,
            guia_citacion='GUIA-CITACION-ANTIGUA',
            guia_detalle='GUIA-DETALLE-ANTIGUA',
            guias_patio=('GUIA-PATIO-ANTIGUA',),
            datos=(
                ('CI_CNUMERODOCUMENTO', 'GUIA-OPERACIONAL-NUEVA'),
                ('CI_CNUMERODOCUMENTO', 'GUIA-OPERACIONAL-ANTIGUA'),
            ),
            secuencia='RECEPCION_ESTANQUE_SBH',
        )

        self.assertEqual(
            views.resolver_numero_guia_seguimiento(citacion),
            'GUIA-OPERACIONAL-NUEVA',
        )

    def test_valores_tecnicos_no_se_muestran(self):
        for valor in (None, '', 'null', 'None', 0, '0'):
            with self.subTest(valor=valor):
                citacion = self.citacion(
                    empresa_id=1,
                    tipo='DESPACHO',
                    guia_citacion=valor,
                    guias_patio=(valor,),
                    datos=(('DS_DOCUMENTO_NUMERO', valor),),
                )
                self.assertEqual(
                    views.resolver_numero_guia_seguimiento(citacion),
                    'Sin registrar',
                )


class SeguimientoOperacionalGuiaTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = Path(
            'apps/templates/home/CITACION/seguimiento_operacional.html'
        ).read_text(encoding='utf-8')

    def test_columna_guia_esta_en_la_posicion_solicitada(self):
        producto = self.template.index('<th>Nombre producto SAP</th>')
        guia = self.template.index('<th class="tracking-guide-column">GU&Iacute;A</th>')
        estado = self.template.index('<th>Estado del proceso</th>')

        self.assertLess(producto, guia)
        self.assertLess(guia, estado)
        self.assertIn('{{ camion.numero_guia }}', self.template)
        self.assertIn(
            'colspan="{% if mostrar_conductor %}10{% else %}9{% endif %}"',
            self.template,
        )

    def test_conductor_se_muestra_despues_de_patente_solo_cuando_corresponde(self):
        patente = self.template.index('<th>Patente</th>')
        conductor = self.template.index(
            '{% if mostrar_conductor %}<th class="tracking-driver-column">Conductor</th>{% endif %}'
        )
        tipo = self.template.index('<th>Tipo citaci&oacute;n</th>')

        self.assertLess(patente, conductor)
        self.assertLess(conductor, tipo)
        self.assertIn(
            '{% if mostrar_conductor %}<td class="tracking-driver-column">{{ camion.conductor }}</td>{% endif %}',
            self.template,
        )

    def test_estilo_de_guia_esta_acotado_a_la_tabla(self):
        self.assertIn('.tracking-table .tracking-guide-column', self.template)
        self.assertIn('width: 125px;', self.template)
        self.assertIn('min-width: 110px;', self.template)
        self.assertIn('max-width: 140px;', self.template)

    def test_tabla_no_inicializa_datatables_ni_indices_de_columnas(self):
        self.assertNotIn('.DataTable(', self.template)
        self.assertNotIn('.dataTable(', self.template)

    def test_vista_mantiene_filtro_por_empresa(self):
        source = Path('apps/home/views.py').read_text(encoding='utf-8')
        inicio = source.index('def SEGUIMIENTO_OPERACIONAL(request):')
        fin = source.index('def SEGUIMIENTO_OPERACIONAL_ELIMINAR_CAMION', inicio)
        bloque = source[inicio:fin]

        self.assertIn('EP_NID_id=Empresa', bloque)
        self.assertIn("to_attr='datos_guia_seguimiento'", bloque)
        self.assertIn("to_attr='camiones_guia_seguimiento'", bloque)
        self.assertIn("'mostrar_conductor': str(Empresa) == '1'", bloque)


class SeguimientoOperacionalConductorTests(SimpleTestCase):
    def citacion(self, tipo, conductor_planificado=None):
        return SimpleNamespace(
            CI_CTIPO=tipo,
            PL_NID=None,
            CON_NID=conductor_planificado,
            CA_NID=None,
        )

    def dato(self, valor):
        return SimpleNamespace(DO_CVALOR=valor)

    def test_recepcion_prioriza_conductor_efectivo_del_ingreso(self):
        citacion = self.citacion(
            'RECEPCION',
            SimpleNamespace(
                CON_CNOMBRE='Planificado',
                CON_CAPELLIDO='Recepcion',
                CON_CTELEFONO='',
            ),
        )
        with mock.patch.object(
            views,
            'obtener_datos_operacion_citacion',
            return_value=({
                'ING_NOMBRE_CONDUCTOR': self.dato('Efectivo Recepcion'),
                'ING_BL': self.dato('BL-RECEPCION'),
            }, []),
        ):
            valores = views.obtener_valores_ingreso_camion(citacion)

        self.assertEqual(valores['conductor'], 'Efectivo Recepcion')

    def test_despacho_prioriza_conductor_efectivo_del_ingreso(self):
        citacion = self.citacion(
            'DESPACHO',
            SimpleNamespace(
                CON_CNOMBRE='Planificado',
                CON_CAPELLIDO='Despacho',
                CON_CTELEFONO='',
            ),
        )
        with mock.patch.object(
            views,
            'obtener_datos_operacion_citacion',
            return_value=({'ING_NOMBRE_CONDUCTOR': self.dato('Efectivo Despacho')}, []),
        ):
            valores = views.obtener_valores_ingreso_camion(citacion)

        self.assertEqual(valores['conductor'], 'Efectivo Despacho')

    def test_misma_patente_con_operaciones_distintas_no_comparte_conductor(self):
        recepcion = self.citacion('RECEPCION')
        despacho = self.citacion('DESPACHO')

        def datos(citacion):
            nombre = 'Ana Recepcion' if citacion is recepcion else 'Bruno Despacho'
            return ({
                'ING_PATENTE': self.dato('ABCD12'),
                'ING_NOMBRE_CONDUCTOR': self.dato(nombre),
                'ING_BL': self.dato('BL-OPERACION'),
            }, [])

        with mock.patch.object(
            views, 'obtener_datos_operacion_citacion', side_effect=datos,
        ):
            valores_recepcion = views.obtener_valores_ingreso_camion(recepcion)
            valores_despacho = views.obtener_valores_ingreso_camion(despacho)

        self.assertEqual(valores_recepcion['patente'], valores_despacho['patente'])
        self.assertEqual(valores_recepcion['conductor'], 'Ana Recepcion')
        self.assertEqual(valores_despacho['conductor'], 'Bruno Despacho')

    def test_sin_conductor_se_prepara_para_mostrar_sin_registrar(self):
        for valor in (None, '', '   '):
            with self.subTest(valor=valor):
                self.assertEqual(
                    views.formatear_conductor_seguimiento_operacional(valor),
                    'Sin registrar',
                )
