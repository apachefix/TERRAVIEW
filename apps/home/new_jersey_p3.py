"""Planificación y llegada física de New Jersey Proceso 3."""

import json
import re
import unicodedata
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from apps.home.models import (
    CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CAMPO, CITACION, CITACION_DETALLE_OPERACIONAL, CITACION_ITEM, DATO_OPERACION,
    DETALLE_SECUENCIA, ETAPA_LOG, OPERACION_NEW_JERSEY, OPERACION_NEW_JERSEY_PROCESO,
    OPERACION_PLANTA_LOG, PERFIL_USUARIO, PLANIFICACION, SECUENCIA, SOCIONEGOCIO, SYSLOGGER,
    USERS_EMPRESA,
)
from apps.home.sap_recepcion_new_jersey import obtener_lote_sap_new_jersey_p1
from apps.home.services.camion_patio_modalidad import (
    exigir_camion_patio_valido,
    exigir_modalidad_transporte,
)
from . import new_jersey_p2 as nj_p2

EMPRESA_NJ = 2
SECUENCIA_P3 = 'RECEPCION_NEW_JERSEY_P3_RETIRO_VACIO'
ESTADO_CITACION_P3_PENDIENTE = 'PENDIENTE_INGRESO_CAMION_P3'
ESTADO_CITACION_P3_CAMION_CONFIRMADO = 'CAMION_P3_CONFIRMADO'
CAMPO_SNAPSHOT_P3 = 'NJ_P3_SNAPSHOT'
RESULTADO_PATIO_P3 = 'NEW_JERSEY_P3_MATCH'
ETAPA_P3_PROGRAMADO = 'NJ_P3_PROGRAMADO'
ETAPA_P3_PESAJE_TARA = 'NJ_P3_PESAJE_TARA'


def puede_ingreso_p3(usuario, perfiles, *, permitir_superusuario=True):
    """Usa perfiles activos y empresa, sin interpretar nombres de usuario."""
    from .views import normalizar_nombre_perfil
    if not getattr(usuario, 'is_authenticated', False) or not getattr(usuario, 'is_active', False):
        return False
    if permitir_superusuario and usuario.is_superuser:
        return True
    if not USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=EMPRESA_NJ).exists():
        return False
    activos = PERFIL_USUARIO.objects.filter(
        US_NID=usuario, PE_BHABILITADO=True, PR_NID__PR_BHABILITADO=True,
    ).values_list('PR_NID__PR_CCODIGO', 'PR_NID__PR_CNOMBRE')
    return any(normalizar_nombre_perfil(valor) in perfiles for fila in activos for valor in fila)


def receptores_ingreso_p3(citacion, *, porteria=False):
    """Receptores comunes, limitados al perfil activo de la etapa y empresa 2."""
    from .views import obtener_guardias_relacionados_citacion, obtener_usuarios_guardia_porteria
    candidatos = (
        obtener_usuarios_guardia_porteria(EMPRESA_NJ)
        if porteria else obtener_guardias_relacionados_citacion(citacion)
    )
    perfiles = {'GUARDIA PORTERIA'} if porteria else {'GUARDIA', 'GUA'}
    return [usuario for usuario in candidatos if puede_ingreso_p3(
        usuario, perfiles, permitir_superusuario=False,
    )]


def ingreso_autorizado_p3(citacion):
    """La autorización física requiere toda la cadena de ingreso existente."""
    eventos = set(SYSLOGGER.objects.filter(
        EP_NID_id=EMPRESA_NJ, LOG_CADD1=str(citacion.id),
        LOG_COPERACION__in=['APRUEBA_AR', 'ENVIA_GUARDIA_PORTERIA', 'AUTORIZA_INGRESO_PLANTA'],
    ).values_list('LOG_COPERACION', flat=True))
    return bool(
        citacion.EP_NID_id == EMPRESA_NJ
        and citacion.SC_NID.SE_CCODIGO == SECUENCIA_P3
        and eventos == {'APRUEBA_AR', 'ENVIA_GUARDIA_PORTERIA', 'AUTORIZA_INGRESO_PLANTA'}
        and OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, EP_NID_id=EMPRESA_NJ, OPL_CPASO='Habilitar Operacion Planta',
            OPL_CPERFIL_RESPONSABLE='GUARDIA PORTERIA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists()
    )


def validar_transicion_ingreso_p3(citacion, usuario, *, autorizar):
    """Valida el circuito antes de reutilizar la derivación común de Guardia."""
    if (
        citacion.EP_NID_id != EMPRESA_NJ or citacion.SC_NID.SE_CCODIGO != SECUENCIA_P3
        or not citacion.SC_NID.SE_BHABILITADO or citacion.CI_CTIPO != 'RECEPCION'
    ):
        raise ValueError('La citación no corresponde a New Jersey P3 de empresa 2.')
    perfiles = {'GUARDIA PORTERIA'} if autorizar else {'GUARDIA', 'GUA'}
    if not puede_ingreso_p3(usuario, perfiles):
        raise PermissionError('El perfil no puede realizar esta etapa de ingreso P3.')
    if not OPERACION_NEW_JERSEY_PROCESO.objects.filter(
        CI_NID=citacion, EP_NID_id=EMPRESA_NJ, ONJP_CTIPO='PROCESO_3', ONJP_CESTADO='EN_PROCESO',
    ).exists() or not CAMION_PATIO.objects.filter(
        CI_NID=citacion, EP_NID_id=EMPRESA_NJ, CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
    ).exists():
        raise ValueError('Debe confirmar el camión de un P3 activo antes de tramitar el ingreso.')
    eventos = set(SYSLOGGER.objects.filter(
        EP_NID_id=EMPRESA_NJ, LOG_CADD1=str(citacion.id),
    ).values_list('LOG_COPERACION', flat=True))
    if 'APRUEBA_AR' not in eventos:
        raise ValueError('Asistente Recepción aún no ha enviado P3 a Guardia.')
    if autorizar and 'ENVIA_GUARDIA_PORTERIA' not in eventos:
        raise ValueError('Guardia aún no ha enviado P3 a Guardia Portería.')
    if 'AUTORIZA_INGRESO_PLANTA' in eventos or (not autorizar and 'ENVIA_GUARDIA_PORTERIA' in eventos):
        raise ValueError('La etapa de ingreso P3 ya fue confirmada.')
    if citacion.ETAPA_ACTUAL.ET_CCODIGO != ETAPA_P3_PROGRAMADO:
        raise ValueError('La secuencia P3 no está en la etapa de ingreso programado.')


