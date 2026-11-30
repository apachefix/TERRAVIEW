"""Despacho de servicios: secuencia y datos propios, sin alterar Recepción Servicio."""

import logging
import uuid
from datetime import time, timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import recepcion_servicio as rs
from .models import (
    CALENDARIO, CITACION, DESPACHO_SERVICIO_DETALLE, DETALLE_SECUENCIA,
    EMPRESA, ETAPA, ETAPA_LOG, NOTIFICACION, OPERACION_PLANTA_LOG, PERFIL_USUARIO,
    PLANIFICACION, SECUENCIA, SOCIONEGOCIO, SYSLOGGER, USERS_EMPRESA,
)
from .sap_di_api import consultar_clientes_maestro_sap

logger = logging.getLogger(__name__)

SECUENCIA_CODIGO = 'DESPACHO_SERVICIO'
ESTADO_PLANIFICADA = rs.ESTADO_PLANIFICADA
PERFIL_GUARDIA_PORTERIA = 'GUARDIA_PORTERIA'
PERFIL_SERVICIO_SBH = 'SERVICIO_SBH'
PASO_PESAJE_ENTRADA = 'Pesaje Entrada'
PASO_CARGA = 'Carga Conforme'
PASO_PESAJE_SALIDA = 'Pesaje Salida'
PASO_DOCUMENTO = 'Emisión documento salida'
PASO_CONFIRMAR_SALIDA = 'Confirmar Salida'
ETAPAS = (
    (1, 'DS_PESAJE_ENTRADA', PASO_PESAJE_ENTRADA, 'OPERACION'),
    (2, 'DS_CARGA_CONFORME', PASO_CARGA, 'OPERACION'),
    (3, 'DS_PESAJE_SALIDA', PASO_PESAJE_SALIDA, 'OPERACION'),
    (4, 'DS_DOCUMENTO_SALIDA', PASO_DOCUMENTO, 'OPERACION'),
    (5, 'DS_CONFIRMAR_SALIDA', PASO_CONFIRMAR_SALIDA, 'SALIDA'),
)


def es_despacho_servicio(citacion):
    return bool(
        citacion and citacion.EP_NID_id in (1, 2)
        and str(citacion.CI_CTIPO or '').upper() == 'DESPACHO'
        and citacion.SC_NID_id
        and str(citacion.SC_NID.SE_CCODIGO or '').upper() == SECUENCIA_CODIGO
    )


def perfiles_paso(empresa_id, paso):
    if paso == PASO_CARGA:
        return ['ENCARGADO_BODEGA', 'ASISTENTE_BODEGA'] if empresa_id == 1 else [PERFIL_SERVICIO_SBH]
    return {
        PASO_PESAJE_ENTRADA: ['OPERADOR_ROMANA'],
        PASO_PESAJE_SALIDA: ['OPERADOR_ROMANA'],
        PASO_DOCUMENTO: ['ASISTENTE_DESPACHO'],
        PASO_CONFIRMAR_SALIDA: ['GUARDIA_PORTERIA'],
    }.get(paso, [])


def pasos_operacion(citacion):
    """Orden desde DETALLE_SECUENCIA, no desde el template."""
    pasos_precargados = getattr(citacion, '_pasos_operacion_servicio_precargados', None)
    if pasos_precargados is not None:
        return pasos_precargados
    etapas = DETALLE_SECUENCIA.objects.select_related('ET_NID').filter(
        SC_NID=citacion.SC_NID, EP_NID_id=citacion.EP_NID_id,
        SE_BHABILITADO=True,
    ).order_by('SE_NPASO', 'id')
    return [(item.ET_NID.ET_CNOMBRE, perfiles_paso(citacion.EP_NID_id, item.ET_NID.ET_CNOMBRE))
            for item in etapas]


