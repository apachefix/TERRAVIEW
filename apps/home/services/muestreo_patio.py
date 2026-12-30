"""Muestreo físico SBH previo al ingreso. Este módulo no envía datos a SAP."""
import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.home.services.sbh_ruta_calidad import calidad_opcional
from apps.home.models import (
    CAMION_PATIO, CITACION, DATO_OPERACION, MUESTREO_PATIO, NOTIFICACION,
    OPERACION_PLANTA_LOG, PERFIL_USUARIO, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.services.notification_service import crear_notificacion_interna

SECUENCIAS = {
    'RECEPCION_ESTANQUE_SBH', 'RECEPCION_BODEGA_EXTERNA', 'RECEPCION_TRASVASIJE',
    'RECEPCION_PROSESA_PISO_1',
    'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
}
MENSAJE_PENDIENTE = 'Muestreo en patio pendiente: Calidad debe finalizar la toma para el camión actualmente asociado antes de continuar.'
ZONA = ZoneInfo('America/Santiago')
EVENTO_DERIVACION = 'DERIVA_CALIDAD_PATIO'


class MuestreoPendiente(ValueError):
    pass


def secuencia_en_alcance(codigo):
    """Identidad canónica del flujo; Piso 2 retira vacío, no recibe material."""
    return codigo in SECUENCIAS


def en_alcance(citacion):
    return bool(citacion.EP_NID_id == 2 and citacion.CI_CTIPO == 'RECEPCION'
                and secuencia_en_alcance(citacion.SC_NID.SE_CCODIGO))


def requiere(citacion):
    return getattr(citacion, 'CI_BMUESTREO_PATIO', None) is True and en_alcance(citacion)


def derivacion_aplica(citacion):
    """Ingreso de mercadería SBH; excluye New Jersey y otros procesos."""
    if not requiere(citacion) or calidad_opcional(citacion):
        return False
    codigo = citacion.SC_NID.SE_CCODIGO
    if codigo == 'RECEPCION_PROSESA_PISO_1':
        return False  # Prosesa conserva su circuito de Portería y toma en planta.
    if codigo.startswith('RECEPCION_NEW_JERSEY_'):
        return False
    plan = getattr(citacion, 'PL_NID', None)
    if (not getattr(citacion, 'PL_NID_id', None) or not plan
            or getattr(plan, 'EP_NID_id', None) != 2
            or getattr(plan, 'PL_CTIPOCUPO', None) != 'RECEPCION'):
        return False
    from apps.home import views
    return views.queryset_secuencias_recepcion_sbh_por_flujo(
        2, 'INGRESO_MERCADERIA').filter(pk=citacion.SC_NID_id).exists()


def derivada(citacion):
    return SYSLOGGER.objects.filter(
        EP_NID_id=2, LOG_COPERACION=EVENTO_DERIVACION, LOG_CADD1=str(citacion.pk),
    ).exists()


def normalizar_respuesta(valor):
    # No confundir False con vacío, ni aceptar el valor truthy de un texto arbitrario.
    if valor is True or valor in ('Si', 'Sí', 'SI', 'true'):
        return True
    if valor is False or valor in ('No', 'NO', 'false'):
        return False
    raise ValueError('Debe seleccionar Sí o No en ¿Muestreo en patio de camiones?')


def puede_calidad(usuario, empresa_id):
    return bool(str(empresa_id) == '2' and getattr(usuario, 'is_authenticated', False)
                and getattr(usuario, 'is_active', False)
                and USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=2).exists()
                and PERFIL_USUARIO.objects.filter(
                    US_NID=usuario, PE_BHABILITADO=True,
                    PR_NID__PR_BHABILITADO=True, PR_NID__PR_CCODIGO__iexact='CALIDAD',
                ).exists())