def enviar_camion_p3_a_guardia(citacion, usuario):
    """Pendiente y aviso canónicos de recepción; la tara permanece bloqueada."""
    from .views import (
        contenido_notificacion_ingreso_planta, crear_notificacion_interna,
        registrar_log_camion_no_planificado,
    )
    if SYSLOGGER.objects.filter(
        EP_NID_id=EMPRESA_NJ, LOG_CADD1=str(citacion.id), LOG_COPERACION='APRUEBA_AR',
    ).exists():
        return
    etapa = _etapa_p3(citacion.SC_NID)
    if etapa.ET_CCODIGO != ETAPA_P3_PROGRAMADO:
        raise ValueError('La secuencia P3 debe comenzar en NJ_P3_PROGRAMADO.')
    ETAPA_LOG.objects.get_or_create(
        CI_NID=citacion, EP_NID=citacion.EP_NID, SC_NID=citacion.SC_NID, ET_NID=etapa,
        EL_FFECHAFIN=None,
        defaults={'EL_FFECHAINICIO': timezone.now(), 'US_INICIO_ID': usuario,
                  'EL_CACCION': 'APRUEBA_ASISTENTE', 'EL_COBSERVACION': 'Pendiente autorización de Guardia.'},
    )
    camion = CAMION_PATIO.objects.get(CI_NID=citacion)
    for guardia in receptores_ingreso_p3(citacion):
        crear_notificacion_interna(
            USER_SENDER_ID=usuario, USER_RECEIVER_ID=guardia, EP_NID=citacion.EP_NID,
            NOT_CCONTENIDO=contenido_notificacion_ingreso_planta(citacion, camion.CPA_CPATENTE),
            NOT_CURL=f'/pla_listone/{citacion.PL_NID_id}?citacion={citacion.id}',
        )
    registrar_log_camion_no_planificado(
        usuario, citacion.EP_NID, 'APRUEBA_AR',
        f'Asistente Recepción confirma camión P3 y envía a Guardia. Patente: {camion.CPA_CPATENTE}',
        citacion.id, etapa.ET_CCODIGO, raise_on_error=True,
    )


class CarpetaRecepcionP3Ambigua(ValueError):
    pass


class ProcesosVivosPatenteAmbiguos(ValueError):
    pass


def normalizar_patente(valor):
    texto = unicodedata.normalize('NFKD', str(valor or ''))
    texto = ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
    return re.sub(r'[^A-Z0-9]', '', texto.upper())


def _normalizar_fecha_camion_patio(valor, etiqueta):
    """Usa el formato documental DDMMAAAA que admite CAMION_PATIO."""
    texto = str(valor or '').strip()
    if not texto:
        return ''
    for formato in ('%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%d%m%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(texto, formato).strftime('%d%m%Y')
        except ValueError:
            continue
    raise ValueError(f'{etiqueta} persistida no es válida para confirmar el camión P3.')


def resolver_planificacion_recepcion_p3(operacion, p1_rel, p2_rel):
    """Usa la carpeta de la citaci?n P1 vinculada a esta operaci?n."""
    if not p1_rel or p1_rel.ONJ_NID_id != operacion.id:
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: no existe una citaci?n P1 vinculada para iniciar P3.'
        )
    p1 = p1_rel.CI_NID
    if p1_rel.EP_NID_id != EMPRESA_NJ or p1.EP_NID_id != EMPRESA_NJ or not p1.PL_NID_id:
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: la citaci?n P1 no tiene una planificaci?n v?lida de Empresa 2.'
        )
    if not p2_rel or p2_rel.ONJ_NID_id != operacion.id:
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: no existe una citaci?n P2 vinculada para iniciar P3.'
        )
    p2 = p2_rel.CI_NID
    if (
        p2_rel.EP_NID_id != EMPRESA_NJ
        or p2.EP_NID_id != EMPRESA_NJ
        or p2.CI_NID_REF != p1.id
        or p2.PL_NID_id != p1.PL_NID_id
    ):
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: P2 no corresponde a la citaci?n y carpeta de P1.'
        )
    try:
        planificacion = PLANIFICACION.objects.select_for_update().get(pk=p1.PL_NID_id)
    except PLANIFICACION.DoesNotExist:
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: no existe la planificaci?n vinculada a P1.'
        )
    if (
        planificacion.EP_NID_id != EMPRESA_NJ
        or planificacion.PL_CTIPOCUPO != 'RECEPCION'
        or planificacion.PL_BARCHIVADO
    ):
        raise CarpetaRecepcionP3Ambigua(
            'Integridad de operaci?n New Jersey: la carpeta de P1 no es una recepci?n activa de Empresa 2.'
        )
    return planificacion, False


def _relaciones_operacion(operacion):
    procesos = {
        proceso.ONJP_CTIPO: proceso
        for proceso in OPERACION_NEW_JERSEY_PROCESO.objects.select_related(
            'CI_NID__detalle_operacional', 'CI_NID__SC_NID', 'CI_NID__PRO_NID',
            'CI_NID__SN_NID',
        ).filter(ONJ_NID=operacion)
    }
    return (
        procesos.get(OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_1),
        procesos.get(OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_2),
        procesos.get(OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3),
    )