def iniciar_etapa(citacion, usuario):
    primera = DETALLE_SECUENCIA.objects.select_related('ET_NID').filter(
        SC_NID=citacion.SC_NID, EP_NID_id=citacion.EP_NID_id, SE_BHABILITADO=True,
    ).order_by('SE_NPASO', 'id').first()
    if not primera or primera.ET_NID.ET_CNOMBRE != PASO_PESAJE_ENTRADA:
        raise ValueError('Despacho Servicio no tiene Pesaje Entrada como primera etapa activa.')
    etapa_log, _ = ETAPA_LOG.objects.get_or_create(
        CI_NID=citacion, EP_NID=citacion.EP_NID, SC_NID=citacion.SC_NID,
        ET_NID=primera.ET_NID, EL_FFECHAFIN__isnull=True,
        defaults={
            'US_INICIO_ID': usuario, 'EL_FFECHAINICIO': timezone.now(),
            'EL_CACCION': SECUENCIA_CODIGO,
        },
    )
    return etapa_log


def avanzar_etapa(citacion, usuario, paso):
    etapas = list(DETALLE_SECUENCIA.objects.select_related('ET_NID').filter(
        SC_NID=citacion.SC_NID, EP_NID_id=citacion.EP_NID_id, SE_BHABILITADO=True,
    ).order_by('SE_NPASO', 'id'))
    indice = next((i for i, item in enumerate(etapas) if item.ET_NID.ET_CNOMBRE == paso), None)
    if indice is None:
        return
    ahora = timezone.now()
    actual = ETAPA_LOG.objects.filter(
        CI_NID=citacion, SC_NID=citacion.SC_NID, ET_NID=etapas[indice].ET_NID,
        EL_FFECHAFIN__isnull=True,
    ).order_by('-id').first()
    if actual:
        actual.US_FIN_ID = usuario
        actual.EL_FFECHAFIN = ahora
        actual.save(update_fields=['US_FIN_ID', 'EL_FFECHAFIN'])
    elif not ETAPA_LOG.objects.filter(
        CI_NID=citacion, SC_NID=citacion.SC_NID, ET_NID=etapas[indice].ET_NID,
    ).exists():
        ETAPA_LOG.objects.create(
            CI_NID=citacion, EP_NID=citacion.EP_NID, SC_NID=citacion.SC_NID,
            ET_NID=etapas[indice].ET_NID, US_INICIO_ID=usuario, US_FIN_ID=usuario,
            EL_FFECHAINICIO=ahora, EL_FFECHAFIN=ahora, EL_CACCION=SECUENCIA_CODIGO,
        )
    if indice + 1 < len(etapas):
        siguiente = etapas[indice + 1].ET_NID
        ETAPA_LOG.objects.get_or_create(
            CI_NID=citacion, EP_NID=citacion.EP_NID, SC_NID=citacion.SC_NID,
            ET_NID=siguiente, EL_FFECHAFIN__isnull=True,
            defaults={
                'US_INICIO_ID': usuario, 'EL_FFECHAINICIO': ahora,
                'EL_CACCION': SECUENCIA_CODIGO,
            },
        )


def asegurar_configuracion(empresa, usuario):
    secuencia, _ = SECUENCIA.objects.get_or_create(
        EP_NID=empresa, SE_CCODIGO=SECUENCIA_CODIGO,
        defaults={
            'US_NID': usuario, 'SE_CTIPO': 'DESPACHO',
            'SE_CNOMBRE': 'Despacho Servicio', 'SE_BHABILITADO': True,
            'SE_FFECHAREGISTRO': timezone.now(),
        },
    )
    if secuencia.SE_CTIPO != 'DESPACHO':
        raise ValueError('La secuencia DESPACHO_SERVICIO tiene tipo inconsistente.')
    for numero, codigo, nombre, tipo in ETAPAS:
        etapa, _ = ETAPA.objects.get_or_create(
            EP_NID=empresa, ET_CCODIGO=codigo,
            defaults={
                'US_NID': usuario, 'ET_CTIPO': tipo, 'ET_CNOMBRE': nombre,
                'ET_NCANTIDADMAXIMA': 1, 'ET_BHABILITADO': True,
                'ET_BINTEGRARSAP': False, 'ET_FFECHAREGISTRO': timezone.now(),
            },
        )
        if etapa.ET_CNOMBRE != nombre:
            raise ValueError(f'La etapa {codigo} tiene nombre inconsistente.')
        DETALLE_SECUENCIA.objects.get_or_create(
            EP_NID=empresa, SC_NID=secuencia, ET_NID=etapa,
            defaults={
                'US_NID': usuario, 'SE_NPASO': numero,
                'SE_BHABILITADO': True, 'SE_BOBLIGATORIO': True,
            },
        )
    return secuencia


