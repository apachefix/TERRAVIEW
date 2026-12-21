"""Archivo administrativo de citaciones, separado del cierre operacional."""

import logging
import re
from urllib.parse import parse_qs, urlsplit

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.home.models import (
    ARCHIVO_CITACION_USUARIO_EMPRESA, CAMION_PATIO, CAMION_PATIO_NO_PLANIFICADO,
    CAMION_PATIO_TRAZABILIDAD_PLANIFICACION, CITACION, CITACION_ARCHIVO,
    CITACION_DESPACHO_CARGA, CITACION_DESPACHO_DETALLE,
    CITACION_DETALLE_OPERACIONAL, CITACION_RECEPCION_TERRAMAR_DETALLE,
    DATO_OPERACION, DESPACHO_SERVICIO_DETALLE, ESTANQUE_RESERVA,
    NOTIFICACION, PERFIL_USUARIO, PERMISO, RECEPCION_SERVICIO_DETALLE,
    SYSLOGGER, USERS_EMPRESA,
)


logger = logging.getLogger(__name__)
PERMISO_ARCHIVO_FORZADO = 'ARCHIVAR_CITACION_FORZADA'
ESTADOS_CANCELABLES = frozenset((*CAMION_PATIO.ESTADOS_ACTIVOS, CAMION_PATIO.ESTADO_EN_REVISION_RECEPCION))


def citacion_operable(citacion):
    return bool(
        citacion
        and getattr(citacion, 'CI_BHABILITADO', True)
        and not getattr(citacion, 'CI_BARCHIVADO', False)
    )


def usuario_puede_archivar_citacion(user, empresa_id):
    if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return False
    try:
        empresa_id = int(empresa_id)
    except (TypeError, ValueError):
        return False
    cache = getattr(user, '_archivo_forzado_permiso_por_empresa', None)
    if cache is None:
        cache = {}
        user._archivo_forzado_permiso_por_empresa = cache
    if empresa_id in cache:
        return cache[empresa_id]
    if not USERS_EMPRESA.objects.filter(US_NID=user, EP_NID_id=empresa_id).exists():
        cache[empresa_id] = False
        return False
    perfiles = PERFIL_USUARIO.objects.filter(
        US_NID=user, PE_BHABILITADO=True, PR_NID__PR_BHABILITADO=True,
    ).values('PR_NID_id')
    autorizado = PERMISO.objects.filter(
        PR_NID_id__in=perfiles,
        PE_BHABILITADO=True,
        VI_NID__VI_CCODIGO=PERMISO_ARCHIVO_FORZADO,
        VI_NID__VI_BHABILITADO=True,
    ).exists()
    if not autorizado:
        autorizado = ARCHIVO_CITACION_USUARIO_EMPRESA.objects.filter(
            US_NID=user, EP_NID_id=empresa_id, habilitado=True,
        ).exists()
    cache[empresa_id] = autorizado
    return autorizado


