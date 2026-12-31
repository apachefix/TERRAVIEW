import json
import logging
import re
import unicodedata
from datetime import date, datetime
from functools import partial

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.home.sap_recepcion import get_goods_receipt_draft_guide_status
from apps.home.models import (
    CAMPO,
    CITACION,
    CITACION_DETALLE_OPERACIONAL,
    CITACION_ITEM,
    DATO_OPERACION,
    EVENTO_INTEGRACION_CALIDAD,
    OPERACION_PLANTA_LOG,
    RESULTADO_CALIDAD_HISTORIAL,
    RESULTADO_CALIDAD_OPERACION,
)
from . import salida_rechazo_sbh as rechazo_sbh

logger = logging.getLogger(__name__)

SECUENCIA_NEW_JERSEY_P2 = 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA'


def es_new_jersey_p2_calidad(citacion):
    return bool(
        citacion.EP_NID_id == 2
        and citacion.CI_CTIPO == 'RECEPCION'
        and citacion.SC_NID
        and citacion.SC_NID.SE_CCODIGO == SECUENCIA_NEW_JERSEY_P2
    )


PASO_ANALISIS_CALIDAD = 'Analisis y calidad'
PASO_RESULTADO_CALIDAD = 'Resultado Calidad'
CAMPO_RESULTADO_CALIDAD = 'OP_RESULTADO_CALIDAD'
PERFIL_CALIDAD = 'CALIDAD'
MENSAJE_RECHAZO_PENDIENTE_REVISION = (
    'Resultado rechazado por analisis automatico. '
    'Pendiente de revision manual de Calidad.'
)
MENSAJE_SALIDA_RECHAZO = 'Camión autorizado para salir de planta por rechazo de calidad'

TRANSICIONES_PERMITIDAS = {
    RESULTADO_CALIDAD_OPERACION.Estado.PENDIENTE: {
        RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
        RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO,
        RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION,
        RESULTADO_CALIDAD_OPERACION.Estado.APRUEBA_CLIENTE,
    },
    RESULTADO_CALIDAD_OPERACION.Estado.APRUEBA_CLIENTE: {
        RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
        RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO,
    },
    RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION: {
        RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
        RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO,
    },
}


class ProcesoCalidadNoEncontrado(ValueError):
    pass


class ProcesoCalidadAmbiguo(ValueError):
    pass


class ProcesoCalidadNoPreparado(ValueError):
    pass


class CorrelacionCalidadInvalida(ValueError):
    def __init__(self, codigo, mensaje):
        self.codigo = codigo
        super().__init__(mensaje)


SUFIJOS_SOCIEDAD = {'SPA', 'SA', 'LTDA', 'LIMITADA'}


def normalizar_correlacion(valor):
    texto = unicodedata.normalize('NFKD', str(valor or '').strip())
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    return ' '.join(texto.upper().split())


def normalizar_proveedor_correlacion(valor):
    tokens = re.sub(r'[^A-Z0-9]+', ' ', normalizar_correlacion(valor)).split()
    while tokens and tokens[-1] in SUFIJOS_SOCIEDAD:
        tokens.pop()
    return ' '.join(tokens)


def normalizar_fecha_correlacion(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor or '').strip()[:10])
    except ValueError:
        return None


def contexto_correlacion_citacion(citacion):
    detalle = CITACION_DETALLE_OPERACIONAL.objects.filter(CI_NID=citacion).first()
    citacion_item = (
        CITACION_ITEM.objects.select_related('IT_NID')
        .filter(CI_NID=citacion)
        .order_by('id')
        .first()
    )
    item = citacion_item.IT_NID if citacion_item else None
    proveedor_dato = (
        DATO_OPERACION.objects.filter(
            CI_NID=citacion,
            CAMP_NID__CA_CCODIGO='PLAN_PROVEEDOR_SAP',
        )
        .order_by('-id')
        .values_list('DO_CVALOR', flat=True)
        .first()
    )
    return {
        'citacion_id': citacion.id,
        'empresa_id': citacion.EP_NID_id,
        'numero_guia': str(citacion.CI_CNUMERODOCUMENTO or '').strip(),
        'fecha_referencia': normalizar_fecha_correlacion(citacion.CI_FFECHACITACION),
        'item_code': str(
            (detalle.CDO_CCODIGO_SAP if detalle else '')
            or (item.IT_CCODIGO if item else '')
            or ''
        ).strip(),
        'producto': str(
            (detalle.CDO_CINSUMO if detalle else '')
            or (item.IT_CNOMBRE if item else '')
            or ''
        ).strip(),
        'proveedor': str(
            (detalle.CDO_CPRODUCTOR if detalle else '')
            or proveedor_dato
            or ''
        ).strip(),
    }


def _errores_correlacion(contexto, datos):
    comparaciones = (
        ('EMPRESA_NO_COINCIDE', int(contexto['empresa_id']) == int(datos['empresa_id']), 'La citacion no pertenece a la empresa informada.'),
        ('GUIA_NO_COINCIDE', normalizar_correlacion(contexto['numero_guia']) == normalizar_correlacion(datos['numero_guia']), 'La guia no corresponde a la citacion informada.'),
    )
    return [(codigo, mensaje) for codigo, coincide, mensaje in comparaciones if not coincide]