def usuarios_por_codigos(empresa_id, codigos):
    ids = USERS_EMPRESA.objects.filter(EP_NID_id=empresa_id).values('US_NID_id')
    return list(dict.fromkeys(
        rel.US_NID for rel in PERFIL_USUARIO.objects.select_related('US_NID').filter(
            US_NID_id__in=ids, US_NID__is_active=True,
            PE_BHABILITADO=True, PR_NID__PR_BHABILITADO=True,
            PR_NID__PR_CCODIGO__in=codigos,
        )
    ))


def usuario_es_servicio_sbh(usuario, empresa_id):
    """Perfil habilitado y empresa SBH, sin depender del nombre de usuario."""
    return bool(
        empresa_id == 2
        and getattr(usuario, 'is_authenticated', False)
        and getattr(usuario, 'is_active', False)
        and USERS_EMPRESA.objects.filter(EP_NID_id=2, US_NID=usuario).exists()
        and PERFIL_USUARIO.objects.filter(
            US_NID=usuario, PE_BHABILITADO=True,
            PR_NID__PR_BHABILITADO=True,
            PR_NID__PR_CCODIGO=PERFIL_SERVICIO_SBH,
        ).exists()
    )


def usuario_puede_paso(usuario, empresa_id, paso):
    if not (
        getattr(usuario, 'is_active', False)
        and USERS_EMPRESA.objects.filter(EP_NID_id=empresa_id, US_NID=usuario).exists()
    ):
        return False
    if getattr(usuario, 'is_superuser', False):
        return True
    return PERFIL_USUARIO.objects.filter(
        US_NID=usuario, PE_BHABILITADO=True,
        PR_NID__PR_BHABILITADO=True,
        PR_NID__PR_CCODIGO__in=perfiles_paso(empresa_id, paso),
    ).exists()


def _contenido_paso(citacion, paso):
    return f'Despacho Servicio #{citacion.id}: pendiente {paso}.'


def notificar_guardia_planificacion(citacion, emisor):
    url = f'{reverse("despacho_servicio_registro")}?_empresa_id={citacion.EP_NID_id}'
    return rs.notificar(
        citacion, emisor,
        usuarios_por_codigos(citacion.EP_NID_id, [PERFIL_GUARDIA_PORTERIA]),
        f'Despacho Servicio #{citacion.id}: planificación pendiente de ingreso.', url,
    )


def resolver_guardia_planificacion(citacion):
    return NOTIFICACION.objects.filter(
        EP_NID_id=citacion.EP_NID_id,
        NOT_CCONTENIDO=f'Despacho Servicio #{citacion.id}: planificación pendiente de ingreso.',
        NOT_CURL=f'{reverse("despacho_servicio_registro")}?_empresa_id={citacion.EP_NID_id}',
        NOT_BHABILITADO=True, NOT_BREAD=False,
    ).update(NOT_BREAD=True, NOT_FFECHALEIDO=timezone.now())


def notificar_paso(citacion, emisor, paso):
    url = f'{reverse("operacion_planta_citacion", args=[citacion.id])}?_empresa_id={citacion.EP_NID_id}'
    destinatarios = usuarios_por_codigos(
        citacion.EP_NID_id, perfiles_paso(citacion.EP_NID_id, paso),
    )
    if paso == PASO_PESAJE_ENTRADA and not destinatarios:
        logger.warning(
            'Despacho Servicio citacion=%s empresa=%s activo en Pesaje Entrada sin usuarios OPERADOR_ROMANA.',
            citacion.id, citacion.EP_NID_id,
        )
    return rs.notificar(
        citacion, emisor, destinatarios,
        _contenido_paso(citacion, paso), url,
    )


