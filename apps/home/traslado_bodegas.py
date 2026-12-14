"""Proceso Terramar de traslado entre bodegas, aislado de Recepción/Despacho SAP."""

import os
import uuid
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_http_methods, require_POST

from .catalogo_insumos_terramar import queryset_insumos_recepcion_terramar
from .services.camion_patio_modalidad import (
    ModalidadTransporteInvalida,
    exigir_camion_patio_valido,
    exigir_citacion_camiones_validos,
    exigir_modalidad_transporte,
)
from .models import (
    CALENDARIO, CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CITACION, CITACION_DOCUMENTO, CONDUCTOR, DETALLE_SECUENCIA, EMPRESA, ETAPA,
    ETAPA_LOG, NOTIFICACION, OPERACION_PLANTA_LOG, PERFIL_USUARIO,
    PLANIFICACION, SECUENCIA, SOCIONEGOCIO, SYSLOGGER, TARIFA_GLOBAL,
    TRASLADO_BODEGA_COMENTARIO, TRASLADO_BODEGA_DETALLE,
    TRASLADO_BODEGA_UBICACION, USERS_EMPRESA,
)

EMPRESA_TERRAMAR = 1
SECUENCIA_CODIGO = 'TRASLADO_ENTRE_BODEGAS_TERRAMAR'
TIPO_PROCESO = 'TRASLADO_BODEGAS'

PERFIL_PLANIFICADOR = 'PLAN'
PERFIL_GUARDIA = 'GUARDIA'
PERFIL_PORTERIA = 'GUARDIA_PORTERIA'
PERFIL_BODEGA_INTERNA = 'ASISTENTE_BODEGA'
PERFIL_BODEGA_EXTERNA = 'ASISTENTE_BODEGA_EXTERNO'
PERFIL_ASISTENTE_DESPACHO = 'ASISTENTE_DESPACHO'
PERFILES_CONSULTA_CONTROL_CAMION = {
    PERFIL_BODEGA_INTERNA,
    PERFIL_BODEGA_EXTERNA,
}

PASO_LLEGADA = 'LLEGADA_PATIO'
PASO_SOLICITAR = 'SOLICITAR_MOVIMIENTO'
PASO_CONTROL_PATIO = 'CONTROL_PATIO'
PASO_PORTERIA_INICIAL = 'PORTERIA_INGRESO_INICIAL'
PASO_CARGA = 'CARGA_CONFORME'
PASO_CRUCE = 'CRUCE_PORTERIA_DESTINO'
PASO_DESCARGA = 'DESCARGA_CONFORME'
PASO_CIERRE = 'CIERRE_TRASLADO'

ETAPAS = (
    (1, PASO_LLEGADA, 'Llegada Patio', 'OPERACION'),
    (2, PASO_SOLICITAR, 'Validar / solicitar movimiento', 'OPERACION'),
    (3, PASO_CONTROL_PATIO, 'Control Patio', 'OPERACION'),
    (4, PASO_PORTERIA_INICIAL, 'Autorizar ingreso inicial', 'OPERACION'),
    (5, PASO_CARGA, 'Carga Conforme', 'OPERACION'),
    (6, PASO_CRUCE, 'Cruce de Portería', 'OPERACION'),
    (7, PASO_DESCARGA, 'Descarga Conforme', 'OPERACION'),
    (8, PASO_CIERRE, 'Cierre traslado', 'SALIDA'),
)

TIPOS_DOCUMENTO = {
    'GUIA': CITACION_DOCUMENTO.TIPO_TRASLADO_GUIA,
    'FOTO': CITACION_DOCUMENTO.TIPO_TRASLADO_FOTO,
    'ENTREGA': CITACION_DOCUMENTO.TIPO_TRASLADO_ENTREGA,
    'OTRO': CITACION_DOCUMENTO.TIPO_TRASLADO_OTRO,
}

ORIGEN_DOCUMENTO_OPERACION = 'TRASLADO_BODEGAS'
MENSAJE_GUIA_CARGA_REQUERIDA = 'Debe adjuntar la Guía antes de finalizar Carga Conforme.'


def es_traslado(citacion):
    return bool(
        citacion and citacion.EP_NID_id == EMPRESA_TERRAMAR
        and getattr(citacion, 'SC_NID_id', None)
        and str(citacion.SC_NID.SE_CCODIGO or '').strip().upper() == SECUENCIA_CODIGO
    )


def _normalizar_patente(valor):
    return ''.join(c for c in str(valor or '').upper() if c.isalnum())[:32]


def _tiene_empresa(usuario):
    return bool(
        getattr(usuario, 'is_active', False)
        and USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=EMPRESA_TERRAMAR).exists()
    )