def _advertencias_correlacion(contexto, datos):
    return {
        'fecha': contexto['fecha_referencia'] == datos['fecha_referencia'],
        'producto': normalizar_correlacion(contexto['producto']) == normalizar_correlacion(datos['producto']),
        'proveedor': normalizar_proveedor_correlacion(contexto['proveedor']) == normalizar_proveedor_correlacion(datos['proveedor']),
    }


def buscar_resultado_calidad_correlacionado(datos):
    from apps.home.services.sap_manual import CODIGOS_MANUALES, es_manual
    citacion_id = datos.get('citacion_id')
    resultado = None
    if citacion_id:
        citacion = CITACION.objects.filter(pk=citacion_id, CI_BHABILITADO=True).first()
        if citacion is None:
            raise CorrelacionCalidadInvalida(
                'CITACION_NO_ENCONTRADA', 'La citacion informada no existe o no esta habilitada.'
            )
        if es_manual(citacion):
            raise CorrelacionCalidadInvalida('CALIDAD_MANUAL_REQUERIDA', 'La citacion usa SAP manual.')
        contexto = contexto_correlacion_citacion(citacion)
        errores = _errores_correlacion(contexto, datos)
        if errores:
            raise CorrelacionCalidadInvalida(*errores[0])
    else:
        citaciones = list(CITACION.objects.filter(
            EP_NID_id=datos['empresa_id'],
            CI_CNUMERODOCUMENTO__iexact=datos['numero_guia'],
            CI_BHABILITADO=True,
        ).exclude(SC_NID__SE_CCODIGO__in=CODIGOS_MANUALES))
        if not citaciones:
            raise ProcesoCalidadNoEncontrado(
                'No existe una citacion para la empresa y guia informadas.'
            )
        procesos = list(
            RESULTADO_CALIDAD_OPERACION.objects.select_related('CI_NID')
            .filter(
                CI_NID__in=citaciones,
                EP_NID_id=datos['empresa_id'],
            )
            .order_by('id')
        )
        if len(procesos) > 1:
            raise CorrelacionCalidadInvalida(
                'COINCIDENCIA_AMBIGUA',
                'Existe mas de un proceso de Calidad preparado para la guia informada.',
            )
        if not procesos:
            raise ProcesoCalidadNoPreparado(
                'La guia existe, pero no tiene un proceso de Calidad preparado.'
            )
        resultado = procesos[0]
        citacion = resultado.CI_NID
        contexto = contexto_correlacion_citacion(citacion)

    if resultado is None:
        resultado = (
            RESULTADO_CALIDAD_OPERACION.objects.select_related('CI_NID')
            .filter(CI_NID=citacion, EP_NID_id=datos['empresa_id'])
            .first()
        )
    if resultado is None:
        raise ProcesoCalidadNoPreparado(
            'La citacion coincide, pero el proceso ANALISIS_Y_CALIDAD aun no esta preparado.'
        )
    advertencias = _advertencias_correlacion(contexto, datos)
    if not all(advertencias.values()):
        logger.warning(
            '[CORRELACION_CALIDAD_WARNING] guia=%s citacion_id=%s '
            'fecha_match=%s producto_match=%s proveedor_match=%s',
            datos['numero_guia'],
            citacion.id,
            'si' if advertencias['fecha'] else 'no',
            'si' if advertencias['producto'] else 'no',
            'si' if advertencias['proveedor'] else 'no',
        )
    contexto['coincidencias_informativas'] = advertencias
    return resultado, contexto


def normalizar_numero_guia(numero_guia):
    return str(numero_guia or '').strip()


