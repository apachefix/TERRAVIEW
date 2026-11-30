import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from apps.home import views


class OperacionPlantaDocumentosAdjuntosTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(
            id=38817,
            EP_NID=SimpleNamespace(id=2),
        )
        self.usuario = SimpleNamespace(username='operacion')

    def documento_citacion(self, *, documento_id=162, ruta='camiones_patio/2/VDDS10/78334.pdf'):
        return SimpleNamespace(
            id=documento_id,
            DO_NID_id=None,
            CD_CRUTA_ARCHIVO=ruta,
            CD_CNOMBRE_ARCHIVO=os.path.basename(ruta),
            CD_FFECHASUBIDA=timezone.now(),
            US_SUBE_NID_id=1,
            US_SUBE_NID=self.usuario,
            get_CD_CTIPO_display=lambda: 'Guía',
        )

    def adjunto_patio(self, *, adjunto_id=120, ruta='camiones_patio/2/VDDS10/78334.pdf'):
        return SimpleNamespace(
            id=adjunto_id,
            CPA_FARCHIVO=SimpleNamespace(name=ruta),
            CPA_FFECHACARGA=timezone.now(),
            US_CARGA_ID_id=1,
            US_CARGA_ID=self.usuario,
            get_CPA_CTIPO_DOCUMENTO_display=lambda: 'Otro',
        )

    def test_documento_directo_de_citacion_se_muestra(self):
        resultado = views.documentos_revision_camion(
            self.citacion,
            [],
            documentos_citacion=[self.documento_citacion()],
            adjuntos_patio=[],
        )

        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]['origen'], 'CITACION_DOCUMENTO')
        self.assertEqual(resultado[0]['nombre_archivo'], '78334.pdf')
        self.assertIn('/descargar/', resultado[0]['download_url'])

    def test_adjunto_solo_en_patio_se_muestra(self):
        resultado = views.documentos_revision_camion(
            self.citacion,
            [],
            documentos_citacion=[],
            adjuntos_patio=[self.adjunto_patio()],
        )

        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]['origen'], 'CAMION_PATIO_ADJUNTO')
        self.assertEqual(resultado[0]['etapa'], 'Ingreso de camión')
        self.assertTrue(resultado[0]['download_url'].endswith('?download=1'))

    def test_misma_ruta_en_citacion_y_patio_no_se_duplica(self):
        resultado = views.documentos_revision_camion(
            self.citacion,
            [],
            documentos_citacion=[self.documento_citacion()],
            adjuntos_patio=[self.adjunto_patio()],
        )

        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]['origen'], 'CITACION_DOCUMENTO')

    def test_mismo_nombre_con_rutas_distintas_no_se_mezcla(self):
        resultado = views.documentos_revision_camion(
            self.citacion,
            [],
            documentos_citacion=[self.documento_citacion(ruta='expediente/78334.pdf')],
            adjuntos_patio=[self.adjunto_patio(ruta='camiones_patio/2/VDDS10/78334.pdf')],
        )

        self.assertEqual(len(resultado), 2)

    def test_dos_camiones_misma_patente_solo_resuelve_el_asociado_por_fk(self):
        with patch.object(views.CITACION_DOCUMENTO.objects, 'select_related') as documentos, patch.object(
            views.CAMION_PATIO_ADJUNTO.objects, 'select_related'
        ) as adjuntos:
            documentos.return_value.filter.return_value.order_by.return_value = []
            adjuntos.return_value.filter.return_value.order_by.return_value = []

            views.documentos_revision_camion(self.citacion, [])

        filtros = adjuntos.return_value.filter.call_args.kwargs
        self.assertEqual(filtros['CPA_NID__CI_NID'], self.citacion)
        self.assertEqual(filtros['CPA_NID__EP_NID'], self.citacion.EP_NID)
        self.assertFalse(any('PATENTE' in clave for clave in filtros))

    def test_operacion_planta_puede_descargar_adjunto_patio_asociado(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf') as archivo:
            archivo.write(b'%PDF-1.4')
            ruta = archivo.name
        adjunto = SimpleNamespace(
            CPA_NID=SimpleNamespace(CI_NID_id=38817),
            CPA_FARCHIVO=SimpleNamespace(path=ruta, name='camiones_patio/2/VDDS10/78334.pdf'),
        )
        request = RequestFactory().get('/camiones-patio/adjunto/120/')
        request.user = self.usuario

        def respuesta(archivo_abierto, **_kwargs):
            archivo_abierto.close()
            return HttpResponse('ok')

        try:
            with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
                views.CAMION_PATIO_ADJUNTO.objects, 'select_related'
            ) as manager, patch.object(
                views, 'usuario_puede_modificar_camion_patio_objeto', return_value=False
            ), patch.object(
                views, 'usuario_puede_revisar_no_planificado_patio', return_value=False
            ), patch.object(
                views, 'usuario_puede_acceder_operacion_planta_empresa', return_value=True
            ) as acceso_operacion, patch.object(
                views, '_archivo_adjunto_patio_disponible', return_value=True
            ), patch.object(views, 'FileResponse', side_effect=respuesta):
                manager.return_value.get.return_value = adjunto
                response = views.CAMION_PATIO_ADJUNTO_VER(request, 120)

            self.assertEqual(response.status_code, 200)
            acceso_operacion.assert_called_once_with(self.usuario, 2)
        finally:
            os.unlink(ruta)

    def test_template_expone_tipo_y_origen(self):
        template = Path(
            'apps/templates/home/CITACION/operacion_planta.html'
        ).read_text(encoding='utf-8')
        self.assertIn('<th>Archivo</th><th>Tipo</th><th>Origen</th><th>Etapa</th>', template)
        self.assertIn('documento.origen_label', template)