def _codigos_perfil(usuario):
    return set(PERFIL_USUARIO.objects.filter(
        US_NID=usuario, PE_BHABILITADO=True, PR_NID__PR_BHABILITADO=True,
    ).values_list('PR_NID__PR_CCODIGO', flat=True))


def usuario_puede_planificar(usuario):
    return bool(
        _tiene_empresa(usuario)
        and (getattr(usuario, 'is_superuser', False) or PERFIL_PLANIFICADOR in _codigos_perfil(usuario))
    )


def usuario_puede_ver(usuario):
    return bool(
        _tiene_empresa(usuario)
        and (
            getattr(usuario, 'is_superuser', False)
            or _codigos_perfil(usuario) & {
                PERFIL_PLANIFICADOR, PERFIL_GUARDIA, PERFIL_PORTERIA,
                PERFIL_BODEGA_INTERNA, PERFIL_BODEGA_EXTERNA,
                PERFIL_ASISTENTE_DESPACHO,
            }
        )
    )


def usuario_puede_consultar_control_camion(usuario, empresa_id):
    """Consulta de patio para Bodega; no concede ninguna mutación de CAMION_PATIO."""
    return bool(
        str(empresa_id or '') == str(EMPRESA_TERRAMAR)
        and _tiene_empresa(usuario)
        and _codigos_perfil(usuario) & PERFILES_CONSULTA_CONTROL_CAMION
    )


def _perfil_ubicacion(ubicacion):
    ambito = getattr(ubicacion, 'TBU_CAMBITO', ubicacion)
    return (
        PERFIL_BODEGA_INTERNA
        if ambito == TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA
        else PERFIL_BODEGA_EXTERNA
    )


def pasos(detalle):
    origen = detalle.origen_nombre
    destino = detalle.destino_nombre
    origen_ambito = detalle.origen_ambito
    destino_ambito = detalle.destino_ambito
    resultado = [
        (PASO_LLEGADA, 'Llegada Patio', PERFIL_GUARDIA),
        (PASO_SOLICITAR, f'Solicitar movimiento desde {origen}', _perfil_ubicacion(origen_ambito)),
        (PASO_CONTROL_PATIO, 'Control Patio', PERFIL_GUARDIA),
    ]
    if origen_ambito == TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA:
        resultado.append((
            PASO_PORTERIA_INICIAL,
            f'Autorizar ingreso inicial a Planta / {origen}',
            PERFIL_PORTERIA,
        ))
    resultado.append((PASO_CARGA, f'Carga Conforme - {origen}', _perfil_ubicacion(origen_ambito)))
    if detalle.cruza_porteria:
        etiqueta = (
            f'Autorizar salida hacia {destino}'
            if origen_ambito == TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA
            else f'Autorizar ingreso a Planta / {destino}'
        )
        resultado.append((PASO_CRUCE, etiqueta, PERFIL_PORTERIA))
    resultado.append((PASO_DESCARGA, f'Descarga Conforme - {destino}', _perfil_ubicacion(destino_ambito)))
    resultado.append((
        PASO_CIERRE,
        'Confirmar retiro y cerrar traslado',
        PERFIL_PORTERIA,
    ))
    return resultado


def paso_actual(detalle):
    completados = set(OPERACION_PLANTA_LOG.objects.filter(
        CI_NID=detalle.CI_NID,
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
    ).values_list('OPL_CPASO', flat=True))
    return next((paso for paso in pasos(detalle) if paso[1] not in completados), None)


def usuario_puede_paso(usuario, detalle, paso=None):
    if not _tiene_empresa(usuario):
        return False
    if getattr(usuario, 'is_superuser', False):
        return True
    paso = paso or paso_actual(detalle)
    return bool(paso and paso[2] in _codigos_perfil(usuario))


def usuario_tiene_pendiente(usuario):
    if not usuario_puede_ver(usuario):
        return False
    for detalle in TRASLADO_BODEGA_DETALLE.objects.select_related(
        'CI_NID', 'TBU_ORIGEN_NID', 'TBU_DESTINO_NID',
    ).filter(EP_NID_id=EMPRESA_TERRAMAR).exclude(TBD_CESTADO=TRASLADO_BODEGA_DETALLE.ESTADO_COMPLETADO):
        if usuario_puede_paso(usuario, detalle):
            return True
    return False


def _usuarios_perfil(codigo):
    ids_empresa = USERS_EMPRESA.objects.filter(EP_NID_id=EMPRESA_TERRAMAR).values('US_NID_id')
    return list({rel.US_NID for rel in PERFIL_USUARIO.objects.select_related('US_NID').filter(
        US_NID_id__in=ids_empresa, US_NID__is_active=True, PE_BHABILITADO=True,
        PR_NID__PR_BHABILITADO=True, PR_NID__PR_CCODIGO=codigo,
    )})