def buscar_resultado_calidad_por_guia(empresa_id, numero_guia):
    guia = normalizar_numero_guia(numero_guia)
    if not guia:
        raise ProcesoCalidadNoEncontrado('Numero de guia vacio.')
    coincidencias = list(
        RESULTADO_CALIDAD_OPERACION.objects.select_related(
            'EP_NID', 'CI_NID', 'CI_NID__SC_NID', 'CI_NID__PL_NID',
            'PL_NID', 'ET_NID', 'CA_NID', 'US_NID',
        ).filter(
            EP_NID_id=empresa_id,
            CI_NID__CI_BHABILITADO=True,
        ).filter(
            Q(RCO_CNUMERO_GUIA__iexact=guia)
            | Q(
                CI_NID__EP_NID_id=2,
                CI_NID__CI_CTIPO='RECEPCION',
                CI_NID__SC_NID__SE_CCODIGO=SECUENCIA_NEW_JERSEY_P2,
                CI_NID__CI_CNUMERODOCUMENTO__iexact=guia,
            ) & (Q(RCO_CNUMERO_GUIA='') | Q(RCO_CNUMERO_GUIA__isnull=True))
        ).order_by('-RCO_FINICIO', '-id')
    )
    if not coincidencias:
        citaciones = list(
            CITACION.objects.filter(
                EP_NID_id=empresa_id,
                CI_CNUMERODOCUMENTO__iexact=guia,
                CI_BHABILITADO=True,
            ).values_list('id', flat=True)[:2]
        )
        if len(citaciones) > 1:
            raise ProcesoCalidadAmbiguo(
                'Existe mas de una citacion para la empresa y guia informadas.'
            )
        if citaciones:
            raise ProcesoCalidadNoPreparado(
                'La guia existe, pero el proceso ANALISIS_Y_CALIDAD aun no esta preparado.'
            )
        raise ProcesoCalidadNoEncontrado(
            'No existe un proceso de Calidad asociado a la empresa y guia informadas.'
        )
    if len(coincidencias) > 1:
        # P1 y P2 comparten guia. Un P1 ya resuelto no debe impedir
        # entregar al Bot el unico proceso P2 que sigue esperando resultado.
        pendientes_p2 = [
            registro for registro in coincidencias
            if es_new_jersey_p2_calidad(registro.CI_NID)
            and registro.RCO_CESTADO == RESULTADO_CALIDAD_OPERACION.Estado.PENDIENTE
        ]
        cerrados = {
            RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
            RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO,
        }
        if len(pendientes_p2) == 1 and all(
            registro == pendientes_p2[0] or registro.RCO_CESTADO in cerrados
            for registro in coincidencias
        ):
            resultado = pendientes_p2[0]
        else:
            raise ProcesoCalidadAmbiguo(
                'Existe mas de un proceso de Calidad para la empresa y guia informadas.'
            )
    else:
        resultado = coincidencias[0]
    if resultado.CI_NID.EP_NID_id != int(empresa_id):
        raise ProcesoCalidadNoEncontrado(
            'El proceso de Calidad no pertenece a la empresa informada.'
        )
    return resultado


def _numero_guia(citacion):
    return str(citacion.CI_CNUMERODOCUMENTO or '').strip()


def es_recepcion_bodega_externa_calidad(citacion):
    tipo = str(
        citacion.CI_CTIPO
        or (citacion.PL_NID.PL_CTIPOCUPO if citacion.PL_NID else '')
        or ''
    ).strip().upper()
    codigo = str(citacion.SC_NID.SE_CCODIGO if citacion.SC_NID else '').strip().upper()
    return tipo == 'RECEPCION' and codigo == 'RECEPCION_BODEGA_EXTERNA'


def _usuario_responsable(citacion, usuario):
    if usuario is not None and getattr(usuario, 'pk', None):
        return usuario
    if citacion.US_NID_id:
        return citacion.US_NID
    if citacion.PL_NID and citacion.PL_NID.US_NID_id:
        return citacion.PL_NID.US_NID
    raise ValueError('Se requiere un usuario responsable para registrar calidad.')


def es_flujo_recepcion_estanque_sbh_calidad(citacion):
    from apps.home.transferencia_sbh import es_nuevo
    if es_nuevo(citacion):
        return True
    tipo = str(
        citacion.CI_CTIPO
        or (citacion.PL_NID.PL_CTIPOCUPO if citacion.PL_NID else '')
        or ''
    ).strip().upper()
    secuencia = str(
        citacion.SC_NID.SE_CCODIGO if citacion.SC_NID else ''
    ).strip().upper()
    return bool(
        citacion.EP_NID_id == 2
        and tipo == 'RECEPCION'
        and secuencia == 'RECEPCION_ESTANQUE_SBH'
    )


def requiere_calidad_manual(citacion):
    """Usa la configuracion operacional vigente; Resultado Calidad no es otra decision."""
    if es_new_jersey_p2_calidad(citacion):
        return True
    from apps.home.views import (
        PASO_ANALISIS_CALIDAD,
        es_recepcion_bodega_externa_operacion,
        obtener_pasos_operacion_citacion,
    )
    if es_recepcion_bodega_externa_operacion(citacion):
        return True  # Panel de Calidad paralelo a Toma de muestra.
    _, pasos = obtener_pasos_operacion_citacion(citacion)
    return any(nombre == PASO_ANALISIS_CALIDAD for nombre, _ in pasos)


def es_rechazo_bot_revisable(citacion, evento_integracion):
    # Solo un evento externo persistido habilita el estado intermedio.
    if not (es_flujo_recepcion_estanque_sbh_calidad(citacion) or es_new_jersey_p2_calidad(citacion)):
        return False
    if not evento_integracion or not getattr(evento_integracion, 'pk', None):
        return False
    return bool(
        evento_integracion.EP_NID_id == citacion.EP_NID_id
        and evento_integracion.CI_NID_id == citacion.pk
        and evento_integracion.RCO_NID_id
        and evento_integracion.RCO_NID.CI_NID_id == citacion.pk
        and evento_integracion.EIC_CESTADO_SOLICITADO
        == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO
        and evento_integracion.EIC_CORIGEN
        == RESULTADO_CALIDAD_OPERACION.Origen.EXCEL_CALIDAD
        and not evento_integracion.EIC_BDUPLICADO
    )