def _referencias_sap(citacion):
    """Lee exclusivamente referencias persistidas; nunca consulta ni escribe en SAP."""
    referencias = {}
    detalle = CITACION_DETALLE_OPERACIONAL.objects.filter(CI_NID=citacion).first()
    if detalle and detalle.CDO_CDOCENTRY:
        referencias['pedido_docentry'] = detalle.CDO_CDOCENTRY
    despacho = CITACION_DESPACHO_DETALLE.objects.filter(CI_NID=citacion).first()
    if despacho:
        for campo, clave in (
            ('CDD_CSAP_DRAFT_DOCENTRY', 'draft_docentry'),
            ('CDD_CSAP_DRAFT_DOCNUM', 'draft_docnum'),
            ('CDD_CSAP_UPDATE_DOCENTRY', 'update_docentry'),
        ):
            valor = str(getattr(despacho, campo, '') or '').strip()
            if valor:
                referencias[clave] = valor
    carga = CITACION_DESPACHO_CARGA.objects.filter(CI_NID=citacion).first()
    if carga:
        drafts = []
        for acuerdo in carga.acuerdos.select_related('draft').all():
            try:
                draft = acuerdo.draft
            except Exception:
                continue
            if draft.docentry or draft.docnum:
                drafts.append({'docentry': draft.docentry, 'docnum': draft.docnum})
        if drafts:
            referencias['drafts_despacho'] = drafts
    # Los estados de recepción se reconstruyen desde OPERACION_PLANTA_LOG local.
    try:
        from apps.integrations.sap_b1.sap_recepcion import (
            get_goods_receipt_draft_guide_status, get_goods_receipt_draft_status,
        )
        for clave, resolver in (
            ('draft_recepcion', get_goods_receipt_draft_status),
            ('draft_guia_recepcion', get_goods_receipt_draft_guide_status),
        ):
            estado = resolver(citacion)
            if estado.get('docentry') or estado.get('docnum'):
                referencias[clave] = {
                    'docentry': estado.get('docentry'), 'docnum': estado.get('docnum'),
                }
    except Exception:
        logger.exception('No se pudieron leer referencias SAP locales de citación %s', citacion.id)
    return referencias


def _patente_citacion(citacion, camiones):
    for camion in camiones:
        if camion.CPA_CPATENTE:
            return camion.CPA_CPATENTE
    for modelo, campo in (
        (CITACION_DESPACHO_DETALLE, 'CDD_CPATENTE'),
        (CITACION_RECEPCION_TERRAMAR_DETALLE, 'RTD_CPATENTE'),
        (RECEPCION_SERVICIO_DETALLE, 'RSD_CPATENTE'),
        (DESPACHO_SERVICIO_DETALLE, 'DSD_CPATENTE'),
    ):
        fila = modelo.objects.filter(CI_NID=citacion).first()
        if fila and getattr(fila, campo, None):
            return str(getattr(fila, campo)).strip()
    dato = DATO_OPERACION.objects.filter(
        CI_NID=citacion, CAMP_NID__CA_CCODIGO='ING_PATENTE',
    ).order_by('-id').first()
    return str((dato.DO_CVALOR if dato else '') or (citacion.CA_NID.CAM_CPATENTE if citacion.CA_NID_id else '') or '').strip()


def _notificacion_corresponde(citacion, notificacion):
    """Evita resolver avisos de otra citación de la misma planificación."""
    try:
        partes = urlsplit(str(notificacion.NOT_CURL or ''))
    except ValueError:
        logger.warning(
            'URL invalida en notificacion %s al archivar citacion %s',
            getattr(notificacion, 'pk', None), citacion.id,
        )
        return False
    ruta = partes.path.rstrip('/')
    parametros = parse_qs(partes.query)
    identificadores = parametros.get('citacion', []) + parametros.get('citacion_id', [])
    if identificadores:
        if ruta.startswith('/pla_listone/') and ruta != f'/pla_listone/{citacion.PL_NID_id}':
            return False
        return any(valor == str(citacion.id) for valor in identificadores)
    if ruta in {f'/operacion-planta/{citacion.id}', f'/cit_listone/{citacion.id}'}:
        return True
    if ruta == f'/pla_listone/{citacion.PL_NID_id}':
        return bool(re.search(
            rf'\bcitaci[oó]n\s*(?:#|:)\s*{citacion.id}(?!\d)',
            str(notificacion.NOT_CCONTENIDO or ''), re.IGNORECASE,
        ))
    return False


def _snapshot_etapas(citacion):
    etapa = ''
    paso = ''
    try:
        actual = citacion.ETAPA_ACTUAL
        etapa = str(actual.ET_CCODIGO or actual.ET_CNOMBRE or '') if actual else ''
    except Exception:
        logger.info('Sin etapa técnica para citación %s', citacion.id)
    try:
        from apps.home.views import obtener_paso_activo_operacion
        paso = str(obtener_paso_activo_operacion(citacion)[0] or '')
    except Exception:
        logger.info('Sin paso operacional para citación %s', citacion.id)
    return etapa, paso


