import json
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from apps.home import views
from apps.home.models import (
    CAMPO, CITACION_DOCUMENTO, DATO_OPERACION, EMPRESA, ETAPA,
    PERFIL, PERFIL_USUARIO, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.tests.test_iniciar_proforma import IniciarProformaFixtureMixin


class ProformaDocumentosLecturaTests(IniciarProformaFixtureMixin, TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.crear_datos_base()
        self.assertEqual(self.empresa.pk, 1)
        self.empresa.EP_CRAZONSOCIAL = 'TERRAMAR CHILE'
        self.empresa.save(update_fields=['EP_CRAZONSOCIAL'])
        self.citacion.SC_NID.SE_CCODIGO = 'RECEPCION_TERRAMAR'
        self.citacion.SC_NID.save(update_fields=['SE_CCODIGO'])
        self.citacion.CI_CESTADO = 'TERMINADO'
        self.citacion.save(update_fields=['CI_CESTADO'])
        SYSLOGGER.objects.create(
            US_NID=self.user, EP_NID=self.empresa,
            LOG_FFECHAREGISTRO=timezone.now(), LOG_CMODULO='TEST',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CDESCRIPCION='Ingreso habilitado para prueba documental',
            LOG_CADD1=str(self.citacion.pk),
        )

        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.raiz = Path(temporal.name)
        ajuste_media = override_settings(MEDIA_ROOT=temporal.name)
        ajuste_media.enable()
        self.addCleanup(ajuste_media.disable)
        ajuste_tickets = patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', temporal.name)
        ajuste_tickets.start()
        self.addCleanup(ajuste_tickets.stop)

        self.etapa = ETAPA.objects.create(
            EP_NID=self.empresa, ET_CTIPO='OPERACION',
            ET_CCODIGO='DOC', ET_CNOMBRE='Documentación', ET_NCANTIDADMAXIMA=1,
        )
        self.documentos = []
        self._crear_guia()
        self._crear_ticket('ENT')
        self._crear_ticket('SAL')
        self._crear_timbrados()
        self._autenticar(self.user, self.empresa.pk)

    def _autenticar(self, user, empresa_id):
        self.client.force_login(user)
        session = self.client.session
        session['empresa_id'] = empresa_id
        session.save()

    def _archivo(self, nombre, contenido):
        ruta = self.raiz / nombre
        ruta.write_bytes(contenido)
        return ruta

    def _dato(self, codigo, valor):
        campo = CAMPO.objects.create(
            EP_NID=self.empresa, CA_CTIPO='TEXTO',
            CA_CCODIGO=codigo, CA_CETIQUETA=codigo,
        )
        return DATO_OPERACION.objects.create(
            US_NID=self.user, EP_NID=self.empresa,
            SC_NID=self.citacion.SC_NID, ET_NID=self.etapa,
            CAMP_NID=campo, CI_NID=self.citacion, DO_CVALOR=valor,
        )

    def _crear_guia(self):
        original = self._archivo('guia.pdf', b'guia original')
        documento = CITACION_DOCUMENTO.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa,
            CD_CTIPO='GUIA', CD_CRUTA_ARCHIVO=str(original),
            CD_CNOMBRE_ARCHIVO=original.name, US_SUBE_NID=self.user,
        )
        self.documentos.append(('GUIA', 'CITACION_DOCUMENTO', documento.pk, original))

    def _crear_ticket(self, tipo):
        original = self._archivo(f'COM_{tipo}_TEST.pdf', f'ticket {tipo}'.encode())
        dato = self._dato(f'OP_TICKET_PESAJE_{tipo}', json.dumps({
            'ruta_real_pdf': str(original), 'nombre_archivo_pdf': original.name,
            'folio': f'100-{tipo}', 'peso_neto': 1000,
        }))
        self.documentos.append((f'TICKET PESAJE {"ENTRADA" if tipo == "ENT" else "SALIDA"}',
                                'TICKET_PESAJE', dato.pk, original))

    def _crear_timbrados(self):
        registros = []
        for tipo, origen, source_id, original in self.documentos:
            if tipo == 'TICKET PESAJE ENTRADA':
                continue
            timbrado = self._archivo(f'{tipo.replace(" ", "_").lower()}_timbrado.pdf',
                                     f'timbrado {tipo}'.encode())
            registros.append({
                'source_ref': f'{origen}:{source_id}',
                'key': views._clave_documento_terramar(origen, source_id),
                'source_hash': views.sha256_archivo(str(original)),
                'stamp_version': views.STAMP_VERSION,
                'codigo_validacion': f'VALIDO-{source_id}',
                'stamped_path': str(timbrado),
                'stamped_name': timbrado.name,
                'estado': 'TIMBRADO',
            })
        self._dato('OP_TIMBRADO_TERRAMAR', json.dumps({'documentos': registros}))

    def _url_documento(self, origen, source_id, accion='descargar'):
        clave = views._clave_documento_terramar(origen, source_id)
        return reverse('ajax_operacion_planta_documento_terramar',
                       args=[self.citacion.pk, clave]) + (
            f'?version=timbrado&accion={accion}&_empresa_id=1'
        )

    def test_proformas_abre_y_descarga_guia_y_ambos_tickets_timbrados(self):
        detalle = self.client.get(
            reverse('proforma_terramar_citacion_operacional', args=[self.citacion.pk]),
            {'_empresa_id': 1},
        )
        self.assertEqual(detalle.status_code, 200)
        self.assertTemplateUsed(detalle, 'home/PROFORMA/proforma_terramar_citacion_detalle.html')
        for tipo, origen, source_id, _ in self.documentos:
            with self.subTest(tipo=tipo):
                if tipo == 'TICKET PESAJE ENTRADA':
                    url = reverse('ajax_operacion_planta_descargar_ticket_pesaje')
                    self.assertIn(
                        f'{url}?dato_id={source_id}',
                        [item['url'] for item in detalle.context['documentos']],
                    )
                    respuesta = self.client.get(url, {
                        'dato_id': source_id, '_empresa_id': 1,
                    })
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertTrue(respuesta['Content-Disposition'].startswith('attachment'))
                    respuesta.close()
                else:
                    self.assertIn(
                        self._url_documento(origen, source_id).split('&_empresa_id')[0],
                        [item['url'] for item in detalle.context['documentos']],
                    )
                    for accion in ('ver', 'descargar'):
                        respuesta = self.client.get(self._url_documento(origen, source_id, accion))
                        self.assertEqual(respuesta.status_code, 200)
                        self.assertEqual(
                            respuesta['Content-Disposition'].startswith('attachment'),
                            accion == 'descargar',
                        )
                        respuesta.close()

    def test_operacion_planta_conserva_acceso_a_ticket(self):
        operador = get_user_model().objects.create_user(username='operador_docs')
        USERS_EMPRESA.objects.create(US_NID=operador, EP_NID=self.empresa)
        perfil = PERFIL.objects.create(
            US_NID=operador, PR_CCODIGO='OPERADOR ROMANA',
            PR_CNOMBRE='Operador Romana', PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=operador, PR_NID=perfil, PE_BHABILITADO=True,
        )
        self._autenticar(operador, 1)
        _, _, dato_id, _ = self.documentos[1]
        respuesta = self.client.get(
            reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
            {'dato_id': dato_id, '_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 200)
        respuesta.close()
        _, origen, source_id, _ = self.documentos[0]
        guia = self.client.get(self._url_documento(origen, source_id))
        self.assertEqual(guia.status_code, 200)
        guia.close()

    def test_asistente_bodega_terramar_descarga_tickets_entrada_y_salida(self):
        asistente = get_user_model().objects.create_user(username='bodega_documentos_test')
        USERS_EMPRESA.objects.create(US_NID=asistente, EP_NID=self.empresa)
        perfil = PERFIL.objects.create(
            US_NID=self.user, PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega', PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=asistente, PR_NID=perfil, PE_BHABILITADO=True,
        )
        self._autenticar(asistente, self.empresa.pk)

        for tipo, origen, dato_id, _ in self.documentos:
            if origen != 'TICKET_PESAJE':
                continue
            with self.subTest(tipo=tipo):
                respuesta = self.client.get(
                    reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
                    {'dato_id': dato_id, '_empresa_id': self.empresa.pk},
                )
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta['Content-Type'], 'application/pdf')
                respuesta.close()

    def test_asistente_bodega_sin_empresa_de_citacion_no_descarga_ticket(self):
        otra_empresa = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='Otra empresa', EP_CRUT=f'OTRA-BODEGA-{self.token}',
            EP_CBASEDATOS='db_otra', EP_CUSUARIOSBD='db_user', EP_CPORT='5432',
        )
        asistente = get_user_model().objects.create_user(username='bodega_otra_empresa_test')
        USERS_EMPRESA.objects.create(US_NID=asistente, EP_NID=otra_empresa)
        perfil = PERFIL.objects.create(
            US_NID=self.user, PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega', PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=asistente, PR_NID=perfil, PE_BHABILITADO=True,
        )
        self._autenticar(asistente, otra_empresa.pk)
        _, _, dato_id, _ = self.documentos[1]

        respuesta = self.client.get(
            reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
            {'dato_id': dato_id, '_empresa_id': otra_empresa.pk},
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_guia_sin_timbrar_usa_ruta_protegida(self):
        DATO_OPERACION.objects.filter(
            CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO='OP_TIMBRADO_TERRAMAR',
        ).delete()
        _, origen, source_id, _ = self.documentos[0]
        url = reverse('ajax_operacion_planta_documento_terramar', args=[
            self.citacion.pk, views._clave_documento_terramar(origen, source_id),
        ]) + '?version=original&accion=descargar'
        detalle = self.client.get(
            reverse('proforma_terramar_citacion_operacional', args=[self.citacion.pk]),
            {'_empresa_id': 1},
        )
        self.assertEqual(detalle.status_code, 200)
        self.assertIn(url, [item['url'] for item in detalle.context['documentos']])
        respuesta = self.client.get(url + '&_empresa_id=1')
        self.assertEqual(respuesta.status_code, 200)
        respuesta.close()

        usuario = get_user_model().objects.create_user(username='sin_permiso_guia')
        USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=self.empresa)
        self._autenticar(usuario, 1)
        self.assertEqual(self.client.get(url + '&_empresa_id=1').status_code, 403)

    def test_usuario_sin_permiso_y_empresa_incorrecta_son_rechazados(self):
        usuario = get_user_model().objects.create_user(username='sin_permiso_docs')
        USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=self.empresa)
        _, origen, source_id, _ = self.documentos[0]
        self._autenticar(usuario, 1)
        self.assertEqual(self.client.get(self._url_documento(origen, source_id)).status_code, 403)
        _, _, ticket_id, _ = self.documentos[1]
        self.assertEqual(self.client.get(
            reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
            {'dato_id': ticket_id, '_empresa_id': 1},
        ).status_code, 403)

        otra_empresa = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='Otra empresa', EP_CRUT=f'OTRA-{self.token}',
            EP_CBASEDATOS='db_otra', EP_CUSUARIOSBD='db_user', EP_CPORT='5432',
        )
        USERS_EMPRESA.objects.create(US_NID=self.user, EP_NID=otra_empresa)
        self._autenticar(self.user, otra_empresa.pk)
        self.assertEqual(self.client.get(
            reverse('ajax_operacion_planta_documento_terramar', args=[
                self.citacion.pk, views._clave_documento_terramar(origen, source_id),
            ]),
            {'version': 'timbrado', '_empresa_id': otra_empresa.pk},
        ).status_code, 403)
        self.assertIn(self.client.get(
            reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
            {'dato_id': ticket_id, '_empresa_id': otra_empresa.pk},
        ).status_code, {403, 404})

    def test_documento_inexistente_responde_404_sin_rutas_locales(self):
        respuesta = self.client.get(
            reverse('ajax_operacion_planta_documento_terramar',
                    args=[self.citacion.pk, 'clave-inexistente']),
            {'version': 'timbrado', '_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn(str(self.raiz), respuesta.content.decode())
