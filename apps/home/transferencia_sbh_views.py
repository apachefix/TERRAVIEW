"""Adaptadores HTTP del ingreso/preview/reintento de Transferencia SBH."""
import logging
from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from . import transferencia_sbh as flujo, sap_transferencia_sbh as sap
from .models import CITACION

logger = logging.getLogger(__name__)


@require_GET
def consultar_guia(request):
    from . import views
    empresa = views.Verificar_empresa(request)
    if empresa != 2 or not views._usuario_tiene_acceso_empresa(request.user, 2) or not views.usuario_es_asistente_recepcion(request.user):
        return JsonResponse({'success': False, 'message': 'Solo ASISTENTE_RECEPCION de Empresa 2 puede consultar la guía.'}, status=403)
    try:
        return JsonResponse({'success': True, 'read_only': True, 'guia': sap.consultar_guia(request.GET.get('folio'))})
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        logger.exception('No fue posible consultar guía de Transferencia SBH')
        return JsonResponse({'success': False, 'message': 'No fue posible consultar la guía SAP. Contacte a TI.'}, status=502)


@transaction.non_atomic_requests
@require_POST
def documento(request, pk, tipo, accion):
    from . import views
    if tipo not in sap.DOCUMENTOS or accion not in {'preview', 'crear', 'reenviar', 'peso-qa'} or (accion == 'reenviar' and tipo != 'solicitud') or (accion == 'peso-qa' and tipo != 'final'):
        return JsonResponse({'success': False}, status=404)
    empresa = views.Verificar_empresa(request)
    if empresa != 2 or not views._usuario_tiene_acceso_empresa(request.user, 2):
        return JsonResponse({'success': False, 'message': 'Sin acceso a Empresa 2.'}, status=403)
    perfiles = ['CALIDAD', 'ASISTENTE RECEPCION'] if tipo == 'solicitud' else ['ASISTENTE RECEPCION']
    if not views.usuario_puede_paso_operacion(request.user, perfiles):
        return JsonResponse({'success': False, 'message': 'Perfil no autorizado para esta acción.'}, status=403)
    citacion = CITACION.objects.select_related('SC_NID', 'detalle_operacional').filter(
        pk=pk, EP_NID_id=2, CI_BHABILITADO=True, CI_BARCHIVADO=False,
    ).exclude(CI_CESTADO='TERMINADO').first()
    if not citacion or not flujo.es_nuevo(citacion):
        return JsonResponse({'success': False, 'message': 'Transferencia nueva no encontrada.'}, status=404)
    from apps.home.services import salida_rechazo_sbh
    if salida_rechazo_sbh.resultado(citacion):
        return JsonResponse({'success': False, 'message': 'Recepción rechazada por Calidad.'}, status=409)
    permitidos = {'_empresa_id', 'csrfmiddlewaretoken'}
    if tipo == 'final' and accion == 'peso-qa':
        permitidos.update({'peso_entrada_qa_mt', 'peso_salida_qa_mt'})
    if (tipo == 'solicitud' and set(request.POST) - permitidos) or (tipo == 'final' and set(request.POST) - permitidos) or any(
            k in request.POST for k in ('tk_destino', 'warehouse', 'destino', 'item_code', 'quantity', 'batches')):
        return JsonResponse({'success': False, 'message': 'Los datos SAP se resuelven desde backend; no se aceptan modificaciones manuales.'}, status=409)
    if accion == 'preview' and not sap.preview_habilitado():
        return JsonResponse({'success': False, 'message': sap.MENSAJE_QA_DESHABILITADO}, status=403)
    if accion == 'peso-qa':
        try:
            if not sap.pesos_qa_habilitados(citacion):
                raise PermissionError(sap.MENSAJE_QA_DESHABILITADO)
            def kg(campo):
                texto = str(request.POST.get(campo) or '').strip().replace(',', '.')
                if not texto:
                    return ''
                try:
                    peso = Decimal(texto) * 1000
                    if not peso.is_finite() or peso <= 0:
                        raise ValueError('Los pesos QA deben ser números positivos en MT.')
                    return peso
                except InvalidOperation:
                    raise ValueError('Los pesos QA deben ser números positivos en MT.')
            resumen = sap.guardar_peso_qa_final(citacion, request.user,
                kg('peso_salida_qa_mt'), peso_entrada_qa_kg=kg('peso_entrada_qa_mt'))
        except PermissionError as exc:
            return JsonResponse({'success': False, 'message': str(exc)}, status=403)
        except ValueError as exc:
            return JsonResponse({'success': False, 'message': str(exc)}, status=409)
        return JsonResponse({'success': True, 'message': 'Pesos QA guardados. Los tickets de Romana permanecen intactos.', 'peso': resumen})
    if accion == 'preview':
        if tipo == 'solicitud' and not sap.preview_habilitado():
            return JsonResponse({'success': False, 'message': sap.MENSAJE_QA_DESHABILITADO}, status=403)
        preview = sap.build_documento(citacion, tipo)
        success = bool(preview['ready_for_post'] and preview['payload'])
        detalle = ' '.join(preview['errors']) or 'No se obtuvo un payload válido.'
        return JsonResponse({
            'success': success, 'read_only': True, 'preview': preview,
            'message': 'Previsualización generada.' if success else f'No fue posible construir la previsualización: {detalle}',
        }, status=200)
    if tipo == 'solicitud':
        # La ruta antigua /crear/ no puede eludir las reglas del reenvío.
        try:
            result = sap.enviar_documento(citacion, request.user, tipo, origen_envio='REINTENTO_MANUAL')
        except Exception:
            logger.error('Resultado de reenvío no confirmado citacion=%s', citacion.pk)
            return JsonResponse({'success': False, 'message': sap.MENSAJE_INCIERTO}, status=503)
    else:
        result = sap.enviar_documento(citacion, request.user, tipo)
    return JsonResponse(result, status=200 if result.get('success') else result.get('http_status', 409))