def puede_consultar(usuario, empresa_id):
    """Consulta de Calidad para los usuarios actuales de Ingreso de camion."""
    if (str(empresa_id) != '2' or not getattr(usuario, 'is_authenticated', False)
            or not getattr(usuario, 'is_active', False)
            or not USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=2).exists()):
        return False
    from apps.home.views import (
        usuario_puede_ver_control_camion_patio_empresa, usuario_es_asistente_bodega_empresa,
    )
    from apps.home.templatetags.permission_filters import has_vista
    return bool(
        puede_calidad(usuario, empresa_id)
        or usuario_puede_ver_control_camion_patio_empresa(usuario, empresa_id)
        or usuario_es_asistente_bodega_empresa(usuario, empresa_id)
        or has_vista(usuario, 'PLANIFICACIONES')
    )


def patente_actual(camion):
    return ''.join(c for c in camion.CPA_CPATENTE.upper() if c.isalnum())


def camion_actual(citacion):
    # No usar una asociación técnica, una patente planificada ni un vínculo cancelado.
    return CAMION_PATIO.objects.filter(
        EP_NID_id=2, CI_NID=citacion, CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
        US_ASOCIA_ID__isnull=False, CPA_FFECHAASOCIACION__isnull=False,
    ).order_by('-CPA_FFECHAASOCIACION', '-id').first()


def toma_actual(citacion, camion=None):
    if camion is None and hasattr(citacion, '_toma_patio_precargada'):
        return citacion._toma_patio_precargada
    camion = camion or camion_actual(citacion)
    if not camion:
        return None
    return MUESTREO_PATIO.objects.filter(
        EP_NID_id=2, CI_NID=citacion, CPA_NID=camion, patente=patente_actual(camion),
    ).first()


def ingreso_autorizado(citacion):
    return SYSLOGGER.objects.filter(
        EP_NID_id=2, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(citacion.pk),
    ).exists() or OPERACION_PLANTA_LOG.objects.filter(
        EP_NID_id=2, CI_NID=citacion, OPL_CPASO='Habilitar Operacion Planta',
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
    ).exists()


def vigente(citacion):
    return bool(citacion.CI_BHABILITADO and not citacion.CI_BARCHIVADO
                and not citacion.PL_NID.PL_BARCHIVADO and not citacion.CI_FFECHATERMINO
                and str(citacion.CI_CESTADO).upper() not in {
                    'TERMINADO', 'RECHAZADO', 'CANCELADO', 'CANCELADA', 'ANULADO', 'ANULADA',
                })


def disponible(citacion, camion=None):
    return bool(requiere(citacion) and vigente(citacion)
                and (camion or camion_actual(citacion)) and not ingreso_autorizado(citacion)
                and (not derivacion_aplica(citacion) or derivada(citacion)))


def motivo_bloqueo(citacion):
    if not requiere(citacion):
        return ''
    toma = toma_actual(citacion)
    if derivacion_aplica(citacion) and derivada(citacion) and toma and toma.termino:
        if toma.resultado == 'APROBADO':
            return ''
        return 'Rechazado en patio. Destino posterior pendiente de definición.' if toma.resultado == 'RECHAZADO' else 'Pendiente de resultado de Calidad en patio.'
    return '' if toma and toma.termino else MENSAJE_PENDIENTE


def destinatarios(codigo):
    return get_user_model().objects.filter(
        is_active=True, empresas_asignadas__EP_NID_id=2,
        id__in=PERFIL_USUARIO.objects.filter(
            PE_BHABILITADO=True, PR_NID__PR_BHABILITADO=True,
            PR_NID__PR_CCODIGO__iexact=codigo,
        ).values_list('US_NID_id', flat=True),
    ).distinct()


