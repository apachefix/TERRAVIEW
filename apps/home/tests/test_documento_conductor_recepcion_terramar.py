from pathlib import Path

from django.test import SimpleTestCase

from apps.home.conductor_utils import (
    DocumentoConductorInvalido,
    normalizar_documento_conductor,
)
from apps.home.views import _normalizar_documentos_recepcion_terramar


class DocumentoConductorRecepcionTerramarTests(SimpleTestCase):
    def test_chile_acepta_formatos_y_no_valida_digito_verificador(self):
        self.assertEqual(normalizar_documento_conductor('123456785', '+56'), '123456785')
        self.assertEqual(normalizar_documento_conductor('15525911-K', '+56'), '15525911-K')
        self.assertEqual(
            normalizar_documento_conductor('12.345.678-5', '+56'),
            '12.345.678-5',
        )
        self.assertEqual(
            normalizar_documento_conductor('12345678-5', '+56'),
            '12345678-5',
        )

    def test_argentina_no_exige_formato_especifico(self):
        self.assertEqual(
            normalizar_documento_conductor('20-12345678-3', '+54'),
            '20-12345678-3',
        )
        self.assertEqual(normalizar_documento_conductor('20123456783', '+54'), '20123456783')

    def test_brasil_no_valida_checksum_cpf(self):
        self.assertEqual(
            normalizar_documento_conductor('123.456.789-09', '+55'),
            '123.456.789-09',
        )
        self.assertEqual(normalizar_documento_conductor('123.456.789-00', '+55'), '123.456.789-00')

    def test_backend_identifica_la_fila_temporal_invalida(self):
        filas = [
            {
                'recepcion_terramar': True,
                'tipo_operacion': 'RECEPCION',
                'transporte_a_cargo': 'Cliente',
                'telefono_codigo_pais': '+56',
                'conductor_rut': '12.345.678-5',
            },
            {
                'recepcion_terramar': True,
                'tipo_operacion': 'RECEPCION',
                'transporte_a_cargo': 'Cliente',
                'telefono_codigo_pais': '+56',
                'conductor_rut': '111.111.111-11',
            },
        ]

        with self.assertRaisesRegex(
            DocumentoConductorInvalido, r'Citación temporal 2: Documento del conductor no permitido'
        ):
            _normalizar_documentos_recepcion_terramar(filas)

    def test_modal_valida_antes_de_agregar_y_edita_el_mismo_indice(self):
        base = Path(__file__).resolve().parents[3]
        scripts = (
            base / 'apps/templates/home/PLANIFICACION/_etapa0_recepcion_scripts.html'
        ).read_text(encoding='utf-8')
        formulario = (
            base / 'apps/templates/home/PLANIFICACION/_etapa0_recepcion_terramar_form.html'
        ).read_text(encoding='utf-8')

        posicion_validacion = scripts.index(
            'validarDocumentoConductorRecepcionTerramar(rutConductor,codigoPais)'
        )
        posicion_agregar = scripts.index(
            'citacionesTemporales.push(citacionRecepcionTerramar)'
        )
        self.assertLess(posicion_validacion, posicion_agregar)
        self.assertIn('abrirEditarRecepcionTerramarTemporal(${index})', scripts)
        self.assertIn(
            'citacionesTemporales[indiceRecepcionTerramarEdicion]=citacionRecepcionTerramar',
            scripts,
        )
        self.assertIn('id="rt_documento_conductor_error"', formulario)
        self.assertIn('id="rt_documento_conductor_ayuda"', formulario)