def _notificar(detalle, emisor, paso):
    url = reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]) + '?_empresa_id=1'
    for receptor in _usuarios_perfil(paso[2]):
        NOTIFICACION.objects.get_or_create(
            USER_SENDER_ID=emisor, USER_RECEIVER_ID=receptor, EP_NID_id=EMPRESA_TERRAMAR,
            NOT_CCONTENIDO=f'Traslado #{detalle.CI_NID_id}: pendiente {paso[1]}.',
            NOT_CURL=url, NOT_BHABILITADO=True, NOT_BREAD=False,
        )


def _resolver_notificacion(detalle, paso):
    contenido = f'Traslado #{detalle.CI_NID_id}: pendiente {paso[1]}.'
    return NOTIFICACION.objects.filter(
        EP_NID=detalle.EP_NID,
        NOT_CCONTENIDO=contenido,
        NOT_BHABILITADO=True,
        NOT_BREAD=False,
    ).update(NOT_BREAD=True, NOT_FFECHALEIDO=timezone.now())


def asegurar_configuracion(usuario):
    empresa = EMPRESA.objects.get(pk=EMPRESA_TERRAMAR)
    secuencia, _ = SECUENCIA.objects.get_or_create(
        EP_NID=empresa, SE_CCODIGO=SECUENCIA_CODIGO,
        defaults={
            'US_NID': usuario, 'SE_CTIPO': 'DESPACHO',
            'SE_CNOMBRE': 'Traslado entre bodegas Terramar',
            'SE_BHABILITADO': True, 'SE_FFECHAREGISTRO': timezone.now(),
        },
    )
    if secuencia.SE_CTIPO != 'DESPACHO':
        raise ValueError('La secuencia de traslado tiene un tipo técnico incompatible.')
    for numero, codigo, nombre, tipo in ETAPAS:
        etapa, _ = ETAPA.objects.get_or_create(
            EP_NID=empresa, ET_CCODIGO=f'TB_{codigo}',
            defaults={
                'US_NID': usuario, 'ET_CTIPO': tipo, 'ET_CNOMBRE': nombre,
                'ET_NCANTIDADMAXIMA': 1, 'ET_BHABILITADO': True,
                'ET_BINTEGRARSAP': False, 'ET_FFECHAREGISTRO': timezone.now(),
            },
        )
        DETALLE_SECUENCIA.objects.get_or_create(
            EP_NID=empresa, SC_NID=secuencia, ET_NID=etapa,
            defaults={
                'US_NID': usuario, 'SE_NPASO': numero,
                'SE_BHABILITADO': True, 'SE_BOBLIGATORIO': True,
            },
        )
    return secuencia


def _fecha_hora(fecha, hora):
    try:
        valor = datetime.combine(
            datetime.strptime(fecha, '%Y-%m-%d').date(),
            datetime.strptime(hora, '%H:%M').time(),
        )
    except (TypeError, ValueError):
        raise ValueError('Debe ingresar una fecha y hora válidas.')
    return timezone.make_aware(valor, timezone.get_current_timezone())