def _avisar(toma, usuario, codigo, contenido, url):
    # El registro se bloquea antes de invocar. Una lectura del aviso no lo regenera.
    campo = 'aviso_calidad' if codigo == 'CALIDAD' else 'aviso_cd'
    if getattr(toma, campo):
        return
    receptores = list(destinatarios(codigo))
    if not receptores:
        return  # Permite entregar el aviso si el perfil se configura posteriormente.
    for receptor in receptores:
        crear_notificacion_interna(
            USER_SENDER_ID=usuario, USER_RECEIVER_ID=receptor, EP_NID=toma.EP_NID,
            NOT_CCONTENIDO=contenido, NOT_CURL=url,
        )
    setattr(toma, campo, timezone.now())
    toma.save(update_fields=[campo])


@transaction.atomic
def asegurar_disponibilidad(citacion, usuario):
    if not requiere(citacion):
        return None
    citacion = CITACION.objects.select_for_update().select_related('SC_NID', 'PL_NID').get(pk=citacion.pk)
    camion = camion_actual(citacion)
    if not disponible(citacion, camion):
        return None
    toma, _ = MUESTREO_PATIO.objects.get_or_create(
        EP_NID_id=2, CI_NID=citacion, CPA_NID=camion, patente=patente_actual(camion),
    )
    toma = MUESTREO_PATIO.objects.select_for_update().get(pk=toma.pk)
    if not toma.inicio and not derivacion_aplica(citacion):
        _avisar(toma, usuario, 'CALIDAD',
                f'Muestreo en patio disponible. Citación #{citacion.pk}; patente {camion.CPA_CPATENTE}.',
                f'{reverse("muestreo_patio_bandeja")}?_empresa_id=2&citacion={citacion.pk}')
    return toma


@transaction.atomic
def notificar_derivacion(citacion, usuario):
    """Entrega el aviso después de persistir la derivación y reutiliza avisos anteriores."""
    if not derivacion_aplica(citacion) or not derivada(citacion):
        raise ValueError('La citación aún no fue derivada a Calidad.')
    toma = asegurar_disponibilidad(citacion, usuario)
    if toma is None:
        raise ValueError('No hay camión disponible para muestreo en patio.')
    receptores = list(destinatarios('CALIDAD'))
    if not receptores:
        raise ValueError('No hay usuarios de Calidad habilitados para SBH.')
    camion = toma.CPA_NID
    detalle = getattr(citacion, 'detalle_operacional', None)
    producto = str(getattr(detalle, 'CDO_CINSUMO', '') or 'Sin información').strip()
    guia = str(camion.CPA_CNUMERO_GUIA or '').strip()
    contenido = (f'Muestreo en patio pendiente. Citación #{citacion.pk}; patente {camion.CPA_CPATENTE}; '
                 f'insumo {producto}; guía {guia or "Sin información"}. Acción: tomar muestra.')
    url = f'{reverse("muestreo_patio_bandeja")}?_empresa_id=2&citacion={citacion.pk}'
    for receptor in receptores:
        existente = NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=receptor, EP_NID_id=2, NOT_CURL=url,
        ).order_by('-id').first()
        if existente:
            if existente.NOT_CCONTENIDO != contenido or not existente.NOT_BHABILITADO:
                existente.NOT_CCONTENIDO = contenido
                existente.NOT_BHABILITADO = True
                existente.NOT_BREAD = False
                existente.NOT_FFECHALEIDO = None
                existente.save(update_fields=['NOT_CCONTENIDO', 'NOT_BHABILITADO', 'NOT_BREAD', 'NOT_FFECHALEIDO'])
        else:
            creado = crear_notificacion_interna(
                USER_SENDER_ID=usuario, USER_RECEIVER_ID=receptor, EP_NID=citacion.EP_NID,
                NOT_CCONTENIDO=contenido, NOT_CURL=url,
            )
            if creado is None:
                raise ValueError('No se pudo entregar el aviso a un usuario de Calidad.')
    if not toma.aviso_calidad:
        toma.aviso_calidad = timezone.now()
        toma.save(update_fields=['aviso_calidad'])
    return toma