@transaction.atomic
def asegurar_citacion_item_p3(citacion, proceso_p1=None):
    """Hereda el ítem operacional legacy desde P1 sin crear catálogos nuevos."""
    citacion_id = getattr(citacion, 'pk', citacion)
    citacion = CITACION.objects.select_for_update().get(
        pk=citacion_id,
        EP_NID_id=EMPRESA_NJ,
        CI_BARCHIVADO=False,
    )
    existentes = list(CITACION_ITEM.objects.select_related('IT_NID').filter(
        CI_NID=citacion,
    ).order_by('id')[:2])
    if len(existentes) > 1:
        raise ValueError('La citación P3 tiene más de un insumo operacional asociado.')
    if existentes:
        relacion = existentes[0]
        if relacion.EP_NID_id != EMPRESA_NJ:
            raise ValueError('La relación de insumo operacional de P3 no pertenece a Empresa 2.')
        return relacion, False

    if proceso_p1 is None:
        proceso_p3 = OPERACION_NEW_JERSEY_PROCESO.objects.filter(
            CI_NID=citacion,
            EP_NID_id=EMPRESA_NJ,
            ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
        ).select_related('ONJ_NID').first()
        if not proceso_p3:
            raise ValueError('La citación P3 no tiene una operación New Jersey asociada.')
        proceso_p1 = OPERACION_NEW_JERSEY_PROCESO.objects.filter(
            ONJ_NID=proceso_p3.ONJ_NID,
            EP_NID_id=EMPRESA_NJ,
            ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_1,
        ).select_related('CI_NID').first()
    if not proceso_p1:
        raise ValueError('La operación New Jersey P3 no tiene una citación P1 de origen.')

    origenes = list(CITACION_ITEM.objects.select_related('IT_NID').filter(
        CI_NID=proceso_p1.CI_NID,
        EP_NID_id=EMPRESA_NJ,
    ).order_by('id')[:2])
    if not origenes:
        raise ValueError('La citación P1 de origen no tiene un insumo operacional asociado.')
    if len(origenes) > 1:
        raise ValueError('La citación P1 de origen tiene más de un insumo operacional asociado.')

    return CITACION_ITEM.objects.create(
        EP_NID=citacion.EP_NID,
        IT_NID=origenes[0].IT_NID,
        CI_NID=citacion,
    ), True

def _copiar_detalle(origen, destino, usuario, operacion):
    detalle_origen = getattr(origen, 'detalle_operacional', None)
    valores = {}
    if detalle_origen:
        valores = {
            campo.name: getattr(detalle_origen, campo.name)
            for campo in CITACION_DETALLE_OPERACIONAL._meta.fields
            if campo.name.startswith('CDO_') and campo.name != 'CDO_FFECHACREACION'
        }
    valores.update({
        'CDO_CORIGEN': 'new_jersey_p3',
        'CDO_CGUIA': origen.CI_CNUMERODOCUMENTO or valores.get('CDO_CGUIA') or '',
        'CDO_CCODIGO_SAP': operacion.ONJ_CITEM_CODE or valores.get('CDO_CCODIGO_SAP'),
        'CDO_CINSUMO': operacion.ONJ_CPRODUCTO or valores.get('CDO_CINSUMO'),
        'CDO_CPEDIDO_SAP': operacion.ONJ_CPURCHASE_ORDER or valores.get('CDO_CPEDIDO_SAP'),
        'CDO_CSAP_OPOR_ID': operacion.ONJ_CBASE_ENTRY or valores.get('CDO_CSAP_OPOR_ID'),
        'CDO_CDOCENTRY': operacion.ONJ_CBASE_ENTRY or valores.get('CDO_CDOCENTRY'),
        'CDO_CESTANQUE_DESTINO': nj_p2.destino_vigente_p2(origen),
    })
    return CITACION_DETALLE_OPERACIONAL.objects.create(
        CI_NID=destino,
        EP_NID=destino.EP_NID,
        US_NID=usuario,
        **valores,
    )


def _etapa_p3(secuencia):
    detalle = DETALLE_SECUENCIA.objects.select_related('ET_NID').filter(
        SC_NID=secuencia, EP_NID_id=EMPRESA_NJ, SE_BHABILITADO=True,
    ).order_by('SE_NPASO', 'id').first()
    if not detalle:
        raise ValueError('La secuencia P3 no tiene una etapa habilitada.')
    return detalle.ET_NID


def _guardar_snapshot(citacion, usuario, etapa, metadata):
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID=citacion.EP_NID,
        CA_CCODIGO=CAMPO_SNAPSHOT_P3,
        defaults={
            'US_NID': usuario,
            'CA_CTIPO': 'TEXTO',
            'CA_CETIQUETA': 'Snapshot New Jersey P3',
            'CA_CPLACEMARK': 'Snapshot New Jersey P3',
            'CA_BOBLIGATORIO': False,
            'CA_BHABILITADO': True,
            'CA_BASIGNARVALOR': False,
        },
    )
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion,
        CAMP_NID=campo,
        defaults={
            'US_NID': usuario,
            'EP_NID': citacion.EP_NID,
            'SC_NID': citacion.SC_NID,
            'ET_NID': etapa,
            'DO_FFECHAREGISTRO': timezone.now(),
            'DO_CVALOR': json.dumps(metadata, ensure_ascii=False),
        },
    )


def leer_snapshot_p3(citacion):
    dato = DATO_OPERACION.objects.filter(
        CI_NID=citacion,
        CAMP_NID__CA_CCODIGO=CAMPO_SNAPSHOT_P3,
    ).select_related('CAMP_NID').order_by('-id').first()
    if not dato:
        return {}
    try:
        metadata = json.loads(dato.DO_CVALOR or '{}')
    except (TypeError, ValueError):
        return {}
    return metadata if isinstance(metadata, dict) else {}


