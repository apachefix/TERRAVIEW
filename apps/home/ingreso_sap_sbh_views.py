from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from apps.home import views
from apps.home.models import CITACION, DETALLE_SECUENCIA, SYSLOGGER, INGRESO_SAP_SBH
from apps.home.services import ingreso_sap_sbh as ingreso
from apps.home.services.saldo_peso_guia import SaldoGuiaError


@transaction.non_atomic_requests(using='default')
@require_POST
def accion(request, pk, accion):
    empresa = views.Verificar_empresa(request)
    if empresa != 2 or not views._usuario_tiene_acceso_empresa(request.user, 2) or not views.usuario_es_asistente_cd(request.user):
        return JsonResponse({'success': False, 'message': 'Solo Asistente_C_D de SBH puede operar este ingreso.'}, status=403)
    if accion not in ('preview', 'revision', 'borrador'):
        return JsonResponse({'success': False, 'message': 'Acción no disponible.'}, status=404)
    try:
        citacion = CITACION.objects.select_related('SC_NID', 'PL_NID').get(pk=pk, EP_NID_id=2, CI_BHABILITADO=True, CI_BARCHIVADO=False)
        if not ingreso.aplica(citacion):
            raise ValueError('Esta acción requiere Recepción Estanque SBH.')
        if ingreso.calidad_opcional(citacion):
            return JsonResponse({'success': False, 'message': 'Use Creador borrador SAP en Resultado Calidad.'}, status=409)
        from apps.home.services import muestreo_patio as mp
        if mp.derivacion_aplica(citacion) and not ingreso.rama_patio(citacion):
            raise ValueError('Calidad debe aprobar el muestreo en patio.')
        if not DETALLE_SECUENCIA.objects.filter(SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL, SE_NPASO=3, SE_BHABILITADO=True).exists() or SYSLOGGER.objects.filter(LOG_CADD1=str(pk), LOG_COPERACION='ENVIA_CD_NEXT').exists():
            raise ValueError('La etapa de Asistente_C_D ya no está disponible.')
        if 'estanque' in request.POST:
            _, error_destino = views.validar_estanque_recepcion_persistido(citacion, request.POST)
            if error_destino:
                raise ValueError(error_destino)
        if 'peso_guia' in request.POST:
            from decimal import Decimal
            if Decimal(request.POST['peso_guia'].replace(',', '.')) != Decimal(views.obtener_peso_informado_guia(citacion).replace(',', '.')):
                raise ValueError('El peso difiere del peso guardado. Confirme y revise otra vista previa.')
        if accion == 'borrador':
            resultado = ingreso.generar_borrador(citacion, request.user, request.POST.get('preview_token'))
            return JsonResponse({'success': True, 'preparacion': resultado})
        if accion not in ('preview', 'revision'):
            raise ValueError('Acción no válida.')
        resultado = ingreso.preparar(citacion, accion)
        return JsonResponse({'success': True, 'preparacion': resultado})
    except CITACION.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Citación no disponible.'}, status=404)
    except Exception as exc:
        registro = INGRESO_SAP_SBH.objects.filter(CI_NID_id=pk).first()
        if registro and registro.estado in ('NUEVO', 'ERROR'):
            registro.preparacion = {**registro.preparacion, 'token': ''}
            registro.save(update_fields=['preparacion', 'actualizado'])
        respuesta = {'success': False, 'message': str(exc)}
        if isinstance(exc, (ingreso.sbh_transporte.LongitudTransporteError, ingreso.sbh_transporte.VerificacionTransporteError)):
            respuesta['preparacion'] = ingreso.presentacion(citacion)
        if isinstance(exc, SaldoGuiaError):
            respuesta.update(field='peso_informado_guia', saldo_peso_guia_sap=exc.datos)
        return JsonResponse(respuesta, status=409)


@transaction.non_atomic_requests(using='default')
@require_POST
def preparar_cierre(request, pk, accion):
    if accion not in ('peso', 'lotes'):
        return JsonResponse({'success': False, 'message': 'Acción no disponible.'}, status=404)
    if (views.Verificar_empresa(request) != 2
            or not views._usuario_tiene_acceso_empresa(request.user, 2)
            or not views.usuario_puede_paso_operacion(request.user, ['ASISTENTE DE RECEPCION'])):
        return JsonResponse({'success': False, 'message': 'Solo Asistente de Recepción SBH puede preparar el cierre.'}, status=403)
    try:
        citacion = CITACION.objects.select_related('SC_NID', 'PL_NID').get(
            pk=pk, EP_NID_id=2, CI_BHABILITADO=True, CI_BARCHIVADO=False)
        if not ingreso.aplica(citacion) or views.obtener_paso_activo_operacion(citacion)[0] != views.PASO_AUTORIZAR_SALIDA:
            raise ValueError('Autorizar Salida no es la etapa activa de Recepción Estanque SBH.')
        if accion == 'peso':
            if not ingreso.qa_peso_manual_habilitado():
                return JsonResponse({'success': False, 'message': 'El peso manual solo está disponible en QA.'}, status=403)
            resultado = ingreso.guardar_peso_prueba(citacion, request.user, request.POST.get('peso_neto_sap_kg'))
        else:
            resultado = ingreso.preparar_lotes_cierre(
                citacion, request.user, token_confirmacion=request.POST.get('token_confirmacion', ''))
        return JsonResponse({'success': True, 'preparacion': resultado})
    except CITACION.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Citación no disponible.'}, status=404)
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=409)