@transaction.atomic
def accionar(citacion_id, camion_id, usuario, accion, comentario=''):
    if not puede_calidad(usuario, 2):
        raise PermissionError('Solo Calidad de Empresa 2 puede gestionar el muestreo en patio.')
    citacion = CITACION.objects.select_for_update().select_related('SC_NID', 'PL_NID').get(
        pk=citacion_id, EP_NID_id=2,
    )
    camion = camion_actual(citacion)
    if not disponible(citacion, camion) or str(camion.pk) != str(camion_id):
        raise ValueError('El camión ya no está disponible para esta toma. Actualice la bandeja.')
    toma = asegurar_disponibilidad(citacion, usuario)
    if accion in ('aprobar', 'rechazar'):
        from apps.home import views
        if not views.es_flujo_recepcion_estanque_sbh(citacion) or not derivacion_aplica(citacion):
            raise ValueError('La decisión de patio solo aplica a recepción estanque SBH.')
        if not toma.termino:
            raise ValueError('Debe finalizar la toma antes de registrar el resultado.')
        resultado = 'APROBADO' if accion == 'aprobar' else 'RECHAZADO'
        if toma.resultado and toma.resultado != resultado:
            raise ValueError('La muestra ya tiene una decisión final.')
        if not toma.resultado:
            if not comentario.strip():
                raise ValueError('Debe ingresar la observación del resultado.')
            paso = views.DETALLE_SECUENCIA.objects.filter(SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL, SE_BHABILITADO=True).first()
            if not paso or paso.SE_NPASO != 2:
                raise ValueError('La revisión de Recepción ya no está disponible.')
            toma.resultado, toma.usuario_resultado = resultado, usuario
            toma.fecha_resultado, toma.observacion_resultado = timezone.now(), comentario.strip()
            toma.save(update_fields=['resultado', 'usuario_resultado', 'fecha_resultado', 'observacion_resultado'])
            views.registrar_log_camion_no_planificado(usuario, citacion.EP_NID, 'RESULTADO_PATIO',
                f'Muestra #{toma.pk}: {resultado}. {comentario.strip()}', citacion.pk, resultado, raise_on_error=True)
            if resultado == 'APROBADO':
                views.avanzar_citacion_a_siguiente_etapa(citacion, usuario=usuario, accion='APRUEBA_ASISTENTE')
                views.registrar_log_camion_no_planificado(usuario, citacion.EP_NID, 'APRUEBA_AR',
                    f'Calidad aprueba muestra patio #{toma.pk}; pendiente Asistente_C_D.', citacion.pk, '', raise_on_error=True)
        if resultado == 'APROBADO' and not toma.aviso_cd:
            receptores = list(views.obtener_usuarios_asistente_cd(2))
            if not receptores:
                raise ValueError('No hay Asistente_C_D habilitado para SBH.')
            url = views._url_notificacion_asistente_cd(citacion)
            for receptor in receptores:
                NOTIFICACION.objects.get_or_create(USER_RECEIVER_ID=receptor, EP_NID_id=2, NOT_CURL=url,
                    defaults={'USER_SENDER_ID': usuario, 'NOT_CCONTENIDO': f'Citación #{citacion.pk}: muestreo en patio aprobado. Pendiente de Asistente_C_D. Patente {camion.CPA_CPATENTE}.'})
            toma.aviso_cd = timezone.now()
            toma.save(update_fields=['aviso_cd'])
    elif accion == 'iniciar':
        if not toma.inicio:
            toma.inicio, toma.usuario_inicio = timezone.now(), usuario
            toma.save(update_fields=['inicio', 'usuario_inicio'])
    elif accion == 'finalizar':
        if not toma.inicio:
            raise ValueError('Debe iniciar la toma de muestra antes de finalizar.')
        if not toma.termino:
            if not comentario.strip():
                raise ValueError('Debe ingresar un comentario para finalizar la toma de muestra.')
            toma.termino, toma.usuario_termino, toma.comentario = timezone.now(), usuario, comentario.strip()
            toma.save(update_fields=['termino', 'usuario_termino', 'comentario'])
        if derivacion_aplica(citacion):
            NOTIFICACION.objects.filter(
                EP_NID_id=2,
                USER_RECEIVER_ID__in=destinatarios('CALIDAD'),
                NOT_CURL=f'{reverse("muestreo_patio_bandeja")}?_empresa_id=2&citacion={citacion.pk}',
                NOT_BREAD=False,
            ).update(NOT_BREAD=True, NOT_FFECHALEIDO=timezone.now())
        url = (f'/pla_listone/{citacion.PL_NID_id}?_empresa_id=2&tipo=RECEPCION'
               f'&flujo=INGRESO_MERCADERIA&citacion={citacion.pk}&evento=muestreo_patio_{toma.pk}')
        if not derivacion_aplica(citacion):
            _avisar(toma, usuario, 'ASISTENTE_CD',
                    f'Muestreo en patio finalizado. Citación #{citacion.pk}; patente {camion.CPA_CPATENTE}.\n'
                    f'Comentario: {toma.comentario}\nPendiente de revisión por Asistente C_D.', url)
    else:
        raise ValueError('Acción de muestreo no válida.')
    return toma