def activar_pesaje_tara_p3(citacion, usuario):
    """Cierra la programación y activa el pesaje de tara propio de P3."""
    if not puede_ingreso_p3(usuario, {'GUARDIA PORTERIA'}) or not ingreso_autorizado_p3(citacion):
        raise ValueError('P3 requiere la autorización de ingreso de Guardia Portería antes del pesaje de tara.')
    detalles = list(DETALLE_SECUENCIA.objects.select_related('ET_NID').filter(
        SC_NID=citacion.SC_NID,
        EP_NID_id=EMPRESA_NJ,
        SE_BHABILITADO=True,
    ).order_by('SE_NPASO', 'id')[:2])
    if len(detalles) < 2:
        raise ValueError('La secuencia P3 requiere las etapas Programado y Pesaje Tara.')

    ahora = timezone.now()
    primera, pesaje_tara = detalles
    if (
        primera.ET_NID.ET_CCODIGO != ETAPA_P3_PROGRAMADO
        or pesaje_tara.ET_NID.ET_CCODIGO != ETAPA_P3_PESAJE_TARA
    ):
        raise ValueError(
            'La secuencia P3 no tiene configuradas correctamente las etapas '
            'NJ_P3_PROGRAMADO y NJ_P3_PESAJE_TARA.'
        )

    pesaje_cerrado = ETAPA_LOG.objects.filter(
        CI_NID=citacion,
        EP_NID=citacion.EP_NID,
        SC_NID=citacion.SC_NID,
        ET_NID=pesaje_tara.ET_NID,
        EL_FFECHAFIN__isnull=False,
    ).order_by('-EL_FFECHAFIN', '-id').first()
    if pesaje_cerrado:
        return pesaje_cerrado

    log_primera, _ = ETAPA_LOG.objects.get_or_create(
        CI_NID=citacion,
        EP_NID=citacion.EP_NID,
        SC_NID=citacion.SC_NID,
        ET_NID=primera.ET_NID,
        defaults={
            'EL_FFECHAINICIO': citacion.CI_FFECHAINICIO or ahora,
            'US_INICIO_ID': usuario,
            'EL_CACCION': 'CAMION_P3_CONFIRMADO',
        },
    )
    if log_primera.EL_FFECHAFIN is None:
        log_primera.EL_FFECHAFIN = ahora
        log_primera.US_FIN_ID = usuario
        log_primera.EL_CACCION = 'AUTORIZA_INGRESO_PLANTA'
        log_primera.EL_COBSERVACION = 'Guardia Portería autoriza ingreso P3 y habilita pesaje de tara.'
        log_primera.save(update_fields=[
            'EL_FFECHAFIN', 'US_FIN_ID', 'EL_CACCION', 'EL_COBSERVACION',
        ])

    log_pesaje, _ = ETAPA_LOG.objects.get_or_create(
        CI_NID=citacion,
        EP_NID=citacion.EP_NID,
        SC_NID=citacion.SC_NID,
        ET_NID=pesaje_tara.ET_NID,
        EL_FFECHAFIN=None,
        defaults={
            'EL_FFECHAINICIO': ahora,
            'US_INICIO_ID': usuario,
            'EL_CACCION': 'ACTIVA_PESAJE_TARA_P3',
            'EL_COBSERVACION': 'Llegada física P3 confirmada; pesaje de tara habilitado.',
        },
    )
    cambios = []
    if log_pesaje.EL_CACCION != 'ACTIVA_PESAJE_TARA_P3':
        log_pesaje.EL_CACCION = 'ACTIVA_PESAJE_TARA_P3'
        cambios.append('EL_CACCION')
    if log_pesaje.EL_COBSERVACION != 'Llegada física P3 confirmada; pesaje de tara habilitado.':
        log_pesaje.EL_COBSERVACION = 'Llegada física P3 confirmada; pesaje de tara habilitado.'
        cambios.append('EL_COBSERVACION')
    if log_pesaje.US_INICIO_ID_id is None:
        log_pesaje.US_INICIO_ID = usuario
        cambios.append('US_INICIO_ID')
    if cambios:
        log_pesaje.save(update_fields=cambios)
    return log_pesaje

@transaction.atomic
def completar_p3(citacion, usuario, fecha=None):
    """Cierra la relación P3 y la operación New Jersey al confirmar la salida física."""
    proceso = OPERACION_NEW_JERSEY_PROCESO.objects.select_for_update().select_related(
        'ONJ_NID'
    ).get(
        CI_NID=citacion,
        EP_NID_id=EMPRESA_NJ,
        ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
    )
    if proceso.ONJP_CESTADO != proceso.Estado.COMPLETADO:
        proceso.ONJP_CESTADO = proceso.Estado.COMPLETADO
        proceso.save(update_fields=['ONJP_CESTADO', 'ONJP_FFECHAMODIFICACION'])
    operacion = proceso.ONJ_NID
    if operacion.ONJ_CESTADO != operacion.Estado.COMPLETADA:
        operacion.ONJ_CESTADO = operacion.Estado.COMPLETADA
        operacion.ONJ_FFECHA_OPERACION = fecha or timezone.now()
        operacion.save(update_fields=[
            'ONJ_CESTADO', 'ONJ_FFECHA_OPERACION', 'ONJ_FFECHAMODIFICACION',
        ])
    return proceso