def _crear_borrador_sap_recepcion_interno_post_commit(citacion, usuario):
    # Import diferido para reutilizar el orquestador actual sin crear un ciclo
    # de imports entre views.py y el servicio canónico de Calidad.
    from apps.home.views import crear_borrador_sap_recepcion_interno
    return crear_borrador_sap_recepcion_interno(citacion, usuario)


def crear_borrador_sap_recepcion_por_calidad_aprobada(citacion_id, usuario_id, *, manual_resultado=False):
    """Revalida y serializa el envío SAP después del commit de Calidad."""
    from apps.home.services.saldo_peso_guia import SaldoGuiaError
    from apps.home.services.sbh_transporte import LongitudTransporteError, VerificacionTransporteError
    try:
        from apps.home.services import ingreso_sap_sbh
        citacion = CITACION.objects.select_related('SC_NID', 'PL_NID').get(pk=citacion_id)
        if manual_resultado:
            usuario = get_user_model().objects.get(pk=usuario_id)
            return ingreso_sap_sbh.generar_borrador_en_resultado(citacion, usuario)
        if ingreso_sap_sbh.calidad_opcional(citacion):
            return {'success': True, 'skipped': True, 'reason': 'borrador_manual'}
        if ingreso_sap_sbh.requiere_calidad_planta(citacion):
            usuario = get_user_model().objects.filter(pk=usuario_id).first() or _usuario_responsable(citacion, None)
            return ingreso_sap_sbh.generar_borrador_por_calidad(citacion, usuario)
        with transaction.atomic():
            citacion = CITACION.objects.select_for_update().get(pk=citacion_id)
            if not es_flujo_recepcion_estanque_sbh_calidad(citacion):
                return {'success': True, 'skipped': True, 'reason': 'flujo_no_aplicable'}

            resultado_calidad = RESULTADO_CALIDAD_OPERACION.objects.select_for_update().filter(
                CI_NID=citacion,
            ).first()
            if (
                not resultado_calidad
                or resultado_calidad.RCO_CESTADO != RESULTADO_CALIDAD_OPERACION.Estado.APROBADO
            ):
                return {'success': True, 'skipped': True, 'reason': 'calidad_no_aprobada'}

            estado_draft = get_goods_receipt_draft_guide_status(citacion)
            if estado_draft.get('sent') and estado_draft.get('docentry'):
                return {
                    'success': True,
                    'reused': True,
                    'status': estado_draft,
                }

            usuario = get_user_model().objects.filter(pk=usuario_id).first()
            usuario = usuario or _usuario_responsable(citacion, None)
            return _crear_borrador_sap_recepcion_interno_post_commit(citacion, usuario)
    except CITACION.DoesNotExist:
        logger.warning(
            'No se creó borrador SAP post-calidad: citación %s inexistente.',
            citacion_id,
        )
        return {'success': False, 'message': 'Citación no encontrada.'}
    except (LongitudTransporteError, VerificacionTransporteError) as exc:
        return {'success': False, 'message': str(exc), 'status': get_goods_receipt_draft_guide_status(citacion)}
    except SaldoGuiaError as exc:
        return {'success': False, 'message': str(exc), 'saldo_peso_guia_sap': exc.datos}
    except ValueError as exc:
        # Los controles de borrador de Estanque SBH guardan la causa en el intento.
        if manual_resultado or ingreso_sap_sbh.requiere_calidad_planta(citacion):
            return {'success': False, 'message': str(exc), 'status': get_goods_receipt_draft_guide_status(citacion)}
        logger.exception('Error de validación al crear borrador SAP post-calidad para citación %s.', citacion_id)
        return {'success': False, 'message': 'No fue posible crear el borrador SAP post-calidad.'}
    except Exception:
        # Calidad ya fue confirmada; un error externo nunca debe revertirla.
        logger.exception(
            'Error al crear borrador SAP post-calidad para citación %s.',
            citacion_id,
        )
        return {'success': False, 'message': 'No fue posible crear el borrador SAP post-calidad.'}


def _agendar_borrador_sap_recepcion_aprobada(citacion, usuario):
    from apps.home import transferencia_sbh as tsbh, sap_transferencia_sbh as sap_tsbh
    if tsbh.es_nuevo(citacion):
        # V2 confirma la solicitud antes de aprobar; nunca enviar por on_commit.
        return False
    if es_new_jersey_p2_calidad(citacion):
        return
    if not es_flujo_recepcion_estanque_sbh_calidad(citacion):
        return False
    from apps.home.services.sbh_ruta_calidad import calidad_opcional
    if calidad_opcional(citacion):
        return False
    transaction.on_commit(partial(
        crear_borrador_sap_recepcion_por_calidad_aprobada,
        citacion.pk,
        usuario.pk,
    ))
    return True


def _responsable_texto(usuario, responsable_sistema):
    if responsable_sistema:
        return str(responsable_sistema).strip()[:128]
    if usuario:
        return usuario.get_full_name().strip() or usuario.username
    return ''