def filas_bandeja():
    hoy = timezone.localdate(timezone=ZONA)
    inicio_dia = datetime.combine(hoy, time.min, tzinfo=ZONA)
    fin_dia = datetime.combine(hoy + timedelta(days=1), time.min, tzinfo=ZONA)
    abiertas = MUESTREO_PATIO.objects.filter(inicio__isnull=False, termino__isnull=True, EP_NID_id=2)
    derivadas_ids = [int(valor) for valor in SYSLOGGER.objects.filter(
        EP_NID_id=2, LOG_COPERACION=EVENTO_DERIVACION,
    ).values_list('LOG_CADD1', flat=True) if str(valor).isdigit()]
    citaciones = CITACION.objects.select_related('SC_NID', 'PL_NID', 'detalle_operacional').filter(
        EP_NID_id=2, CI_CTIPO='RECEPCION', CI_BMUESTREO_PATIO=True,
        SC_NID__SE_CCODIGO__in=SECUENCIAS,
    ).filter(Q(CI_FFECHACITACION__gte=inicio_dia, CI_FFECHACITACION__lt=fin_dia, CI_BHABILITADO=True, CI_BARCHIVADO=False,
               PL_NID__PL_BARCHIVADO=False) | Q(pk__in=abiertas.values('CI_NID_id'))
             | Q(pk__in=derivadas_ids)).order_by('CI_FFECHACITACION', 'id')
    filas = []
    for citacion in citaciones:
        if derivacion_aplica(citacion) and not derivada(citacion):
            continue
        if derivacion_aplica(citacion) and not vigente(citacion):
            continue
        camion = camion_actual(citacion)
        toma = toma_actual(citacion, camion)
        lista = disponible(citacion, camion)
        estado = ('Aprobado en patio' if toma and toma.resultado == 'APROBADO' else
                  'Rechazado en patio' if toma and toma.resultado == 'RECHAZADO' else
                  'Pendiente de resultado' if toma and toma.termino and derivacion_aplica(citacion) else
                  'Toma finalizada' if toma and toma.termino else 'Toma en curso' if toma and toma.inicio
                  else 'Pendiente de toma' if lista and derivacion_aplica(citacion)
                  else 'Lista para muestreo' if lista else 'Programada sin camión')
        filas.append(dict(citacion=citacion, camion=camion, toma=toma, estado=estado,
                          guia=camion.CPA_CNUMERO_GUIA if camion else '',
                          puede_iniciar=lista and not (toma and toma.inicio),
                          puede_finalizar=lista and bool(toma and toma.inicio and not toma.termino),
                          puede_decidir=lista and bool(toma and toma.termino and not toma.resultado) and citacion.SC_NID.SE_CCODIGO == 'RECEPCION_ESTANQUE_SBH' and not calidad_opcional(citacion),
                          antecedente=False, en_patio=lista))
        for anterior in citacion.muestreos_patio.exclude(pk=toma.pk if toma else None).select_related('CPA_NID', 'usuario_inicio', 'usuario_termino').order_by('-id'):
            filas.append(dict(citacion=citacion, camion=anterior.CPA_NID, toma=anterior,
                              estado='Toma finalizada' if anterior.termino else 'Toma en curso' if anterior.inicio else 'Lista para muestreo',
                              guia=anterior.CPA_NID.CPA_CNUMERO_GUIA if anterior.CPA_NID else '', antecedente=True))
    return filas