@transaction.atomic
def iniciar_p3(operacion_id, usuario, transportista_id, patente, ahora=None):
    operacion = OPERACION_NEW_JERSEY.objects.select_for_update(of=('self',)).select_related(
        'EP_NID', 'PRO_NID'
    ).get(pk=operacion_id, EP_NID_id=EMPRESA_NJ, ONJ_BHABILITADO=True)
    p1_rel, p2_rel, existente = _relaciones_operacion(operacion)
    if any(
        relacion and relacion.CI_NID.CI_BARCHIVADO
        for relacion in (p1_rel, p2_rel, existente)
    ):
        raise ValueError('Una citación vinculada está archivada; New Jersey no puede continuar.')
    if existente:
        asegurar_citacion_item_p3(existente.CI_NID, p1_rel)
        return {
            'proceso': existente,
            'citacion': existente.CI_NID,
            'planificacion': existente.CI_NID.PL_NID,
            'created': False,
        }
    if (
        operacion.ONJ_CESTADO != operacion.Estado.PENDIENTE_PROCESO_3
        or not p2_rel
        or p2_rel.ONJP_CESTADO != p2_rel.Estado.COMPLETADO
    ):
        raise ValueError('P2 debe estar completado antes de iniciar P3.')
    transportista_id = str(transportista_id or '').strip()
    if not transportista_id.isdigit():
        raise ValueError('Debe seleccionar una empresa de transporte válida.')
    transportista = SOCIONEGOCIO.objects.filter(
        pk=int(transportista_id),
        EP_NID_id=EMPRESA_NJ,
        SN_BHABILITADO=True,
        SN_CTIPO='S',
    ).first()
    if not transportista:
        raise ValueError('Debe seleccionar una empresa de transporte válida.')
    patente = normalizar_patente(patente)
    if not patente:
        raise ValueError('Debe ingresar la patente planificada para P3.')

    secuencia = SECUENCIA.objects.filter(
        EP_NID_id=EMPRESA_NJ,
        SE_CCODIGO=SECUENCIA_P3,
        SE_BHABILITADO=True,
    ).first()
    if not secuencia:
        raise ValueError('La secuencia New Jersey P3 no está configurada.')
    etapa = _etapa_p3(secuencia)
    planificacion, carpeta_creada = resolver_planificacion_recepcion_p3(operacion, p1_rel, p2_rel)
    ahora = timezone.localtime(ahora or timezone.now())
    sin_cupo = planificacion.TOTAL_CUPOS_DISPONIBLES <= 0
    p2 = p2_rel.CI_NID
    p3 = CITACION.objects.create(
        US_NID=usuario,
        EP_NID=operacion.EP_NID,
        PL_NID=planificacion,
        SC_NID=secuencia,
        PRO_NID=p2.PRO_NID,
        SN_NID=p2.SN_NID,
        CI_FFECHAREGISTRO=timezone.now(),
        CI_FFECHACITACION=ahora,
        CI_NCUPO=planificacion.TOTAL_CITACIONES + 1,
        CI_CTIPO='RECEPCION',
        CI_CESTADO=ESTADO_CITACION_P3_PENDIENTE,
        CI_CTIPODOCUMENTO=p2.CI_CTIPODOCUMENTO,
        CI_CNUMERODOCUMENTO=p2.CI_CNUMERODOCUMENTO,
        CI_NID_REF=p2.id,
        CI_BHABILITADO=True,
        CI_BSOBRECUPO=sin_cupo,
    )
    detalle = _copiar_detalle(p2, p3, usuario, operacion)
    proceso = OPERACION_NEW_JERSEY_PROCESO.objects.create(
        ONJ_NID=operacion,
        CI_NID=p3,
        EP_NID=operacion.EP_NID,
        US_NID=usuario,
        ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
        ONJP_CESTADO=OPERACION_NEW_JERSEY_PROCESO.Estado.EN_PROCESO,
    )
    asegurar_citacion_item_p3(p3, p1_rel)
    lote = obtener_lote_sap_new_jersey_p1(p1_rel.CI_NID) if p1_rel else {}
    metadata = {
        'operacion_id': operacion.id,
        'citacion_p1_id': p1_rel.CI_NID_id if p1_rel else None,
        'citacion_p2_id': p2.id,
        'citacion_p3_id': p3.id,
        'planificacion_id': planificacion.id,
        'carpeta_creada': carpeta_creada,
        'patente_esperada': patente,
        'transportista_id': transportista.id,
        'empresa_transporte': transportista.SN_CRAZONSOCIAL,
        'guia': p3.CI_CNUMERODOCUMENTO or '',
        'contenedor': detalle.CDO_CBL_CONTENEDOR or '',
        'item_code': operacion.ONJ_CITEM_CODE or detalle.CDO_CCODIGO_SAP or '',
        'producto': operacion.ONJ_CPRODUCTO or detalle.CDO_CINSUMO or '',
        'purchase_order': operacion.ONJ_CPURCHASE_ORDER or detalle.CDO_CPEDIDO_SAP or '',
        'base_entry': operacion.ONJ_CBASE_ENTRY or detalle.CDO_CDOCENTRY or '',
        'base_line': operacion.ONJ_CBASE_LINE or '',
        'tk_destino': nj_p2.destino_vigente_p2(p2),
        'lote_sap': lote.get('batch_number') or '',
        'usuario': getattr(usuario, 'username', ''),
        'usuario_id': getattr(usuario, 'pk', None),
        'fecha_hora': ahora.isoformat(),
    }
    _guardar_snapshot(p3, usuario, etapa, metadata)
    OPERACION_PLANTA_LOG.objects.create(
        US_NID=usuario,
        EP_NID=p3.EP_NID,
        PL_NID=planificacion,
        CI_NID=p3,
        OPL_CPASO='Iniciar Proceso 3',
        OPL_CPERFIL_RESPONSABLE='PLANIFICADOR',
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        OPL_COBSERVACION=(
            f'P3 iniciado. Patente esperada {patente}. '
            f'Transportista {transportista.SN_CRAZONSOCIAL}. Carpeta #{planificacion.id}.'
        ),
    )
    return {
        'proceso': proceso,
        'citacion': p3,
        'planificacion': planificacion,
        'created': True,
    }


