import json
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO,
    CAMION_PATIO,
    CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CAMPO,
    CITACION,
    CITACION_DETALLE_OPERACIONAL,
    CITACION_DOCUMENTO,
    CITACION_RECEPCION_TERRAMAR_DETALLE,
    DATO_OPERACION,
    EMPRESA,
    ETAPA,
    ETAPA_LOG,
    OPERACION_PLANTA_LOG,
    PLANIFICACION,
    SECUENCIA,
    SYSLOGGER,
)


class EliminarCitacionPlanificadaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        usuario_model = get_user_model()
        cls.usuario = usuario_model.objects.create_superuser(
            username='planificador_delete_test',
            email='planificador-delete@example.com',
            password='test',
        )
        cls.terramar = EMPRESA.objects.create(
            id=1,
            EP_CRAZONSOCIAL='Terramar Chile',
            EP_CRUT='1-9',
            EP_CBASEDATOS='TEST_TERRAMAR',
            EP_CUSUARIOSBD='test',
            EP_CPORT='30015',
        )
        cls.sbh = EMPRESA.objects.create(
            id=2,
            EP_CRAZONSOCIAL='Aceites SBH',
            EP_CRUT='2-7',
            EP_CBASEDATOS='TEST_SBH',
            EP_CUSUARIOSBD='test',
            EP_CPORT='30015',
        )
        cls.etapas = {}
        cls.planes = {}
        cls.secuencias = {}

    def setUp(self):
        self.factory = RequestFactory()

    def crear_citacion(self, *, empresa=None, tipo='RECEPCION', codigo=None):
        empresa = empresa or self.terramar
        codigo = codigo or (
            'RECEPCION_TERRAMAR' if tipo == 'RECEPCION' else 'DESPACHO_TERRAMAR'
        )
        llave = (empresa.pk, tipo, codigo)
        if llave not in self.secuencias:
            self.secuencias[llave] = SECUENCIA.objects.create(
                US_NID=self.usuario,
                EP_NID=empresa,
                SE_CTIPO=tipo,
                SE_CCODIGO=codigo,
                SE_CNOMBRE=codigo,
                SE_BHABILITADO=True,
            )
            calendario = CALENDARIO.objects.create(
                US_NID=self.usuario,
                EP_NID=empresa,
                CA_CNOMBRE=f'{codigo} test',
                CA_NDIA=19,
                CA_NMES=10,
                CA_NANO=2026,
                CA_NCANTIDADCUPOS=20,
            )
            self.planes[llave] = PLANIFICACION.objects.create(
                US_NID=self.usuario,
                EP_NID=empresa,
                CAL_NID=calendario,
                PL_CTIPOCUPO=tipo,
                PL_FFECHAREGISTRO=timezone.now(),
                PL_NCANTIDADCUPOS=20,
            )
        estado = 'Insumo Programado' if tipo == 'RECEPCION' else 'Despacho Programado'
        return CITACION.objects.create(
            US_NID=self.usuario,
            EP_NID=empresa,
            PL_NID=self.planes[llave],
            SC_NID=self.secuencias[llave],
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=CITACION.objects.count() + 1,
            CI_CTIPO=tipo,
            CI_CESTADO=estado,
        )

    def etapa(self, empresa):
        if empresa.pk not in self.etapas:
            self.etapas[empresa.pk] = ETAPA.objects.create(
                US_NID=self.usuario,
                EP_NID=empresa,
                ET_CTIPO='OPERACION',
                ET_CCODIGO=f'PLANIFICACION_{empresa.pk}',
                ET_CNOMBRE='Planificacion',
                ET_NCANTIDADMAXIMA=20,
                ET_BHABILITADO=True,
            )
        return self.etapas[empresa.pk]

    def agregar_dato(self, citacion, codigo, valor='valor'):
        campo = CAMPO.objects.create(
            US_NID=self.usuario,
            EP_NID=citacion.EP_NID,
            CA_CTIPO='TEXTO',
            CA_CCODIGO=codigo,
            CA_CETIQUETA=codigo,
            CA_BHABILITADO=True,
        )
        return DATO_OPERACION.objects.create(
            US_NID=self.usuario,
            EP_NID=citacion.EP_NID,
            SC_NID=citacion.SC_NID,
            ET_NID=self.etapa(citacion.EP_NID),
            CAMP_NID=campo,
            CI_NID=citacion,
            DO_FFECHAREGISTRO=timezone.now(),
            DO_CVALOR=valor,
        )

    def crear_camion_patio(self, *, empresa=None, citacion=None, patente='AA1111'):
        empresa = empresa or self.terramar
        return CAMION_PATIO.objects.create(
            EP_NID=empresa,
            CI_NID=citacion,
            CPA_CPATENTE=patente,
            CPA_CNOMBRE_CONDUCTOR='Conductor Test',
            CPA_CTIPO_DOCUMENTO=CAMION_PATIO.TIPO_DOCUMENTO_GUIA_DESPACHO,
            CPA_CESTADO=(
                CAMION_PATIO.ESTADO_ASOCIADO_CITACION
                if citacion else CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION
            ),
            US_GUARDIA_ID=self.usuario,
            US_ASOCIA_ID=self.usuario if citacion else None,
            CPA_FFECHAASOCIACION=timezone.now() if citacion else None,
        )

    def eliminar(self, citacion_id, empresa_id=1):
        request = self.factory.post(
            f'/cit_delete/{citacion_id}',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=empresa_id):
            return views.CITACION_DELETE(request, citacion_id)

    def assert_eliminada(self, citacion, empresa_id=1):
        response = self.eliminar(citacion.pk, empresa_id)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['success'])
        self.assertFalse(CITACION.objects.filter(pk=citacion.pk).exists())

    def assert_bloqueada(self, citacion):
        response = self.eliminar(citacion.pk, citacion.EP_NID_id)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            json.loads(response.content)['message'],
            'No se puede eliminar: la citación ya tiene avance operativo.',
        )
        self.assertTrue(CITACION.objects.filter(pk=citacion.pk).exists())

    def test_recepcion_terramar_etapa_cero_y_ruta_planificada_se_elimina(self):
        citacion = self.crear_citacion()
        CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=citacion,
            EP_NID=self.terramar,
            US_NID=self.usuario,
            CDO_CORIGEN='planificacion',
            CDO_CINSUMO='Producto SAP',
        )
        for codigo in views.CODIGOS_DATO_PLANIFICACION_ELIMINABLES:
            self.agregar_dato(citacion, codigo)
        SYSLOGGER.objects.create(
            US_NID=self.usuario,
            EP_NID=self.terramar,
            LOG_CMODULO='PLANIFICACION',
            LOG_COPERACION=views.SYSLOGGER_OP_ASIGNA_RUTA_PLANIF,
            LOG_CADD1=str(citacion.pk),
        )

        self.assertIsNone(views.evidencia_avance_real_para_eliminar_citacion(citacion))
        self.assert_eliminada(citacion)

    def test_texto_estado_planificacion_no_es_avance_por_si_solo(self):
        citacion = self.crear_citacion()
        citacion.CI_CESTADO = 'Planificación'
        citacion.save(update_fields=['CI_CESTADO'])
        self.assert_eliminada(citacion)

    def test_despacho_terramar_recien_planificado_se_elimina(self):
        citacion = self.crear_citacion(tipo='DESPACHO')
        self.agregar_dato(citacion, 'PLAN_CLIENTE_SAP', 'Cliente SAP')
        self.assert_eliminada(citacion)

    def test_camion_misma_patente_sin_asociacion_no_bloquea(self):
        citacion = self.crear_citacion()
        CITACION_RECEPCION_TERRAMAR_DETALLE.objects.create(
            CI_NID=citacion,
            EP_NID=self.terramar,
            US_NID=self.usuario,
            RTD_CBODEGA='T1',
            RTD_CTRANSPORTE_A_CARGO='Terramar',
            RTD_CPATENTE='AA1111',
        )
        camion = self.crear_camion_patio(patente='AA1111')

        self.assert_eliminada(citacion)
        self.assertTrue(CAMION_PATIO.objects.filter(pk=camion.pk).exists())

    def test_camion_patio_asociado_bloquea(self):
        citacion = self.crear_citacion()
        self.crear_camion_patio(citacion=citacion)
        self.assertEqual(
            views.evidencia_avance_real_para_eliminar_citacion(citacion)['tipo'],
            'camion_patio',
        )
        self.assert_bloqueada(citacion)

    def test_match_de_guardia_sin_asociacion_directa_bloquea(self):
        citacion = self.crear_citacion()
        camion = self.crear_camion_patio()
        CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
            CPA_NID=camion,
            CI_NID=citacion,
            PL_NID=citacion.PL_NID,
            EP_NID=self.terramar,
            CPTR_CPATENTE_CONSULTADA=camion.CPA_CPATENTE,
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH',
            CPTR_BCARGADO_DESDE_PLANIFICACION=True,
            CPTR_CPATENTE_PLANIFICADA=camion.CPA_CPATENTE,
            CPTR_CPATENTE_LLEGADA=camion.CPA_CPATENTE,
            US_NID=self.usuario,
            CPTR_FFECHACONSULTA=timezone.now(),
        )
        self.assertEqual(
            views.evidencia_avance_real_para_eliminar_citacion(citacion)['tipo'],
            'trazabilidad_guardia',
        )
        self.assert_bloqueada(citacion)

    def test_fecha_inicio_bloquea(self):
        citacion = self.crear_citacion()
        citacion.CI_FFECHAINICIO = timezone.now()
        citacion.save(update_fields=['CI_FFECHAINICIO'])
        self.assert_bloqueada(citacion)

    def test_operacion_planta_iniciada_bloquea(self):
        citacion = self.crear_citacion()
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.usuario,
            EP_NID=self.terramar,
            PL_NID=citacion.PL_NID,
            CI_NID=citacion,
            OPL_CPASO='PESAJE_ENTRADA',
            OPL_CPERFIL_RESPONSABLE='OPERADOR',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
        )
        self.assert_bloqueada(citacion)

    def test_etapa_operacional_iniciada_bloquea(self):
        citacion = self.crear_citacion()
        ETAPA_LOG.objects.create(
            CI_NID=citacion,
            EP_NID=self.terramar,
            SC_NID=citacion.SC_NID,
            ET_NID=self.etapa(self.terramar),
            US_INICIO_ID=self.usuario,
            EL_FFECHAINICIO=timezone.now(),
        )
        self.assert_bloqueada(citacion)

    def test_dato_operacional_critico_bloquea(self):
        citacion = self.crear_citacion()
        self.agregar_dato(citacion, 'ING_PATENTE', 'AA1111')
        self.assertEqual(
            views.evidencia_avance_real_para_eliminar_citacion(citacion)['tipo'],
            'dato_operacion',
        )
        self.assert_bloqueada(citacion)

    def test_documento_dependiente_bloquea(self):
        citacion = self.crear_citacion()
        CITACION_DOCUMENTO.objects.create(
            CI_NID=citacion,
            EP_NID=self.terramar,
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA,
            CD_CRUTA_ARCHIVO='documentos/guia.pdf',
            CD_CNOMBRE_ARCHIVO='guia.pdf',
            US_SUBE_NID=self.usuario,
        )
        self.assert_bloqueada(citacion)

    def test_bodega_externa_sin_avance_se_elimina(self):
        citacion = self.crear_citacion(
            tipo='DESPACHO',
            codigo='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
        )
        self.agregar_dato(citacion, 'PLAN_CLIENTE_SAP', 'Cliente Bodega')
        self.assert_eliminada(citacion)

    def test_empresa_dos_sin_avance_conserva_regla_estructural(self):
        citacion = self.crear_citacion(
            empresa=self.sbh,
            codigo='RECEPCION_ESTANQUE_SBH',
        )
        self.agregar_dato(citacion, 'PLAN_CONTRATO_SAP', '4500001')
        self.assert_eliminada(citacion, empresa_id=2)

    def test_doble_intento_es_seguro_y_endpoint_bloquea_fila(self):
        citacion = self.crear_citacion()
        citacion_id = citacion.pk
        primera = self.eliminar(citacion_id)
        segunda = self.eliminar(citacion_id)

        self.assertEqual(primera.status_code, 200)
        self.assertEqual(segunda.status_code, 404)
        fuente = Path('apps/home/views.py').read_text(encoding='utf-8')
        bloque = fuente[fuente.index('def CITACION_DELETE'):fuente.index('def CITACION_INICIAR_SECUENCIA')]
        self.assertIn("CITACION.objects.select_for_update(of=('self',))", bloque)
        self.assertLess(
            bloque.index("CITACION.objects.select_for_update(of=('self',))"),
            bloque.index('evidencia_avance_real_para_eliminar_citacion(citacion)'),
        )