@transaction.atomic
def archivar_citacion_forzada(citacion_id, usuario, motivo):
    motivo = str(motivo or '').strip()
    if not motivo:
        raise ValueError('Debe indicar el motivo del archivo forzado.')
    # CA_NID es nullable: incluirlo aquí genera un LEFT JOIN que PostgreSQL
    # no permite bloquear con FOR UPDATE.
    citacion = CITACION.objects.select_for_update().select_related(
        'EP_NID', 'PL_NID', 'SC_NID',
    ).get(pk=citacion_id)
    if not usuario_puede_archivar_citacion(usuario, citacion.EP_NID_id):
        raise PermissionError('No tiene permiso para archivar esta citación.')
    if citacion.CI_BARCHIVADO:
        raise ValueError('La citación ya está archivada.')

    ids_directos = set(CAMION_PATIO.objects.filter(
        CI_NID=citacion,
    ).values_list('id', flat=True))
    ids_trazabilidad = set(CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.filter(
        CI_NID=citacion,
    ).values_list('CPA_NID_id', flat=True))
    ids_no_planificados = set(CAMION_PATIO_NO_PLANIFICADO.objects.filter(
        CI_NID=citacion,
    ).values_list('CPA_NID_id', flat=True))
    ids_estructurales = ids_directos | ids_trazabilidad | ids_no_planificados
    ids = set(ids_estructurales)
    camiones = list(CAMION_PATIO.objects.select_for_update().filter(pk__in=ids).order_by('id'))

    # La patente maestra debe salir primero del vínculo operativo directo. Una
    # traza histórica contradictoria no puede reemplazarla (incidente #18).
    camiones_directos = [
        camion for camion in camiones
        if camion.EP_NID_id == citacion.EP_NID_id and camion.CI_NID_id == citacion.id
    ]
    etapa, paso = _snapshot_etapas(citacion)
    ahora = timezone.now()
    patente = _patente_citacion(citacion, camiones_directos)
    patente_normalizada = re.sub(r'[^A-Z0-9]', '', patente.upper()) if patente else ''

    # Conserva la detección defensiva por patente cuando no existe un movimiento
    # directo cancelable, pero la coincidencia deja de ser un bloqueo duro.
    if patente_normalizada and not any(
        camion.CPA_CESTADO in ESTADOS_CANCELABLES for camion in camiones_directos
    ):
        candidatos = CAMION_PATIO.objects.filter(
            EP_NID=citacion.EP_NID,
            CPA_CESTADO__in=ESTADOS_CANCELABLES,
        ).exclude(pk__in=ids).only('id', 'CPA_CPATENTE')
        ids_patente = {
            candidato.id for candidato in candidatos
            if re.sub(r'[^A-Z0-9]', '', (candidato.CPA_CPATENTE or '').upper())
            == patente_normalizada
        }
        if ids_patente:
            ids.update(ids_patente)
            camiones = list(
                CAMION_PATIO.objects.select_for_update().filter(pk__in=ids).order_by('id')
            )
    else:
        ids_patente = set()

    conflictos_por_camion = {}

    def registrar_conflicto(camion, motivo, otras_citaciones=None):
        conflicto = conflictos_por_camion.setdefault(camion.id, {
            'camion_patio_id': camion.id,
            'estado_anterior': camion.CPA_CESTADO,
            'citacion_anterior': camion.CI_NID_id,
            'empresa_id': camion.EP_NID_id,
            'patente': camion.CPA_CPATENTE or '',
            'motivos': [],
        })
        if motivo not in conflicto['motivos']:
            conflicto['motivos'].append(motivo)
        if otras_citaciones:
            conflicto['otras_citaciones'] = sorted(set(otras_citaciones))

    for camion in camiones:
        if camion.EP_NID_id != citacion.EP_NID_id or camion.CI_NID_id not in (None, citacion.id):
            registrar_conflicto(camion, 'Vínculo de citación o empresa contradictorio')
        otros_ids = set(CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.filter(
            CPA_NID=camion, CI_NID__isnull=False,
        ).exclude(CI_NID=citacion).values_list('CI_NID_id', flat=True))
        otros_ids.update(CAMION_PATIO_NO_PLANIFICADO.objects.filter(
            CPA_NID=camion, CI_NID__isnull=False,
        ).exclude(CI_NID=citacion).values_list('CI_NID_id', flat=True))
        if otros_ids:
            registrar_conflicto(
                camion,
                'Movimiento vinculado también a otras citaciones',
                otros_ids,
            )
        if camion.id in ids_patente:
            registrar_conflicto(
                camion,
                'Solo coincide la patente; no existe vínculo estructural inequívoco',
            )

    directos_cancelables = [
        camion for camion in camiones_directos
        if camion.CPA_CESTADO in ESTADOS_CANCELABLES
    ]
    if len(directos_cancelables) > 1:
        for camion in directos_cancelables:
            registrar_conflicto(
                camion,
                'Múltiples movimientos activos vinculados directamente a la citación',
            )

    ids_cancelar = set()
    for camion in camiones:
        if camion.EP_NID_id != citacion.EP_NID_id:
            continue
        coincide_patente = bool(
            patente_normalizada
            and re.sub(r'[^A-Z0-9]', '', (camion.CPA_CPATENTE or '').upper())
            == patente_normalizada
        )
        corresponde = (
            camion.CI_NID_id == citacion.id
            or (
                camion.CI_NID_id is None
                and camion.id in ids_estructurales | ids_patente
                and (not patente_normalizada or coincide_patente)
            )
        )
        if corresponde and camion.CPA_CESTADO in ESTADOS_CANCELABLES:
            ids_cancelar.add(camion.id)

    conflictos = []
    camiones_por_id = {camion.id: camion for camion in camiones}
    for camion_id in sorted(conflictos_por_camion):
        conflicto = conflictos_por_camion[camion_id]
        conflicto['motivo'] = '; '.join(conflicto.pop('motivos'))
        camion = camiones_por_id[camion_id]
        if camion_id in ids_cancelar:
            conflicto['accion'] = 'CANCELADO'
        elif camion.CI_NID_id not in (None, citacion.id):
            conflicto['accion'] = 'PRESERVADO_POR_VINCULO_OPERATIVO_A_OTRA_CITACION'
        elif camion.CPA_CESTADO not in ESTADOS_CANCELABLES:
            conflicto['accion'] = 'PRESERVADO_POR_ESTADO_NO_ACTIVO'
        else:
            conflicto['accion'] = 'PRESERVADO_SIN_VINCULO_OPERATIVO_INEQUIVOCO'
        conflictos.append(conflicto)

    camion_auditoria = camiones_directos[0] if camiones_directos else (camiones[0] if camiones else None)
    archivo = CITACION_ARCHIVO.objects.create(
        CI_NID=citacion, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID,
        US_NID=usuario, CAF_FFECHA=ahora, CAF_CMOTIVO=motivo,
        CAF_CESTADO_PREVIO=citacion.CI_CESTADO or '',
        CAF_CETAPA_PREVIA=etapa, CAF_CPASO_PREVIO=paso,
        CAF_CPATENTE=patente[:32], CPA_NID=camion_auditoria,
        CAF_CAMIONES_IDS=[camion.id for camion in camiones],
        CAF_REFERENCIAS_SAP=_referencias_sap(citacion),
        CAF_CONFLICTOS=conflictos,
        CAF_CRESULTADO='ARCHIVADA_AVISO' if conflictos else 'ARCHIVADA',
    )

    citacion.CI_BARCHIVADO = True
    citacion.save(update_fields=['CI_BARCHIVADO'])
    cancelados = []
    for camion in camiones:
        if camion.id not in ids_cancelar:
            continue
        CAMION_PATIO.objects.filter(pk=camion.pk).update(
            CPA_CESTADO=CAMION_PATIO.ESTADO_CANCELADO,
            CPA_FFECHAACTUALIZACION=ahora,
        )
        cancelados.append(camion.id)
        SYSLOGGER.objects.create(
            US_NID=usuario, EP_NID=citacion.EP_NID,
            LOG_FFECHAREGISTRO=ahora, LOG_CMODULO='CITACION_ARCHIVO',
            LOG_COPERACION='CAM_PAT_ARCH_CANCEL',
            LOG_CDESCRIPCION=f'ARCHIVO_FORZADO: camión patio #{camion.id} cancelado por citación #{citacion.id}. Motivo: {motivo}'[:1024],
            LOG_CADD1=str(citacion.id), LOG_CADD2=str(camion.id),
        )
    if conflictos:
        detalle_conflictos = ', '.join(
            f'#{item["camion_patio_id"]} {item["estado_anterior"]}->{item["accion"]}'
            for item in conflictos
        )
        SYSLOGGER.objects.create(
            US_NID=usuario, EP_NID=citacion.EP_NID,
            LOG_FFECHAREGISTRO=ahora, LOG_CMODULO='CITACION_ARCHIVO',
            LOG_COPERACION='CIT_ARCH_PATIO_ALERTA',
            LOG_CDESCRIPCION=(
                f'CITACION_ARCHIVADA_CON_VINCULOS_CONTRADICTORIOS #{citacion.id}. '
                f'Motivo: {motivo}. Patio: {detalle_conflictos}'
            )[:1024],
            LOG_CADD1=str(citacion.id), LOG_CADD2=str(archivo.id),
        )
    ESTANQUE_RESERVA.objects.filter(
        CI_NID=citacion, ER_CESTADO=ESTANQUE_RESERVA.ESTADO_OCUPADO,
    ).update(
        ER_CESTADO=ESTANQUE_RESERVA.ESTADO_LIBERADO,
        ER_FFECHA_LIBERACION=ahora, US_LIBERA_NID=usuario,
        ER_COBSERVACION=f'ARCHIVO_FORZADO: {motivo}',
    )
    pendientes = NOTIFICACION.objects.select_for_update().filter(
        EP_NID=citacion.EP_NID, NOT_BREAD=False, NOT_BHABILITADO=True,
    ).filter(
        Q(NOT_CURL__contains=str(citacion.id))
        | Q(NOT_CURL__contains=f'/pla_listone/{citacion.PL_NID_id}'),
    )
    ids_notificaciones = [item.id for item in pendientes if _notificacion_corresponde(citacion, item)]
    if ids_notificaciones:
        NOTIFICACION.objects.filter(pk__in=ids_notificaciones).update(
            NOT_BREAD=True, NOT_FFECHALEIDO=ahora,
        )
    SYSLOGGER.objects.create(
        US_NID=usuario, EP_NID=citacion.EP_NID,
        LOG_FFECHAREGISTRO=ahora, LOG_CMODULO='CITACION_ARCHIVO',
        LOG_COPERACION='CIT_ARCH_FORZADO',
        LOG_CDESCRIPCION=f'CITACION_ARCHIVADA_FORZADA #{citacion.id}. Motivo: {motivo}'[:1024],
        LOG_CADD1=str(citacion.id), LOG_CADD2=str(archivo.id),
    )
    logger.info(
        'Archivo forzado citacion=%s empresa=%s usuario=%s camion_patio_cancelados=%s notificaciones=%s auditoria=%s',
        citacion.id, citacion.EP_NID_id, usuario.id, cancelados, ids_notificaciones, archivo.id,
    )
    return archivo, True