def _proceso_p3_vivo(proceso):
    citacion = proceso.CI_NID
    return bool(
        proceso.ONJP_CESTADO == proceso.Estado.EN_PROCESO
        and citacion.CI_BHABILITADO
        and str(citacion.CI_CESTADO or '').strip().upper() not in {
            'TERMINADO', 'COMPLETADO', 'COMPLETADA', 'CANCELADO', 'ANULADO',
            'SALIDA_CONFIRMADA',
        }
    )


def _camion_patio_bloquea_ingreso_p3(camion):
    """Un registro histórico no bloquea una nueva llegada física P3."""
    if camion.CPA_CESTADO not in CAMION_PATIO.ESTADOS_ACTIVOS:
        return False
    if not camion.CI_NID_id:
        return True
    if camion.CPA_CESTADO == CAMION_PATIO.ESTADO_ASOCIADO_CITACION:
        # Reutiliza la normalización canónica: solo un Confirmar Salida
        # completado puede cerrar un patio legado que quedó asociado.
        from .views import _camion_patio_es_ciclo_activo
        return _camion_patio_es_ciclo_activo(camion)
    citacion = camion.CI_NID
    if not citacion.CI_BHABILITADO:
        return False
    return str(citacion.CI_CESTADO or '').strip().upper() not in {
        'TERMINADO', 'COMPLETADO', 'COMPLETADA', 'CANCELADO', 'ANULADO',
        'RECHAZADO', 'SALIDA_CONFIRMADA',
    }


def datos_proceso_p3(proceso):
    citacion = proceso.CI_NID
    operacion = proceso.ONJ_NID
    snapshot = leer_snapshot_p3(citacion)
    detalle = getattr(citacion, 'detalle_operacional', None)
    p1_rel, p2_rel, _ = _relaciones_operacion(operacion)
    return {
        'proceso': 'P3',
        'operacion_id': operacion.id,
        'citacion_id': citacion.id,
        'citacion_p1_id': p1_rel.CI_NID_id if p1_rel else None,
        'citacion_p2_id': p2_rel.CI_NID_id if p2_rel else None,
        'patente_esperada': snapshot.get('patente_esperada') or '',
        'transportista_id': snapshot.get('transportista_id'),
        'empresa_transporte': snapshot.get('empresa_transporte') or '',
        'guia': citacion.CI_CNUMERODOCUMENTO or getattr(detalle, 'CDO_CGUIA', '') or '',
        'tipo_documento': citacion.CI_CTIPODOCUMENTO or '',
        'contenedor': getattr(detalle, 'CDO_CBL_CONTENEDOR', '') or '',
        'bl': getattr(detalle, 'CDO_CBL', '') or '',
        'tipo_recepcion': getattr(detalle, 'CDO_CTIPO_RECEPCION', '') or '',
        'cda': getattr(detalle, 'CDO_CCDA', '') or '',
        'di': getattr(detalle, 'CDO_CDI', '') or '',
        'booking': getattr(detalle, 'CDO_CBOOKING', '') or '',
        'naviera': getattr(detalle, 'CDO_CNAVE_NAVIERA', '') or '',
        'fecha_produccion': getattr(detalle, 'CDO_CFECHA_PRODUCCION', '') or '',
        'fecha_vencimiento': getattr(detalle, 'CDO_CFECHA_VENCIMIENTO', '') or '',
        'item_code': operacion.ONJ_CITEM_CODE or getattr(detalle, 'CDO_CCODIGO_SAP', '') or '',
        'producto': operacion.ONJ_CPRODUCTO or getattr(detalle, 'CDO_CINSUMO', '') or '',
        'proveedor': (
            operacion.PRO_NID.SN_CRAZONSOCIAL if operacion.PRO_NID_id
            else getattr(detalle, 'CDO_CPRODUCTOR', '') or ''
        ),
        'cliente': citacion.SN_NID.SN_CRAZONSOCIAL if citacion.SN_NID_id else '',
        'pedido_sap': operacion.ONJ_CPURCHASE_ORDER or getattr(detalle, 'CDO_CPEDIDO_SAP', '') or '',
        'docentry': operacion.ONJ_CBASE_ENTRY or getattr(detalle, 'CDO_CDOCENTRY', '') or '',
        'base_line': operacion.ONJ_CBASE_LINE or snapshot.get('base_line') or '',
        'lote_sap': snapshot.get('lote_sap') or '',
        'tk_destino': nj_p2.destino_vigente_p2(p2_rel.CI_NID) if p2_rel else '',
        'modalidad': operacion.ONJ_CMODALIDAD,
        'estado': proceso.ONJP_CESTADO,
        'camion_id': CAMION_PATIO.objects.filter(CI_NID=citacion).values_list('id', flat=True).first(),
    }


def buscar_procesos_vivos(empresa_id, patente=None, guia=None):
    """Retorna todos los P3 vivos compatibles, sin elegir candidatos arbitrariamente."""
    try:
        empresa_id = int(empresa_id)
    except (TypeError, ValueError):
        return []
    if empresa_id != EMPRESA_NJ:
        return []
    patente = normalizar_patente(patente)
    guia = str(guia or '').strip().casefold()
    if not patente and not guia:
        return []

    candidatos = []
    procesos = OPERACION_NEW_JERSEY_PROCESO.objects.select_related(
        'CI_NID__detalle_operacional', 'CI_NID__SN_NID', 'ONJ_NID__PRO_NID',
    ).filter(
        EP_NID_id=EMPRESA_NJ,
        ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
        ONJP_CESTADO=OPERACION_NEW_JERSEY_PROCESO.Estado.EN_PROCESO,
        ONJ_NID__ONJ_BHABILITADO=True,
    )
    for proceso in procesos:
        if not _proceso_p3_vivo(proceso):
            continue
        datos = datos_proceso_p3(proceso)
        if patente and normalizar_patente(datos['patente_esperada']) != patente:
            continue
        if guia and str(datos['guia'] or '').strip().casefold() != guia:
            continue
        candidatos.append(datos)
    return candidatos