@transaction.atomic
def reconocer_en_planta(citacion, usuario):
    """Solo al alcanzar Toma de muestra tras sus pasos previos; jamás aprueba Calidad."""
    if not requiere(citacion):
        return False
    from apps.home import views
    if views.es_flujo_recepcion_estanque_sbh(citacion) and not calidad_opcional(citacion) and getattr(citacion, 'CI_BMUESTREO_PATIO', None) is True:
        return False  # Patio se resuelve por su decisión vigente, sin fabricar pasos de planta.
    citacion = CITACION.objects.select_for_update().select_related('SC_NID', 'PL_NID').get(pk=citacion.pk)
    if not views.citacion_habilitada_operacion(citacion):
        return False
    nombre_flujo, pasos = views.obtener_pasos_operacion_citacion(citacion)
    paso, responsables, _ = views.obtener_paso_activo_operacion(citacion, pasos)
    if paso != views.PASO_TOMA_MUESTRA:
        return False
    toma = toma_actual(citacion)
    if not toma or not toma.termino:
        return False
    observacion = f'Muestra tomada en patio. Registro #{toma.pk}; camión patio #{toma.CPA_NID_id}; patente {toma.patente}. {toma.comentario}'
    # Metadata compatible para mostrar el reloj y la observación originales en el historial.
    campo = views._obtener_campo_toma_muestra_accion(citacion, usuario)
    DATO_OPERACION.objects.update_or_create(CI_NID=citacion, CAMP_NID=campo, defaults={
        'EP_NID': citacion.EP_NID, 'US_NID': usuario, 'SC_NID': citacion.SC_NID,
        'ET_NID': citacion.ETAPA_ACTUAL, 'DO_FFECHAREGISTRO': toma.inicio,
        'DO_CVALOR': json.dumps(dict(
            accion_registrada=True, tipo_accion='analisis', muestreo_patio_id=toma.pk,
            observacion=observacion, mensaje='Muestra tomada en patio',
            usuario=toma.usuario_inicio.username, usuario_id=toma.usuario_inicio_id,
            fecha=timezone.localtime(toma.inicio).strftime('%d/%m/%Y %H:%M'), fecha_iso=toma.inicio.isoformat(),
            fecha_fin=timezone.localtime(toma.termino).strftime('%d/%m/%Y %H:%M'), fecha_fin_iso=toma.termino.isoformat(),
            usuario_fin=toma.usuario_termino.username, usuario_fin_id=toma.usuario_termino_id,
        ), ensure_ascii=False),
    })
    OPERACION_PLANTA_LOG.objects.get_or_create(
        CI_NID=citacion, OPL_CPASO=views.PASO_TOMA_MUESTRA,
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        defaults=dict(EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID, US_NID=usuario,
                      OPL_CPERFIL_RESPONSABLE=' / '.join(responsables), OPL_COBSERVACION=observacion),
    )
    toma.reconocido_planta = timezone.now()
    toma.save(update_fields=['reconocido_planta'])
    siguiente, _, _ = views.obtener_paso_activo_operacion(citacion, pasos)
    if siguiente == views.PASO_ANALISIS_CALIDAD or views.es_recepcion_bodega_externa_operacion(citacion) or calidad_opcional(citacion):
        views.asegurar_calidad_iniciada(citacion, usuario)
    return True
