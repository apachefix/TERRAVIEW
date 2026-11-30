from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from apps.home.services import camion_patio_modalidad as modalidad
from apps.home import views


class ValidacionModalidadTransporteTests(SimpleTestCase):
    def _maestro(self, *socios):
        return patch.object(
            modalidad.SOCIONEGOCIO.objects,
            'filter',
            return_value=MagicMock(
                only=MagicMock(return_value=list(socios)),
            ),
        )

    def test_rechaza_null_vacio_espacios_y_desconocido(self):
        for valor in (None, '', '   ', 'OTRO'):
            resultado = modalidad.validar_modalidad_transporte(
                modalidad=valor,
                transportista_declarado='',
                empresa_id=1,
            )
            self.assertFalse(resultado.valido)
            self.assertEqual(resultado.codigo, 'MODALIDAD_TRANSPORTE_INVALIDA')

    def test_normaliza_los_dos_valores_canonicos(self):
        cliente = modalidad.validar_modalidad_transporte(
            modalidad=' cliente ', transportista_declarado='', empresa_id=1,
        )
        self.assertTrue(cliente.valido)
        self.assertEqual(cliente.modalidad, 'CLIENTE')

        socio = SimpleNamespace(id=7, SN_CRAZONSOCIAL='Transportes Muñoz')
        with self._maestro(socio):
            terramar = modalidad.validar_modalidad_transporte(
                modalidad=' terramar ',
                transportista_declarado='TRANSPORTES MUNOZ (76.000.000-1)',
                empresa_id=1,
            )
        self.assertTrue(terramar.valido)
        self.assertEqual(terramar.modalidad, 'TERRAMAR')
        self.assertEqual(terramar.transportista_id, 7)

    def test_terramar_exige_transportista_no_cliente_y_del_maestro(self):
        for transportista, codigo in (
            ('', 'TRANSPORTISTA_TERRAMAR_REQUERIDO'),
            ('CLIENTE', 'TRANSPORTISTA_TERRAMAR_REQUERIDO'),
            ('Transportista inexistente', 'TRANSPORTISTA_TERRAMAR_INVALIDO'),
        ):
            with self._maestro():
                resultado = modalidad.validar_modalidad_transporte(
                    modalidad='TERRAMAR',
                    transportista_declarado=transportista,
                    empresa_id=1,
                )
            self.assertFalse(resultado.valido)
            self.assertEqual(resultado.codigo, codigo)

    def test_coherencia_con_transportista_y_ruta_de_tarifa(self):
        socio = SimpleNamespace(id=7, SN_CRAZONSOCIAL='Transportes Uno')
        citacion = SimpleNamespace(
            TAR_NID_id=9,
            TAR_NID=SimpleNamespace(SN_NID_id=8, RUT_NID_id=12),
            RUT_NID_id=12,
            PRO_NID_id=7,
        )
        with self._maestro(socio):
            resultado = modalidad.validar_modalidad_transporte(
                modalidad='TERRAMAR',
                transportista_declarado='Transportes Uno',
                empresa_id=1,
                citacion=citacion,
                validar_coherencia=True,
            )
        self.assertFalse(resultado.valido)
        self.assertEqual(resultado.codigo, 'TRANSPORTISTA_NO_COINCIDE_TARIFA')

    def test_empresa_uno_exige_coherencia_con_proveedor_estructurado(self):
        socio = SimpleNamespace(id=7, SN_CRAZONSOCIAL='Transportes Uno')
        citacion = SimpleNamespace(
            TAR_NID_id=9,
            TAR_NID=SimpleNamespace(SN_NID_id=7, RUT_NID_id=12),
            RUT_NID_id=12,
            PRO_NID_id=8,
        )
        with self._maestro(socio):
            resultado = modalidad.validar_modalidad_transporte(
                modalidad='TERRAMAR',
                transportista_declarado='Transportes Uno',
                empresa_id=1,
                citacion=citacion,
                validar_coherencia=True,
            )
        self.assertFalse(resultado.valido)
        self.assertEqual(resultado.codigo, 'TRANSPORTISTA_NO_COINCIDE_PROVEEDOR')

    def test_cliente_supera_la_barrera_operacional_sin_transportista(self):
        camion = SimpleNamespace(
            transporte_a_cargo='CLIENTE',
            CPA_CTRANSPORTISTA_DECLARADO='',
            EP_NID_id=1,
            CI_NID=None,
        )

        resultado = modalidad.exigir_camion_patio_valido(camion)

        self.assertTrue(resultado.valido)
        self.assertEqual(camion.transporte_a_cargo, 'CLIENTE')