def buscar_procesos_vivos_por_patente(patente, empresa_id):
    return buscar_procesos_vivos(empresa_id, patente=patente)


def consultar_proceso_vivo_por_patente(patente, empresa_id):
    candidatos = buscar_procesos_vivos_por_patente(patente, empresa_id)
    if len(candidatos) > 1:
        raise ProcesosVivosPatenteAmbiguos(
            'La patente está asociada a más de un proceso operativo vivo. Debe corregirse la inconsistencia antes de continuar.'
        )
    return candidatos[0] if candidatos else None


@transaction.atomic
def confirmar_camion_p3(
    citacion_id,
    patente,
    usuario,
    *,
    transportista_id=None,
    empresa_transporte=None,
    nombre_conductor='',
    rut_conductor='',
    codigo_pais='',
    telefono_conductor='',
):
    if not puede_ingreso_p3(usuario, {'ASISTENTE RECEPCION'}):
        raise PermissionError('Solo Asistente Recepción de empresa 2 puede confirmar el camión P3.')
    patente = normalizar_patente(patente)
    citacion = CITACION.objects.select_for_update(of=('self',)).select_related(
        'EP_NID', 'PL_NID', 'SC_NID', 'SN_NID', 'detalle_operacional'
    ).get(pk=citacion_id, EP_NID_id=EMPRESA_NJ, CI_BHABILITADO=True, CI_BARCHIVADO=False)
    if citacion.SC_NID.SE_CCODIGO != SECUENCIA_P3 or not citacion.SC_NID.SE_BHABILITADO:
        raise ValueError('La secuencia no corresponde a New Jersey P3.')
    proceso = OPERACION_NEW_JERSEY_PROCESO.objects.select_for_update(of=('self',)).select_related(
        'ONJ_NID__PRO_NID'
    ).get(
        CI_NID=citacion,
        EP_NID_id=EMPRESA_NJ,
        ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
    )
    if not _proceso_p3_vivo(proceso):
        raise ValueError('El proceso P3 ya no está activo.')
    datos = datos_proceso_p3(proceso)
    transportista_esperado = str(datos.get('transportista_id') or '').strip()
    transportista_recibido = str(transportista_id or '').strip()
    if transportista_id is not None and transportista_recibido != transportista_esperado:
        raise ValueError('La empresa de transporte no coincide con la planificada para P3.')
    empresa_esperada = ' '.join(str(datos.get('empresa_transporte') or '').split())
    empresa_recibida = ' '.join(str(empresa_transporte or '').split())
    if empresa_transporte is not None and empresa_recibida.casefold() != empresa_esperada.casefold():
        raise ValueError('La empresa de transporte no coincide con la planificada para P3.')
    esperada = normalizar_patente(datos['patente_esperada'])
    if not patente or patente != esperada:
        raise ValueError('La patente ingresada no coincide con la patente planificada para P3.')
    existentes = list(CAMION_PATIO.objects.select_for_update().filter(CI_NID=citacion).order_by('id')[:2])
    if len(existentes) > 1:
        raise ValueError('La citación P3 tiene más de un CAMION_PATIO asociado.')
    if existentes:
        camion = existentes[0]
        if normalizar_patente(camion.CPA_CPATENTE) != esperada:
            raise ValueError('El CAMION_PATIO existente no coincide con la patente planificada para P3.')
        exigir_camion_patio_valido(
            camion, citacion=citacion, validar_coherencia=True,
        )
        enviar_camion_p3_a_guardia(citacion, usuario)
        return camion, False
    otros = [
        camion for camion in CAMION_PATIO.objects.select_for_update(of=('self',)).select_related('CI_NID').filter(
            EP_NID_id=EMPRESA_NJ,
            CPA_CESTADO__in=CAMION_PATIO.ESTADOS_ACTIVOS,
        ).exclude(CI_NID=citacion)
        if (
            normalizar_patente(camion.CPA_CPATENTE) == esperada
            and _camion_patio_bloquea_ingreso_p3(camion)
        )
    ]
    if otros:
        anterior = otros[0]
        referencia = (
            f'la citación #{anterior.CI_NID_id}'
            if anterior.CI_NID_id else f'el camión en patio #{anterior.id}'
        )
        raise ValueError(
            f'No se puede confirmar el ingreso P3 porque la patente {esperada} '
            f'mantiene un movimiento activo asociado a {referencia}.'
        )
    detalle = citacion.detalle_operacional
    modalidad = exigir_modalidad_transporte(
        modalidad='TERRAMAR',
        transportista_declarado=empresa_esperada,
        empresa_id=EMPRESA_NJ,
        citacion=citacion,
        validar_coherencia=True,
    ).modalidad
    camion = CAMION_PATIO.objects.create(
        EP_NID=citacion.EP_NID,
        CI_NID=citacion,
        transporte_a_cargo=modalidad,
        CPA_CPATENTE=esperada,
        CPA_CNOMBRE_CONDUCTOR=str(nombre_conductor or '').strip(),
        CPA_CRUT_CONDUCTOR=str(rut_conductor or '').strip(),
        CPA_CTELEFONO_CONDUCTOR=str(telefono_conductor or '').strip(),
        CPA_CCODIGO_PAIS_TELEFONO=str(codigo_pais or '').strip(),
        CPA_CTRANSPORTISTA_DECLARADO=empresa_esperada,
        CPA_CPROVEEDOR_DECLARADO=datos['proveedor'],
        CPA_CCLIENTE_DECLARADO=datos['cliente'],
        CPA_CPRODUCTO_DECLARADO=datos['producto'],
        CPA_CINSUMO_DECLARADO_GUIA=datos['producto'],
        CPA_CTIPO_RECEPCION=datos['tipo_recepcion'],
        CPA_CCDA=datos['cda'],
        CPA_CDI=datos['di'],
        CPA_CNAVE_NAVIERA=datos['naviera'],
        CPA_CFECHAPRODUCCION=_normalizar_fecha_camion_patio(datos['fecha_produccion'], 'La fecha de producción'),
        CPA_CFECHAVENCIMIENTOPRODUCTO=_normalizar_fecha_camion_patio(datos['fecha_vencimiento'], 'La fecha de vencimiento'),
        CPA_CTIPO_DOCUMENTO=citacion.CI_CTIPODOCUMENTO or CAMION_PATIO.TIPO_DOCUMENTO_GUIA_DESPACHO,
        CPA_CNUMERO_GUIA=datos['guia'],
        CPA_CBL=datos['bl'],
        CPA_CLOTE_CONTENEDOR=datos['contenedor'],
        CPA_COBSERVACION=f'New Jersey P3 · Operación #{proceso.ONJ_NID_id}',
        CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        US_GUARDIA_ID=usuario,
        US_ASOCIA_ID=usuario,
        CPA_FFECHAASOCIACION=timezone.now(),
    )
    CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
        CPA_NID=camion,
        CI_NID=citacion,
        PL_NID=citacion.PL_NID,
        EP_NID=citacion.EP_NID,
        CPTR_CPATENTE_CONSULTADA=patente,
        CPTR_CRESULTADO_BUSQUEDA=RESULTADO_PATIO_P3,
        CPTR_BCARGADO_DESDE_PLANIFICACION=True,
        CPTR_CPATENTE_PLANIFICADA=esperada,
        CPTR_CPATENTE_LLEGADA=esperada,
        CPTR_CGUIA_ESPERADA=datos['guia'],
        CPTR_CGUIA_RECIBIDA=datos['guia'],
        CPTR_CRESULTADO_GUIA='COINCIDE',
        US_NID=usuario,
        CPTR_FFECHACONSULTA=timezone.now(),
    )
    citacion.CI_CESTADO = ESTADO_CITACION_P3_CAMION_CONFIRMADO
    citacion.CI_FFECHAINICIO = citacion.CI_FFECHAINICIO or timezone.now()
    citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHAINICIO'])
    enviar_camion_p3_a_guardia(citacion, usuario)
    OPERACION_PLANTA_LOG.objects.create(
        US_NID=usuario,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO='Confirmar Camión P3',
        OPL_CPERFIL_RESPONSABLE='ASISTENTE RECEPCION',
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        OPL_COBSERVACION=json.dumps({
            'operacion_new_jersey': proceso.ONJ_NID_id,
            'citacion_p3': citacion.id,
            'patente_consultada': patente,
            'patente_esperada': esperada,
            'transportista': datos['empresa_transporte'],
            'usuario': getattr(usuario, 'username', ''),
            'fecha_hora': timezone.now().isoformat(),
        }, ensure_ascii=False),
    )
    return camion, True