def transicion(citacion, emisor, paso_terminado):
    pasos = [nombre for nombre, _ in pasos_operacion(citacion)]
    if paso_terminado not in pasos:
        return
    avanzar_etapa(citacion, emisor, paso_terminado)
    url = f'{reverse("operacion_planta_citacion", args=[citacion.id])}?_empresa_id={citacion.EP_NID_id}'
    NOTIFICACION.objects.filter(
        EP_NID_id=citacion.EP_NID_id,
        NOT_CCONTENIDO=_contenido_paso(citacion, paso_terminado),
        NOT_CURL=url, NOT_BHABILITADO=True, NOT_BREAD=False,
    ).update(NOT_BREAD=True, NOT_FFECHALEIDO=timezone.now())
    indice = pasos.index(paso_terminado)
    if indice + 1 < len(pasos):
        notificar_paso(citacion, emisor, pasos[indice + 1])


def estado(detalle):
    citacion = detalle.CI_NID
    estado_citacion = str(citacion.CI_CESTADO or '').upper()
    if citacion.CI_FFECHATERMINO or estado_citacion == 'TERMINADO' or OPERACION_PLANTA_LOG.objects.filter(
        CI_NID=citacion, OPL_CPASO=PASO_CONFIRMAR_SALIDA,
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
    ).exists():
        return 'COMPLETADA'
    if citacion.CI_BARCHIVADO or (citacion.PL_NID_id and citacion.PL_NID.PL_BARCHIVADO) or estado_citacion in {'ANULADO', 'RECHAZADO', 'CANCELADO'}:
        return 'CERRADA'
    if estado_citacion == 'EN PROCESO' and citacion.CI_FFECHAINICIO and SYSLOGGER.objects.filter(
        EP_NID_id=citacion.EP_NID_id, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
        LOG_CADD1=str(citacion.id),
    ).exists():
        return 'ACTIVA'
    return 'PENDIENTE'


def listar(empresa_id, filtro='PENDIENTES'):
    detalles = DESPACHO_SERVICIO_DETALLE.objects.select_related(
        'CI_NID', 'CI_NID__PL_NID', 'CI_NID__EP_NID', 'CLI_NID',
        'DSD_TRANSPORTISTA_NID',
    ).filter(
        EP_NID_id=empresa_id, CI_NID__CI_BHABILITADO=True,
        CI_NID__SC_NID__SE_CCODIGO=SECUENCIA_CODIGO,
    ).order_by('-CI_NID__CI_FFECHACITACION', '-id')
    return [{'detalle': detalle, 'estado': actual} for detalle in detalles
            if (actual := estado(detalle)) and (
                filtro == 'TODOS' or
                (filtro == 'PENDIENTES' and actual == 'PENDIENTE') or
                (filtro == 'ACTIVOS' and actual == 'ACTIVA') or
                (filtro == 'COMPLETADOS' and actual == 'COMPLETADA')
            )]


def pendientes_por_patente(empresa_id, patente):
    patente = rs.normalizar_patente(patente)
    if not patente:
        return []
    return [detalle for detalle in DESPACHO_SERVICIO_DETALLE.objects.select_related(
        'CI_NID', 'CI_NID__PL_NID', 'CI_NID__EP_NID', 'CI_NID__SC_NID', 'CLI_NID',
        'DSD_TRANSPORTISTA_NID',
    ).filter(
        EP_NID_id=empresa_id, DSD_CPATENTE=patente,
        CI_NID__CI_BHABILITADO=True,
        CI_NID__SC_NID__SE_CCODIGO=SECUENCIA_CODIGO,
    ).order_by('CI_NID__CI_FFECHACITACION', 'id') if estado(detalle) == 'PENDIENTE']