class PresentacionModalidadTransporteTests(SimpleTestCase):
    def test_revision_no_presenta_vacio_como_terramar(self):
        raiz = Path(__file__).resolve().parents[2]
        template = (raiz / 'templates/home/PLANIFICACION/pla_listone.html').read_text(
            encoding='utf-8',
        )
        self.assertIn('No informado / Requiere regularización', template)
        self.assertIn('>Seleccione...</option>', template)
        self.assertNotIn(
            "valores.transporte_a_cargo === 'CLIENTE' ? 'Cliente' : 'Terramar'",
            template,
        )

    def test_registro_y_edicion_tienen_opcion_vacia_explicita(self):
        raiz = Path(__file__).resolve().parents[2]
        registro = (raiz / 'templates/home/CAMION_PATIO/registrar.html').read_text(
            encoding='utf-8',
        )
        modal = (raiz / 'templates/home/CAMION_PATIO/patio_modal_js.html').read_text(
            encoding='utf-8',
        )
        self.assertIn('<option value=""', registro)
        self.assertIn('<option value=""', modal)
        self.assertNotIn("==='CLIENTE'?'CLIENTE':'TERRAMAR'", registro)


class BarrerasTransicionModalidadTests(SimpleTestCase):
    @staticmethod
    def _error():
        return modalidad.ModalidadTransporteInvalida(
            modalidad.ResultadoValidacionModalidad(
                False,
                'MODALIDAD_TRANSPORTE_INVALIDA',
                'Debe seleccionar quién está a cargo del transporte.',
            )
        )

    def test_asociacion_rechaza_antes_de_mutar_camion(self):
        empresa = SimpleNamespace(id=1)
        camion = SimpleNamespace(EP_NID_id=1, save=MagicMock())
        citacion = SimpleNamespace(EP_NID_id=1)
        with (
            patch.object(views, '_trazabilidad_guardia_multiple_sin_destino', return_value=None),
            patch.object(views, 'exigir_camion_patio_valido', side_effect=self._error()),
        ):
            with self.assertRaises(modalidad.ModalidadTransporteInvalida):
                views._asociar_camion_patio_a_citacion(
                    camion=camion,
                    citacion=citacion,
                    usuario=SimpleNamespace(),
                    empresa=empresa,
                    origen='MANUAL',
                )
        camion.save.assert_not_called()

    def test_salida_confirmada_no_actualiza_si_modalidad_es_invalida(self):
        queryset = MagicMock()
        queryset.__iter__.return_value = iter([
            SimpleNamespace(id=224, transporte_a_cargo=''),
        ])
        manager = MagicMock()
        manager.select_for_update.return_value.filter.return_value = queryset
        with (
            patch.object(views.CAMION_PATIO, 'objects', manager),
            patch.object(views, 'exigir_camion_patio_valido', side_effect=self._error()),
        ):
            with self.assertRaises(modalidad.ModalidadTransporteInvalida):
                views._cerrar_ciclo_camion_patio(SimpleNamespace(id=38907), None)
        queryset.update.assert_not_called()

    def test_termino_rechaza_antes_de_cerrar_log_de_etapa(self):
        citacion = SimpleNamespace(
            ETAPA_ACTUAL=SimpleNamespace(id=10),
            ETAPA_SIGUIENTE=None,
        )
        with (
            patch.object(views, 'exigir_citacion_camiones_validos', side_effect=self._error()),
            patch.object(views.ETAPA_LOG.objects, 'get_or_create') as crear_log,
        ):
            with self.assertRaises(modalidad.ModalidadTransporteInvalida):
                views.avanzar_citacion_a_siguiente_etapa(citacion)
        crear_log.assert_not_called()