def crear_planificacion(usuario, datos):
    if not usuario_puede_planificar(usuario):
        raise PermissionDenied
    origen = str(datos.get('origen') or '').strip()
    destino = str(datos.get('destino') or '').strip()
    origen_ambito = str(datos.get('origen_ambito') or '').strip().upper()
    destino_ambito = str(datos.get('destino_ambito') or '').strip().upper()
    if not origen or not destino:
        raise ValueError('Debe ingresar la bodega de origen y la bodega de destino.')
    normalizar_ubicacion = lambda valor: ' '.join(str(valor or '').split()).casefold()
    if normalizar_ubicacion(origen) == normalizar_ubicacion(destino):
        raise ValueError('La bodega de origen debe ser distinta de la bodega de destino.')
    ambitos_validos = {
        TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA,
        TRASLADO_BODEGA_UBICACION.AMBITO_EXTERNO,
    }
    if origen_ambito not in ambitos_validos or destino_ambito not in ambitos_validos:
        raise ValueError('Debe indicar si el origen y el destino corresponden a Planta o Externa.')
    conductor = get_object_or_404(CONDUCTOR, pk=datos.get('conductor'), EP_NID_id=1, CON_BHABILITADO=True)
    transportista = get_object_or_404(
        SOCIONEGOCIO, pk=datos.get('transportista'), EP_NID_id=1, SN_CTIPO='S', SN_BHABILITADO=True,
    )
    tarifa = get_object_or_404(
        TARIFA_GLOBAL, pk=datos.get('tarifa'), EP_NID_id=1, SN_NID=transportista, TAR_BHABILITADO=True,
    )
    item_id = str(datos.get('insumo_item_id') or '').strip()
    item_maestro = (
        queryset_insumos_recepcion_terramar(EMPRESA_TERRAMAR)
        .filter(pk=int(item_id)).first()
        if item_id.isdigit() else None
    )
    if not item_maestro:
        raise ValueError('Debe seleccionar un insumo válido del catálogo de Recepción Terramar.')
    patente = _normalizar_patente(datos.get('patente'))
    codigo_insumo = str(item_maestro.IT_CCODIGO or '').strip()
    insumo = str(item_maestro.IT_CNOMBRE or '').strip()
    celular = str(datos.get('celular') or conductor.CON_CTELEFONO or '').strip()
    if not patente or not codigo_insumo or not insumo or not celular:
        raise ValueError('Insumo, conductor, celular y patente son obligatorios.')
    fecha_citacion = _fecha_hora(datos.get('fecha'), datos.get('hora'))
    try:
        idempotencia = uuid.UUID(str(datos.get('idempotencia') or ''))
    except (TypeError, ValueError, AttributeError):
        raise ValueError('La solicitud no tiene una clave de idempotencia válida.')

    with transaction.atomic():
        existente = TRASLADO_BODEGA_DETALLE.objects.select_related('CI_NID').filter(
            TBD_CIDEMPOTENCIA=idempotencia,
        ).first()
        if existente:
            if existente.US_NID_id != usuario.id:
                raise ValueError('La clave de planificación ya fue utilizada.')
            return existente, False
        empresa = EMPRESA.objects.select_for_update().get(pk=1)
        secuencia = asegurar_configuracion(usuario)
        fecha = timezone.localtime(fecha_citacion).date()
        calendario, _ = CALENDARIO.objects.get_or_create(
            EP_NID=empresa, CA_NDIA=fecha.day, CA_NMES=fecha.month, CA_NANO=fecha.year,
            CA_CNOMBRE=f'Traslado bodegas {fecha:%Y-%m-%d}',
            defaults={
                'US_NID': usuario, 'CA_FHORA_APERTURA': time(0, 0),
                'CA_FHORA_CIERRE': time(23, 59), 'CA_NCANTIDADCUPOS': 9999,
                'CA_BHABILITADO': True,
            },
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=usuario, EP_NID=empresa, CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO', PL_FFECHAREGISTRO=timezone.now(),
            PL_FFECHAINICIO=fecha_citacion, PL_FFECHAFIN=fecha_citacion + timedelta(hours=1),
            PL_NCANTIDADCUPOS=1,
        )
        citacion = CITACION.objects.create(
            US_NID=usuario, EP_NID=empresa, PL_NID=planificacion,
            SN_NID=transportista, PRO_NID=transportista, CON_NID=conductor, SC_NID=secuencia,
            RUT_NID=tarifa.RUT_NID, TAR_NID=tarifa,
            CI_FFECHAREGISTRO=timezone.now(), CI_FFECHACITACION=fecha_citacion,
            CI_NCUPO=1, CI_CTIPO='DESPACHO', CI_CESTADO='PLANIFICADO',
            CI_NVALORTARIFA=tarifa.TAR_NVALOR, CI_CTIPO_FLETE=TIPO_PROCESO,
            CI_CCOMENTARIO=str(datos.get('observacion') or '').strip(),
        )
        detalle = TRASLADO_BODEGA_DETALLE.objects.create(
            EP_NID=empresa, CI_NID=citacion,
            TBD_CORIGEN=origen, TBD_CDESTINO=destino,
            TBD_CORIGEN_AMBITO=origen_ambito,
            TBD_CDESTINO_AMBITO=destino_ambito,
            CON_NID=conductor,
            SN_TRANSPORTISTA_NID=transportista, TAR_NID=tarifa,
            IT_NID=item_maestro,
            TBD_CCONTENEDOR=str(datos.get('contenedor') or '').strip(),
            TBD_CITEM_CODE=codigo_insumo,
            TBD_CINSUMO=insumo,
            TBD_CCONDUCTOR=f'{conductor.CON_CNOMBRE} {conductor.CON_CAPELLIDO}'.strip(),
            TBD_CCELULAR=celular, TBD_CPATENTE=patente,
            TBD_CTRANSPORTISTA=transportista.SN_CRAZONSOCIAL,
            TBD_CTARIFA=tarifa.TAR_CNOMBRETARIFA,
            TBD_NVALOR_TARIFA=tarifa.TAR_NVALOR,
            TBD_COBSERVACION=str(datos.get('observacion') or '').strip(),
            US_NID=usuario, TBD_CIDEMPOTENCIA=idempotencia,
        )
        _notificar(detalle, usuario, pasos(detalle)[0])
        return detalle, True