def crear_planificacion(empresa_id, usuario, datos):
    if empresa_id not in (1, 2):
        raise ValueError('Despacho Servicio solo está disponible para Terramar y Aceites SBH.')
    tipo = str(datos.get('tipo_servicio') or '').strip().upper()
    if tipo not in {valor for valor, _ in DESPACHO_SERVICIO_DETALLE._meta.get_field('DSD_CTIPO_SERVICIO').choices}:
        raise ValueError('Seleccione un tipo de servicio válido.')
    patente = rs.normalizar_patente(datos.get('patente'))
    chofer = ' '.join(str(datos.get('nombre_chofer') or '').split())
    cardcode = str(datos.get('cliente_cardcode') or '').strip()
    tipo_transportista = str(datos.get('transportista_tipo') or '').strip().upper()
    tipos_transportista = {
        valor for valor, _ in DESPACHO_SERVICIO_DETALLE.TipoTransportista.choices
    }
    if tipo_transportista not in tipos_transportista:
        raise ValueError('Seleccione si el transportista es Maestro o Externo / Manual.')
    transportista_manual = ' '.join(str(
        datos.get('transportista_manual_nombre') or datos.get('transportista') or ''
    ).split())
    rut_transportista_manual = ' '.join(str(
        datos.get('transportista_manual_rut') or ''
    ).split())
    transportista_maestro_id = str(datos.get('transportista_maestro_id') or '').strip()
    if tipo_transportista == DESPACHO_SERVICIO_DETALLE.TipoTransportista.MANUAL:
        if not transportista_manual:
            raise ValueError('Debe ingresar el nombre del transportista externo/manual.')
        if len(transportista_manual) > 128:
            raise ValueError('El transportista no puede superar 128 caracteres.')
        if len(rut_transportista_manual) > 32:
            raise ValueError('El RUT del transportista no puede superar 32 caracteres.')
    elif not transportista_maestro_id:
        raise ValueError('Debe seleccionar un transportista del maestro.')
    observacion = str(datos.get('observacion') or '').strip()
    if not patente or not chofer or not cardcode or len(cardcode) > 128:
        raise ValueError('Debe ingresar cliente SAP, patente y chofer válidos.')
    try:
        clave = uuid.UUID(str(datos.get('idempotencia') or ''))
    except (TypeError, ValueError, AttributeError):
        raise ValueError('La solicitud de planificación no tiene una clave válida.')
    fecha_citacion = rs._fecha_hora(datos.get('fecha'), datos.get('hora'))
    try:
        clientes_sap = consultar_clientes_maestro_sap(empresa_id, cardcode=cardcode)
    except Exception as exc:
        raise ValueError('No fue posible consultar clientes SAP.') from exc
    fila = next((f for f in clientes_sap if str(f.get('CardCode') or '').strip() == cardcode), None)
    if not fila:
        raise ValueError('El cliente SAP no existe o no está activo para esta empresa.')
    nombre = str(fila.get('CardName') or '').strip()
    rut = str(fila.get('LicTradNum') or '').strip()
    if not nombre or not rut or len(nombre) > 128 or len(rut) > 128:
        raise ValueError('El cliente SAP no tiene nombre o RUT válido.')
    with transaction.atomic():
        empresa = EMPRESA.objects.select_for_update().get(pk=empresa_id)
        existente = DESPACHO_SERVICIO_DETALLE.objects.select_related('CI_NID').filter(DSD_CIDEMPOTENCIA=clave).first()
        if existente:
            if existente.EP_NID_id != empresa_id or existente.US_NID_id != usuario.id:
                raise ValueError('La clave de planificación ya fue utilizada.')
            return existente, False
        transportista_maestro = None
        if tipo_transportista == DESPACHO_SERVICIO_DETALLE.TipoTransportista.MAESTRO:
            transportista_maestro = SOCIONEGOCIO.objects.filter(
                pk=transportista_maestro_id,
                EP_NID=empresa,
                SN_CTIPO='S',
                SN_BHABILITADO=True,
            ).first()
            if transportista_maestro is None:
                raise ValueError(
                    'La empresa de transporte no pertenece al maestro habilitado de la empresa activa.'
                )
            transportista = ' '.join(str(transportista_maestro.SN_CRAZONSOCIAL or '').split())
            rut_transportista = str(transportista_maestro.SN_CRUT or '').strip()
            if not transportista:
                raise ValueError('El transportista del maestro no tiene una razón social válida.')
        else:
            transportista = transportista_manual
            rut_transportista = rut_transportista_manual
        cliente = SOCIONEGOCIO.objects.filter(
            EP_NID=empresa, SN_CCODIGO_SAP=cardcode, SN_CTIPO='C',
        ).order_by('id').first()
        if cliente is None:
            cliente = SOCIONEGOCIO.objects.create(
                EP_NID=empresa, SN_CCODIGO_SAP=cardcode, SN_CRAZONSOCIAL=nombre,
                SN_CRUT=rut, SN_CTIPO='C', SN_BHABILITADO=True,
            )
        else:
            cliente.SN_CRAZONSOCIAL = nombre
            cliente.SN_CRUT = rut
            cliente.SN_BHABILITADO = True
            cliente.save(update_fields=['SN_CRAZONSOCIAL', 'SN_CRUT', 'SN_BHABILITADO'])
        secuencia = asegurar_configuracion(empresa, usuario)
        fecha = timezone.localtime(fecha_citacion).date()
        calendario, _ = CALENDARIO.objects.get_or_create(
            EP_NID=empresa, CA_NDIA=fecha.day, CA_NMES=fecha.month,
            CA_NANO=fecha.year, CA_CNOMBRE=f'Despacho Servicio {fecha:%Y-%m-%d}',
            defaults={
                'US_NID': usuario, 'CA_FHORA_APERTURA': time(0, 0),
                'CA_FHORA_CIERRE': time(23, 59), 'CA_NCANTIDADCUPOS': 9999,
                'CA_BHABILITADO': True,
            },
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=usuario, EP_NID=empresa, CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO', PL_FFECHAREGISTRO=timezone.now(),
            PL_FFECHAINICIO=fecha_citacion,
            PL_FFECHAFIN=fecha_citacion + timedelta(hours=1), PL_NCANTIDADCUPOS=1,
        )
        citacion = CITACION.objects.create(
            US_NID=usuario, EP_NID=empresa, PL_NID=planificacion,
            SN_NID=cliente, SC_NID=secuencia,
            CI_FFECHAREGISTRO=timezone.now(), CI_FFECHACITACION=fecha_citacion,
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO=ESTADO_PLANIFICADA,
            CI_CCOMENTARIO=observacion,
        )
        detalle = DESPACHO_SERVICIO_DETALLE.objects.create(
            EP_NID=empresa, CI_NID=citacion, CLI_NID=cliente,
            DSD_CTIPO_SERVICIO=tipo, DSD_CPATENTE=patente,
            DSD_CNOMBRE_CHOFER=chofer, DSD_CTRANSPORTISTA=transportista,
            DSD_CTIPO_TRANSPORTISTA=tipo_transportista,
            DSD_TRANSPORTISTA_NID=transportista_maestro,
            DSD_CRUT_TRANSPORTISTA=rut_transportista or None,
            DSD_COBSERVACION=observacion, US_NID=usuario,
            DSD_CIDEMPOTENCIA=clave,
        )
        SYSLOGGER.objects.create(
            US_NID=usuario,
            EP_NID=empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='DESPACHO_SERVICIO',
            LOG_COPERACION='PLANIF_DS_TRANSPORTE',
            LOG_CADD1=str(citacion.id),
            LOG_CADD2=tipo_transportista,
            LOG_CDESCRIPCION=(
                f'Transportista planificado: tipo_transportista={tipo_transportista}; '
                f'nombre_transportista={transportista}; '
                f'rut_transportista={rut_transportista or "SIN INFORMAR"}.'
            )[:1024],
        )
        notificar_guardia_planificacion(citacion, usuario)
        return detalle, True