@transaction.atomic
def reparar_transicion_guardia_p3(citacion_id):
    """Convierte la transición legacy P3 a la aprobación canónica hacia Guardia."""
    citacion = CITACION.objects.select_for_update().select_related(
        'EP_NID', 'SC_NID', 'PL_NID'
    ).get(pk=citacion_id, CI_BARCHIVADO=False)

    if citacion.EP_NID_id != EMPRESA_NJ or not citacion.SC_NID or citacion.SC_NID.SE_CCODIGO != SECUENCIA_P3:
        raise ValueError('La citación indicada no corresponde a New Jersey P3 de Empresa 2.')

    relacion_p3 = OPERACION_NEW_JERSEY_PROCESO.objects.select_for_update().filter(
        CI_NID=citacion,
        EP_NID_id=EMPRESA_NJ,
        ONJP_CTIPO=OPERACION_NEW_JERSEY_PROCESO.TipoProceso.PROCESO_3,
    ).first()
    if not relacion_p3:
        raise ValueError('La citación no tiene una relación New Jersey P3 válida.')

    transiciones_erroneas = SYSLOGGER.objects.select_for_update().filter(
        LOG_COPERACION='ENVIA_CD_NEXT',
        LOG_CADD1=str(citacion.id),
    )
    aprobacion_existente = SYSLOGGER.objects.filter(
        LOG_COPERACION='APRUEBA_AR',
        LOG_CADD1=str(citacion.id),
    ).exists()
    if not transiciones_erroneas.exists() and not aprobacion_existente:
        raise ValueError('La citación P3 no registra una aprobación de Asistente Recepción para reparar.')

    syslogger_corregidos = transiciones_erroneas.update(LOG_COPERACION='APRUEBA_AR')
    etapas_corregidas = ETAPA_LOG.objects.select_for_update().filter(
        CI_NID=citacion,
        EL_CACCION='ENVIA_CD_NEXT',
    ).update(EL_CACCION='APRUEBA_ASISTENTE')

    if SYSLOGGER.objects.filter(
        LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        LOG_CADD1=str(citacion.id),
    ).exists():
        responsable_siguiente = 'OPERACION_PLANTA'
    elif SYSLOGGER.objects.filter(
        LOG_COPERACION='ENVIA_GUARDIA_PORTERIA',
        LOG_CADD1=str(citacion.id),
    ).exists():
        responsable_siguiente = 'GUARDIA_PORTERIA'
    else:
        responsable_siguiente = 'GUARDIA'

    return {
        'citacion_id': citacion.id,
        'planificacion_id': citacion.PL_NID_id,
        'syslogger_corregidos': syslogger_corregidos,
        'etapas_corregidas': etapas_corregidas,
        'responsable_siguiente': responsable_siguiente,
        'aprobacion_conservada': SYSLOGGER.objects.filter(
            LOG_COPERACION='APRUEBA_AR',
            LOG_CADD1=str(citacion.id),
        ).exists(),
    }