def _completar_log(detalle, usuario, paso, observacion=''):
    OPERACION_PLANTA_LOG.objects.get_or_create(
        CI_NID=detalle.CI_NID, EP_NID=detalle.EP_NID, PL_NID=detalle.CI_NID.PL_NID,
        OPL_CPASO=paso[1], OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        defaults={
            'US_NID': usuario, 'OPL_CPERFIL_RESPONSABLE': paso[2],
            'OPL_COBSERVACION': observacion,
        },
    )
    etapa = ETAPA.objects.get(EP_NID_id=1, ET_CCODIGO=f'TB_{paso[0]}')
    ahora = timezone.now()
    ETAPA_LOG.objects.update_or_create(
        CI_NID=detalle.CI_NID, SC_NID=detalle.CI_NID.SC_NID, ET_NID=etapa,
        defaults={
            'EP_NID': detalle.EP_NID, 'US_INICIO_ID': usuario, 'US_FIN_ID': usuario,
            'EL_FFECHAINICIO': ahora, 'EL_FFECHAFIN': ahora,
            'EL_CACCION': TIPO_PROCESO, 'EL_COBSERVACION': observacion,
        },
    )


def _comentario_paso(detalle, codigo_paso):
    return TRASLADO_BODEGA_COMENTARIO.objects.filter(
        TBD_NID=detalle,
        CI_NID=detalle.CI_NID,
        TBC_CPASO=codigo_paso,
    ).select_related('US_NID').first()


def _guia_carga_activa(detalle):
    """Acepta metadata nueva y guías históricas del mismo flujo de traslado."""
    return CITACION_DOCUMENTO.objects.filter(
        CI_NID=detalle.CI_NID,
        EP_NID=detalle.EP_NID,
        CD_CTIPO=CITACION_DOCUMENTO.TIPO_TRASLADO_GUIA,
        CD_BACTIVO=True,
    ).filter(
        Q(CD_CETAPA=PASO_CARGA) | Q(CD_CETAPA=''),
    ).exists()