def _detalle_evento(registro, estado_anterior, estado_nuevo, origen, observacion, usuario, responsable_sistema):
    return {
        'proceso_id': registro.PL_NID_id,
        'empresa_id': registro.EP_NID_id,
        'citacion_id': registro.CI_NID_id,
        'guia': registro.RCO_CNUMERO_GUIA or '',
        'estado_anterior': estado_anterior or '',
        'estado_nuevo': estado_nuevo,
        'origen': origen,
        'resultado': estado_nuevo,
        'observacion': observacion or '',
        'responsable': _responsable_texto(usuario, responsable_sistema),
    }


def _crear_log(registro, usuario, codigo, detalle, estado=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO):
    log, _ = OPERACION_PLANTA_LOG.objects.get_or_create(
        CI_NID=registro.CI_NID,
        OPL_CPASO=codigo,
        defaults={
            'US_NID': usuario,
            'EP_NID': registro.EP_NID,
            'PL_NID': registro.PL_NID,
            'OPL_CPERFIL_RESPONSABLE': PERFIL_CALIDAD,
            'OPL_CESTADO': estado,
            'OPL_COBSERVACION': json.dumps(detalle, ensure_ascii=False),
        },
    )
    return log


def _crear_historial(registro, evento, estado_anterior, estado_nuevo, origen, observacion, usuario, responsable_sistema, fecha):
    return RESULTADO_CALIDAD_HISTORIAL.objects.create(
        RCO_NID=registro,
        EP_NID=registro.EP_NID,
        CI_NID=registro.CI_NID,
        RCH_CEVENTO=evento,
        RCH_CESTADO_ANTERIOR=estado_anterior or '',
        RCH_CESTADO_NUEVO=estado_nuevo,
        RCH_CORIGEN=origen,
        RCH_CRESULTADO=estado_nuevo,
        RCH_COBSERVACION=observacion or '',
        US_NID=usuario,
        RCH_CRESPONSABLE_SISTEMA=responsable_sistema or '',
        RCH_FFECHAREGISTRO=fecha,
    )


def _sincronizar_metadata_legacy(registro, usuario, fecha):
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID=registro.EP_NID,
        CA_CCODIGO=CAMPO_RESULTADO_CALIDAD,
        defaults={
            'US_NID': usuario,
            'CA_CTIPO': 'TEXTO',
            'CA_CETIQUETA': 'Resultado analisis y calidad',
            'CA_CPLACEMARK': 'Metadata operacional de calidad',
            'CA_BOBLIGATORIO': True,
            'CA_BHABILITADO': True,
            'CA_BASIGNARVALOR': False,
        },
    )
    metadata = {
        'resultado_calidad': registro.RCO_CESTADO,
        'comentario': registro.RCO_COBSERVACION or '',
        'usuario_id': usuario.id if usuario else None,
        'usuario': _responsable_texto(usuario, registro.RCO_CRESPONSABLE_SISTEMA),
        'fecha_hora': timezone.localtime(fecha).strftime('%d/%m/%Y %H:%M'),
        'fecha_iso': fecha.isoformat(),
        'citacion_id': registro.CI_NID_id,
        'paso_operacion': PASO_ANALISIS_CALIDAD,
        'origen': registro.RCO_CORIGEN,
        'cierre_automatico': registro.RCO_BCIERRE_AUTOMATICO,
        'autoriza_salida': registro.RCO_BAUTORIZA_SALIDA,
    }
    DATO_OPERACION.objects.update_or_create(
        CI_NID=registro.CI_NID,
        CAMP_NID=campo,
        defaults={
            'EP_NID': registro.EP_NID,
            'US_NID': usuario,
            'SC_NID': registro.CI_NID.SC_NID,
            'ET_NID': registro.ET_NID or registro.CI_NID.ETAPA_ACTUAL,
            'DO_CVALOR': json.dumps(metadata, ensure_ascii=False),
            'DO_NPESO': None,
            'DO_FFECHAREGISTRO': fecha,
        },
    )


@transaction.atomic
def asegurar_calidad_iniciada(proceso_operacion, usuario=None, origen=RESULTADO_CALIDAD_OPERACION.Origen.OPERACION_PLANTA, responsable_sistema='', fecha_inicio=None):
    citacion_id = proceso_operacion.pk if isinstance(proceso_operacion, CITACION) else proceso_operacion
    citacion = CITACION.objects.select_for_update().get(pk=citacion_id)
    usuario = _usuario_responsable(citacion, usuario)
    fecha = fecha_inicio or timezone.now()
    registro, creado = RESULTADO_CALIDAD_OPERACION.objects.select_for_update().get_or_create(
        CI_NID=citacion,
        defaults={
            'EP_NID': citacion.EP_NID,
            'PL_NID': citacion.PL_NID,
            'ET_NID': citacion.ETAPA_ACTUAL,
            'CA_NID': citacion.CA_NID,
            'RCO_CNUMERO_GUIA': _numero_guia(citacion),
            'RCO_CESTADO': RESULTADO_CALIDAD_OPERACION.Estado.PENDIENTE,
            'RCO_CORIGEN': origen,
            'RCO_FINICIO': fecha,
            'RCO_COBSERVACION': 'En espera de resultados de análisis',
            'US_NID': usuario,
            'RCO_CRESPONSABLE_SISTEMA': responsable_sistema or '',
        },
    )
    if not creado:
        if es_new_jersey_p2_calidad(citacion) and not registro.RCO_CNUMERO_GUIA:
            guia = _numero_guia(citacion)
            if guia:
                registro.RCO_CNUMERO_GUIA = guia
                registro.save(update_fields=['RCO_CNUMERO_GUIA'])
        return registro, False

    detalle = _detalle_evento(
        registro, '', registro.RCO_CESTADO, origen,
        'En espera de resultados de análisis', usuario, responsable_sistema,
    )
    _crear_historial(
        registro, 'CALIDAD_INICIO', '', registro.RCO_CESTADO, origen,
        'En espera de resultados de análisis', usuario, responsable_sistema, fecha,
    )
    _crear_log(registro, usuario, 'CALIDAD_INICIO', detalle)
    _crear_log(registro, usuario, 'CALIDAD_ESPERANDO_RESULTADO', detalle)
    _sincronizar_metadata_legacy(registro, usuario, fecha)
    return registro, True