def _cerrar(detalle, usuario):
    ahora = timezone.now()
    exigir_citacion_camiones_validos(detalle.CI_NID, bloquear=True)
    detalle.TBD_CESTADO = TRASLADO_BODEGA_DETALLE.ESTADO_COMPLETADO
    detalle.save(update_fields=['TBD_CESTADO'])
    citacion = detalle.CI_NID
    citacion.CI_CESTADO = 'TERMINADO'
    citacion.CI_FFECHATERMINO = ahora
    citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
    CAMION_PATIO.objects.filter(
        CI_NID=citacion, CPA_CESTADO__in=CAMION_PATIO.ESTADOS_ACTIVOS,
    ).update(CPA_CESTADO=CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
    SYSLOGGER.objects.create(
        US_NID=usuario, EP_NID=detalle.EP_NID, LOG_FFECHAREGISTRO=ahora,
        LOG_CMODULO='TRASLADO_BODEGAS', LOG_COPERACION='CIERRA_TRASLADO',
        LOG_CDESCRIPCION=f'Traslado #{citacion.id} completado; patente liberada.',
        LOG_CADD1=str(citacion.id), LOG_CADD2=detalle.TBD_CPATENTE,
    )


@require_http_methods(['GET', 'POST'])
def registro(request):
    if not usuario_puede_ver(request.user) or str(request.GET.get('_empresa_id') or request.POST.get('_empresa_id') or 1) != '1':
        raise PermissionDenied
    error = ''
    if request.method == 'POST':
        try:
            detalle, _ = crear_planificacion(request.user, request.POST)
            return redirect(f'{reverse("traslado_bodegas_registro")}?_empresa_id=1&creada={detalle.CI_NID_id}')
        except (ValueError, Http404) as exc:
            error = str(exc)
    detalles = TRASLADO_BODEGA_DETALLE.objects.select_related(
        'CI_NID', 'CI_NID__PL_NID', 'TBU_ORIGEN_NID', 'TBU_DESTINO_NID', 'IT_NID',
    ).filter(
        EP_NID_id=1,
        CI_NID__CI_BHABILITADO=True,
        CI_NID__CI_BARCHIVADO=False,
        CI_NID__PL_NID__PL_BARCHIVADO=False,
    ).order_by('-CI_NID_id')
    return render(request, 'home/TRASLADO_BODEGAS/registro.html', {
        'detalles': detalles, 'error': error,
        'puede_planificar': usuario_puede_planificar(request.user),
        'conductores': CONDUCTOR.objects.filter(EP_NID_id=1, CON_BHABILITADO=True).order_by('CON_CNOMBRE'),
        'tarifas': TARIFA_GLOBAL.objects.select_related('SN_NID', 'RUT_NID').filter(EP_NID_id=1, TAR_BHABILITADO=True).order_by('TAR_CNOMBRETARIFA'),
        'insumos_recepcion_terramar': queryset_insumos_recepcion_terramar(EMPRESA_TERRAMAR),
        'idempotencia': uuid.uuid4(),
    }, status=400 if error else 200)


@require_POST
def confirmar_llegada(request, pk):
    detalle = get_object_or_404(TRASLADO_BODEGA_DETALLE.objects.select_related(
        'CI_NID', 'CI_NID__PL_NID', 'CON_NID', 'SN_TRANSPORTISTA_NID',
        'TBU_ORIGEN_NID', 'TBU_DESTINO_NID',
    ), CI_NID_id=pk, EP_NID_id=1)
    actual = paso_actual(detalle)
    if not actual or actual[0] != PASO_LLEGADA or not usuario_puede_paso(request.user, detalle, actual):
        raise PermissionDenied
    with transaction.atomic():
        conflicto = CAMION_PATIO.objects.select_for_update().filter(
            EP_NID_id=1, CPA_CPATENTE=detalle.TBD_CPATENTE,
            CPA_CESTADO__in=CAMION_PATIO.ESTADOS_ACTIVOS,
        ).exclude(CI_NID=detalle.CI_NID).exists()
        if conflicto:
            messages.error(request, 'La patente ya está ocupada por otro proceso activo.')
            return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')
        try:
            modalidad = exigir_modalidad_transporte(
                modalidad='TERRAMAR',
                transportista_declarado=detalle.TBD_CTRANSPORTISTA,
                empresa_id=EMPRESA_TERRAMAR,
                citacion=detalle.CI_NID,
                validar_coherencia=True,
            ).modalidad
        except ModalidadTransporteInvalida as exc:
            messages.error(request, str(exc))
            return redirect(
                reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1'
            )
        camion, _ = CAMION_PATIO.objects.get_or_create(
            CI_NID=detalle.CI_NID,
            defaults={
                'EP_NID': detalle.EP_NID, 'CON_NID': detalle.CON_NID,
                'transporte_a_cargo': modalidad,
                'CPA_CPATENTE': detalle.TBD_CPATENTE,
                'CPA_CNOMBRE_CONDUCTOR': detalle.TBD_CCONDUCTOR,
                'CPA_CRUT_CONDUCTOR': detalle.CON_NID.CON_CRUT,
                'CPA_CTELEFONO_CONDUCTOR': detalle.TBD_CCELULAR,
                'CPA_CTRANSPORTISTA_DECLARADO': detalle.TBD_CTRANSPORTISTA,
                'CPA_CPRODUCTO_DECLARADO': detalle.TBD_CINSUMO,
                'CPA_CTIPO_RECEPCION': TIPO_PROCESO,
                'CPA_CTIPO_DOCUMENTO': CAMION_PATIO.TIPO_DOCUMENTO_GUIA_DESPACHO,
                'CPA_CLOTE_CONTENEDOR': detalle.TBD_CCONTENEDOR,
                'CPA_COBSERVACION': detalle.TBD_COBSERVACION,
                'CPA_CESTADO': CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
                'US_GUARDIA_ID': request.user, 'US_ASOCIA_ID': request.user,
                'CPA_FFECHAASOCIACION': timezone.now(),
            },
        )
        exigir_camion_patio_valido(
            camion, citacion=detalle.CI_NID, validar_coherencia=True,
        )
        CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.get_or_create(
            CPA_NID=camion,
            defaults={
                'CI_NID': detalle.CI_NID, 'PL_NID': detalle.CI_NID.PL_NID,
                'EP_NID': detalle.EP_NID, 'CPTR_CPATENTE_CONSULTADA': detalle.TBD_CPATENTE,
                'CPTR_CRESULTADO_BUSQUEDA': TIPO_PROCESO,
                'CPTR_BCARGADO_DESDE_PLANIFICACION': True,
                'CPTR_CPATENTE_PLANIFICADA': detalle.TBD_CPATENTE,
                'CPTR_CPATENTE_LLEGADA': detalle.TBD_CPATENTE,
                'US_NID': request.user, 'CPTR_FFECHACONSULTA': timezone.now(),
            },
        )
        detalle.TBD_CESTADO = TRASLADO_BODEGA_DETALLE.ESTADO_ACTIVO
        detalle.save(update_fields=['TBD_CESTADO'])
        detalle.CI_NID.CI_CESTADO = 'EN PROCESO'
        detalle.CI_NID.CI_FFECHAINICIO = timezone.now()
        detalle.CI_NID.save(update_fields=['CI_CESTADO', 'CI_FFECHAINICIO'])
        SYSLOGGER.objects.get_or_create(
            EP_NID=detalle.EP_NID, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(detalle.CI_NID_id),
            defaults={
                'US_NID': request.user, 'LOG_FFECHAREGISTRO': timezone.now(),
                'LOG_CMODULO': 'TRASLADO_BODEGAS',
                'LOG_CDESCRIPCION': 'Guardia registra llegada del traslado a Patio de Camiones.',
                'LOG_CADD2': detalle.TBD_CPATENTE,
            },
        )
        _completar_log(detalle, request.user, actual, request.POST.get('observacion', ''))
        _resolver_notificacion(detalle, actual)
        siguiente = paso_actual(detalle)
        if siguiente:
            _notificar(detalle, request.user, siguiente)
    return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')


def operacion(request, pk):
    if not usuario_puede_ver(request.user):
        raise PermissionDenied
    detalle = get_object_or_404(TRASLADO_BODEGA_DETALLE.objects.select_related(
        'CI_NID', 'CI_NID__PL_NID', 'CON_NID', 'SN_TRANSPORTISTA_NID', 'TAR_NID',
        'TBU_ORIGEN_NID', 'TBU_DESTINO_NID', 'IT_NID',
    ), CI_NID_id=pk, EP_NID_id=1)
    actual = paso_actual(detalle)
    documentos = CITACION_DOCUMENTO.objects.filter(
        CI_NID=detalle.CI_NID, CD_CTIPO__in=TIPOS_DOCUMENTO.values(), CD_BACTIVO=True,
    ).order_by('CD_FFECHASUBIDA')
    comentario = (
        _comentario_paso(detalle, actual[0])
        if actual and actual[0] in {PASO_CARGA, PASO_DESCARGA}
        else None
    )
    return render(request, 'home/TRASLADO_BODEGAS/operacion.html', {
        'detalle': detalle, 'pasos': pasos(detalle), 'paso_actual': actual,
        'puede_operar': usuario_puede_paso(request.user, detalle, actual),
        'documentos': documentos, 'tipos_documento': TIPOS_DOCUMENTO,
        'comentario_paso': comentario,
        'tiene_guia_carga': _guia_carga_activa(detalle),
        'camion': CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).order_by('-id').first(),
    })


@require_POST
def guardar_comentario(request, pk):
    with transaction.atomic():
        detalle = get_object_or_404(
            TRASLADO_BODEGA_DETALLE.objects.select_for_update().select_related(
                'CI_NID', 'CI_NID__PL_NID',
            ),
            CI_NID_id=pk,
            EP_NID_id=EMPRESA_TERRAMAR,
        )
        actual = paso_actual(detalle)
        if (
            not actual
            or actual[0] not in {PASO_CARGA, PASO_DESCARGA}
            or not usuario_puede_paso(request.user, detalle, actual)
        ):
            raise PermissionDenied
        comentario, _ = TRASLADO_BODEGA_COMENTARIO.objects.update_or_create(
            TBD_NID=detalle,
            TBC_CPASO=actual[0],
            defaults={
                'EP_NID': detalle.EP_NID,
                'CI_NID': detalle.CI_NID,
                'TBC_COBSERVACION': str(request.POST.get('observacion') or '').strip(),
                'US_NID': request.user,
            },
        )
        SYSLOGGER.objects.create(
            US_NID=request.user,
            EP_NID=detalle.EP_NID,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TRASLADO_BODEGAS',
            LOG_COPERACION='GUARDA_COMENTARIO_TB',
            LOG_CDESCRIPCION=(
                f'Comentario guardado en {actual[1]} sin completar la etapa. '
                f'Comentario #{comentario.id}.'
            ),
            LOG_CADD1=str(detalle.CI_NID_id),
            LOG_CADD2=actual[0],
        )
    messages.success(request, 'Comentario guardado. La etapa continúa pendiente.')
    return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')