@transaction.atomic
def procesar_resultado_calidad(
    proceso_operacion,
    estado_solicitado,
    origen,
    observacion='',
    usuario=None,
    responsable_sistema='',
    fecha_resultado=None,
    evento_integracion=None,
    enviar_draft_post_commit=True,
):
    citacion_id = proceso_operacion.pk if isinstance(proceso_operacion, CITACION) else proceso_operacion
    citacion = CITACION.objects.select_for_update().get(pk=citacion_id)
    usuario = _usuario_responsable(citacion, usuario)
    if origen not in RESULTADO_CALIDAD_OPERACION.Origen.values:
        raise ValueError('Origen de calidad no valido.')
    estado_solicitado_normalizado = str(estado_solicitado or '').strip().upper()
    if estado_solicitado_normalizado not in RESULTADO_CALIDAD_OPERACION.Estado.values:
        raise ValueError('Estado de calidad no valido.')
    if (
        estado_solicitado_normalizado
        == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION
    ):
        raise ValueError(
            'El estado pendiente de revision solo puede originarse desde un rechazo BOT validado.'
        )

    es_p2 = es_new_jersey_p2_calidad(citacion)
    manual_calidad = bool(
        responsable_sistema == 'MANUAL_CALIDAD'
        and enviar_draft_post_commit is False
        and (
            origen == RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD
            or (
                es_flujo_recepcion_estanque_sbh_calidad(citacion)
                and origen == RESULTADO_CALIDAD_OPERACION.Origen.OPERACION_PLANTA
            )  # Compatibilidad con decisiones SBH registradas antes del origen dedicado.
        )
    )
    revision_historica = bool(
        origen == RESULTADO_CALIDAD_OPERACION.Origen.REVISION_MANUAL
        and RESULTADO_CALIDAD_OPERACION.objects.filter(
            CI_NID=citacion,
            RCO_CESTADO=RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION,
        ).exists()
    )
    if requiere_calidad_manual(citacion) and not (manual_calidad or revision_historica):
        raise ValueError('La calidad de este flujo se decide manualmente por CALIDAD en Operacion Planta.')
    from apps.home import transferencia_sbh as tsbh, sap_transferencia_sbh as sap_tsbh
    if tsbh.es_nuevo(citacion):
        solicitud = sap_tsbh.estado(citacion, 'solicitud')
        if estado_solicitado_normalizado == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO and not solicitud['created']:
            raise ValueError('Debe confirmar la Solicitud de Traslado SAP antes de aprobar Calidad.')
        if solicitud['estado'] == 'ENVIANDO':
            raise ValueError('Existe un envío SAP en curso; espere su resultado antes de decidir Calidad.')
    registro, _ = asegurar_calidad_iniciada(citacion, usuario, origen, responsable_sistema)
    registro = RESULTADO_CALIDAD_OPERACION.objects.select_for_update().get(pk=registro.pk)
    estado_nuevo = estado_solicitado_normalizado
    if (
        estado_solicitado_normalizado == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO
        and es_rechazo_bot_revisable(citacion, evento_integracion)
    ):
        estado_nuevo = RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION
    estado_anterior = registro.RCO_CESTADO
    from apps.home.services.ingreso_sap_sbh import requiere_calidad_planta, calidad_opcional
    requiere_borrador_manual = calidad_opcional(citacion)
    rechazo = (
        estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO and rechazo_sbh.recepcion(citacion)
    )
    if rechazo and not str(observacion or '').strip():
        raise ValueError('Debe indicar el motivo del rechazo de Calidad.')
    if rechazo and (
        citacion.CI_CESTADO == 'TERMINADO'
        or OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            OPL_CPASO='Confirmar Salida',
        ).exists()
    ):
        raise ValueError('No puede rechazar una recepción cerrada.')
    if rechazo and not usuario and not responsable_sistema:
        raise ValueError('Falta el responsable del rechazo de Calidad.')
    if requiere_borrador_manual and not rechazo and estado_nuevo != RESULTADO_CALIDAD_OPERACION.Estado.APROBADO:
        raise ValueError('La decisión paralela de Calidad solo permite registrar la aprobación.')
    if estado_nuevo == estado_anterior:
        from apps.home.transferencia_sbh import es_nuevo
        if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO and (enviar_draft_post_commit or es_nuevo(citacion) or requiere_calidad_planta(citacion)):
            _agendar_borrador_sap_recepcion_aprobada(citacion, usuario)
        return registro, False
    if rechazo_sbh.recepcion(citacion) and estado_anterior == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO:
        raise ValueError('Calidad ya registró el rechazo definitivo.')
    correccion_p2 = (
        es_p2 and estado_anterior == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO
        and estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO
    )
    if not correccion_p2 and estado_nuevo not in TRANSICIONES_PERMITIDAS.get(estado_anterior, set()):
        raise ValueError(f'Transicion de calidad no permitida: {estado_anterior} -> {estado_nuevo}.')

    fecha = fecha_resultado or timezone.now()
    duracion = max(int((fecha - registro.RCO_FINICIO).total_seconds()), 0)
    registro.RCO_CESTADO = estado_nuevo
    registro.RCO_CORIGEN = origen
    registro.RCO_COBSERVACION = str(observacion or '').strip()
    registro.RCO_FACTUALIZACION = fecha
    registro.US_NID = usuario
    registro.RCO_CRESPONSABLE_SISTEMA = responsable_sistema or ''
    registro.RCO_FDETENCION_TEMPORIZADOR = (None if correccion_p2 else registro.RCO_FDETENCION_TEMPORIZADOR) or fecha
    registro.RCO_NDURACION_SEGUNDOS = max(registro.RCO_NDURACION_SEGUNDOS, duracion)

    if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APRUEBA_CLIENTE:
        registro.RCO_FSOLICITUD_CLIENTE = fecha
        evento = 'CALIDAD_APRUEBA_CLIENTE'
    elif estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION:
        registro.RCO_FRESOLUCION_FINAL = None
        registro.RCO_FCIERRE = None
        registro.RCO_BCIERRE_AUTOMATICO = False
        registro.RCO_BAUTORIZA_SALIDA = False
        evento = 'CALIDAD_RECHAZADA_PENDIENTE_REVISION'
    else:
        registro.RCO_FRESOLUCION_FINAL = fecha
        registro.RCO_FCIERRE = fecha
        registro.RCO_BCIERRE_AUTOMATICO = not manual_calidad
        registro.RCO_BAUTORIZA_SALIDA = estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO and not es_p2 and not rechazo
        if es_p2 and not rechazo and estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO:
            registro.RCO_FCIERRE = None
            registro.RCO_BCIERRE_AUTOMATICO = False
            registro.RCO_FDETENCION_TEMPORIZADOR = None
        if estado_anterior == RESULTADO_CALIDAD_OPERACION.Estado.APRUEBA_CLIENTE:
            evento = f'CALIDAD_RESPUESTA_CLIENTE_{"APROBADA" if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO else "RECHAZADA"}'
        elif estado_anterior == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION:
            evento = (
                'CALIDAD_REVISION_MANUAL_APROBADA'
                if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO
                else 'CALIDAD_REVISION_MANUAL_RECHAZADA'
            )
        else:
            evento = 'CALIDAD_APROBADA' if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO else 'CALIDAD_RECHAZADA'

    registro.save()
    detalle = _detalle_evento(registro, estado_anterior, estado_nuevo, origen, observacion, usuario, responsable_sistema)
    _crear_historial(registro, evento, estado_anterior, estado_nuevo, origen, observacion, usuario, responsable_sistema, fecha)
    _crear_log(registro, usuario, evento, detalle)

    if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APRUEBA_CLIENTE:
        _crear_log(registro, usuario, 'CALIDAD_ESPERANDO_CLIENTE', detalle)
    elif estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO_PENDIENTE_REVISION:
        _crear_log(registro, usuario, 'CALIDAD_PENDIENTE_REVISION_MANUAL', detalle)
    elif rechazo or (not es_p2 and not requiere_borrador_manual):
        OPERACION_PLANTA_LOG.objects.get_or_create(
            CI_NID=citacion,
            OPL_CPASO=PASO_ANALISIS_CALIDAD,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            defaults={
                'US_NID': usuario,
                'EP_NID': citacion.EP_NID,
                'PL_NID': citacion.PL_NID,
                'OPL_CPERFIL_RESPONSABLE': PERFIL_CALIDAD,
                'OPL_COBSERVACION': json.dumps(detalle, ensure_ascii=False),
                'OPL_FFECHAREGISTRO': fecha,
            },
        )
        _crear_log(
            registro, usuario,
            'CALIDAD_CIERRE_MANUAL' if manual_calidad else 'CALIDAD_CIERRE_AUTOMATICO',
            detalle,
        )
        if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO:
            _crear_log(
                registro, usuario,
                'CALIDAD_AVANCE_MANUAL' if manual_calidad else 'CALIDAD_AVANCE_AUTOMATICO',
                detalle,
            )
        elif rechazo:
            _crear_log(registro, usuario, 'CALIDAD_PENDIENTE_PESAJE_SALIDA',
                       dict(detalle, observacion=rechazo_sbh.PENDIENTE))
            # El rechazo cierra Calidad. Portería es quien termina la operación.
            citacion.CI_CESTADO = 'RECHAZADO'
            citacion.CI_FFECHATERMINO = None
            citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        else:
            salida_detalle = dict(detalle, observacion=MENSAJE_SALIDA_RECHAZO)
            _crear_log(registro, usuario, 'CALIDAD_SALIDA_AUTORIZADA', salida_detalle)
            if not es_recepcion_bodega_externa_calidad(citacion):
                citacion.CI_CESTADO = 'RECHAZADO'
                citacion.CI_FFECHATERMINO = fecha
                citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])

    _sincronizar_metadata_legacy(registro, usuario, fecha)
    if es_p2 and not rechazo and estado_nuevo in {
        RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
        RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO,
    }:
        from apps.home.new_jersey_p2 import cerrar_citacion_p2_si_corresponde
        cerrar_citacion_p2_si_corresponde(
            citacion, resultado_calidad=registro, fecha=fecha,
        )
    from apps.home.transferencia_sbh import es_nuevo
    if estado_nuevo == RESULTADO_CALIDAD_OPERACION.Estado.APROBADO and (enviar_draft_post_commit or es_nuevo(citacion) or requiere_calidad_planta(citacion)):
        _agendar_borrador_sap_recepcion_aprobada(citacion, usuario)
    return registro, True