@require_POST
def completar_paso(request, pk):
    with transaction.atomic():
        detalle = get_object_or_404(TRASLADO_BODEGA_DETALLE.objects.select_for_update().select_related(
            'CI_NID', 'CI_NID__PL_NID',
        ), CI_NID_id=pk, EP_NID_id=1)
        actual = paso_actual(detalle)
        if not actual or actual[0] == PASO_LLEGADA or not usuario_puede_paso(request.user, detalle, actual):
            raise PermissionDenied
        if actual[0] == PASO_CARGA and not _guia_carga_activa(detalle):
            messages.error(request, MENSAJE_GUIA_CARGA_REQUERIDA)
            return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')
        comentario = (
            _comentario_paso(detalle, actual[0])
            if actual[0] in {PASO_CARGA, PASO_DESCARGA}
            else None
        )
        observacion = (
            comentario.TBC_COBSERVACION
            if comentario is not None
            else request.POST.get('observacion', '').strip()
        )
        _completar_log(detalle, request.user, actual, observacion)
        _resolver_notificacion(detalle, actual)
        if actual[0] in {PASO_CARGA, PASO_DESCARGA}:
            documentos_ids = list(CITACION_DOCUMENTO.objects.filter(
                CI_NID=detalle.CI_NID,
                CD_CTIPO__in=TIPOS_DOCUMENTO.values(),
                CD_BACTIVO=True,
            ).values_list('id', flat=True))
            SYSLOGGER.objects.create(
                US_NID=request.user,
                EP_NID=detalle.EP_NID,
                LOG_FFECHAREGISTRO=timezone.now(),
                LOG_CMODULO='TRASLADO_BODEGAS',
                LOG_COPERACION='FINALIZA_REVISION_TB',
                LOG_CDESCRIPCION=(
                    f'{actual[1]} finalizada explícitamente. '
                    f'Documentos activos: {documentos_ids or "ninguno"}.'
                )[:1024],
                LOG_CADD1=str(detalle.CI_NID_id),
                LOG_CADD2=actual[0],
            )
        if actual[0] == PASO_CIERRE:
            _cerrar(detalle, request.user)
        else:
            siguiente = paso_actual(detalle)
            if siguiente:
                _notificar(detalle, request.user, siguiente)
    return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')


@require_POST
def subir_documento(request, pk):
    detalle = get_object_or_404(TRASLADO_BODEGA_DETALLE.objects.select_related(
        'CI_NID', 'TBU_ORIGEN_NID', 'TBU_DESTINO_NID',
    ), CI_NID_id=pk, EP_NID_id=1)
    actual = paso_actual(detalle)
    if not actual or actual[0] not in {PASO_CARGA, PASO_DESCARGA} or not usuario_puede_paso(request.user, detalle, actual):
        raise PermissionDenied
    archivo = request.FILES.get('archivo')
    tipo = TIPOS_DOCUMENTO.get(str(request.POST.get('tipo') or '').upper())
    if not archivo or not tipo:
        raise ValueError('Debe seleccionar un archivo y un tipo de documento.')
    nombre = get_valid_filename(os.path.basename(archivo.name or 'documento'))
    carpeta = os.path.join(settings.MEDIA_ROOT, 'documentos_citaciones', f'CITACION_{pk}', 'traslado')
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, f'{uuid.uuid4()}_{nombre}')
    with open(ruta, 'wb+') as destino:
        for chunk in archivo.chunks():
            destino.write(chunk)
    CITACION_DOCUMENTO.objects.create(
        CI_NID=detalle.CI_NID, EP_NID=detalle.EP_NID, CD_CTIPO=tipo,
        CD_CORIGEN=ORIGEN_DOCUMENTO_OPERACION, CD_CETAPA=actual[0],
        CD_CRUTA_ARCHIVO=ruta, CD_CNOMBRE_ARCHIVO=nombre, US_SUBE_NID=request.user,
    )
    SYSLOGGER.objects.create(
        US_NID=request.user, EP_NID=detalle.EP_NID,
        LOG_FFECHAREGISTRO=timezone.now(), LOG_CMODULO='TRASLADO_BODEGAS',
        LOG_COPERACION='ADJUNTA_DOCUMENTO_TB',
        LOG_CDESCRIPCION=f'Documento {nombre} adjuntado en {actual[1]} sin completar la etapa.',
        LOG_CADD1=str(detalle.CI_NID_id), LOG_CADD2=actual[0],
    )
    messages.success(request, 'Documento adjuntado. La etapa continúa pendiente.')
    return redirect(reverse('traslado_bodegas_operacion', args=[pk]) + '?_empresa_id=1')


def descargar_documento(request, documento_id):
    if not usuario_puede_ver(request.user):
        raise PermissionDenied
    documento = get_object_or_404(
        CITACION_DOCUMENTO, pk=documento_id, EP_NID_id=1,
        CI_NID__detalle_traslado_bodega__isnull=False,
        CD_CTIPO__in=TIPOS_DOCUMENTO.values(), CD_BACTIVO=True,
    )
    ruta = os.path.realpath(documento.CD_CRUTA_ARCHIVO)
    raiz = os.path.realpath(settings.MEDIA_ROOT)
    if os.path.commonpath([ruta, raiz]) != raiz or not os.path.isfile(ruta):
        raise Http404
    return FileResponse(open(ruta, 'rb'), as_attachment=False, filename=documento.CD_CNOMBRE_ARCHIVO)