def serializar_resultado_calidad(registro, ahora=None):
    ahora = ahora or timezone.now()
    fin = registro.RCO_FDETENCION_TEMPORIZADOR or ahora
    duracion = registro.RCO_NDURACION_SEGUNDOS
    if registro.temporizador_activo:
        duracion = max(int((fin - registro.RCO_FINICIO).total_seconds()), 0)
    horas, resto = divmod(duracion, 3600)
    minutos, segundos = divmod(resto, 60)
    mensajes = {
        registro.Estado.PENDIENTE: 'En espera de resultados de análisis',
        registro.Estado.APROBADO: 'Resultado de calidad: APROBADO',
        registro.Estado.RECHAZADO: (
            rechazo_sbh.PENDIENTE if rechazo_sbh.recepcion(registro.CI_NID) else
            'Resultado de calidad: RECHAZADO'
            if es_new_jersey_p2_calidad(registro.CI_NID) else MENSAJE_SALIDA_RECHAZO
        ),
        registro.Estado.RECHAZADO_PENDIENTE_REVISION: MENSAJE_RECHAZO_PENDIENTE_REVISION,
        registro.Estado.APRUEBA_CLIENTE: 'Análisis interno finalizado. En espera de aprobación del cliente.',
    }
    return {
        'id': registro.id,
        'estado': registro.RCO_CESTADO,
        'resultado_calidad': registro.RCO_CESTADO,
        'origen': registro.RCO_CORIGEN,
        'observacion': registro.RCO_COBSERVACION or '',
        'comentario': registro.RCO_COBSERVACION or '',
        'usuario': _responsable_texto(registro.US_NID, registro.RCO_CRESPONSABLE_SISTEMA),
        'inicio_iso': registro.RCO_FINICIO.isoformat(),
        'inicio': timezone.localtime(registro.RCO_FINICIO).strftime('%d/%m/%Y %H:%M'),
        'ultimo_cambio': timezone.localtime(registro.RCO_FACTUALIZACION).strftime('%d/%m/%Y %H:%M'),
        'cierre': timezone.localtime(registro.RCO_FCIERRE).strftime('%d/%m/%Y %H:%M') if registro.RCO_FCIERRE else '',
        'solicitud_cliente': timezone.localtime(registro.RCO_FSOLICITUD_CLIENTE).strftime('%d/%m/%Y %H:%M') if registro.RCO_FSOLICITUD_CLIENTE else '',
        'resolucion_final': timezone.localtime(registro.RCO_FRESOLUCION_FINAL).strftime('%d/%m/%Y %H:%M') if registro.RCO_FRESOLUCION_FINAL else '',
        'temporizador_activo': registro.temporizador_activo,
        'duracion_segundos': duracion,
        'duracion_legible': f'{horas:02d}:{minutos:02d}:{segundos:02d}',
        'cierre_automatico': registro.RCO_BCIERRE_AUTOMATICO,
        'autoriza_salida': registro.RCO_BAUTORIZA_SALIDA,
        'mensaje': mensajes[registro.RCO_CESTADO],
        'historial': [
            {
                'evento': item.RCH_CEVENTO,
                'estado_anterior': item.RCH_CESTADO_ANTERIOR or '',
                'estado_nuevo': item.RCH_CESTADO_NUEVO,
                'origen': item.RCH_CORIGEN,
                'observacion': item.RCH_COBSERVACION or '',
                'responsable': _responsable_texto(item.US_NID, item.RCH_CRESPONSABLE_SISTEMA),
                'fecha': timezone.localtime(item.RCH_FFECHAREGISTRO).strftime('%d/%m/%Y %H:%M'),
            }
            for item in registro.historial.select_related('US_NID').order_by('RCH_FFECHAREGISTRO', 'id')
        ],
    }
