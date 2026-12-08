from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from apps.home.models import CITACION
from apps.home.services import muestreo_patio as muestreo


def _autorizado(request):
    from apps.home.views import Verificar_empresa
    return muestreo.puede_calidad(request.user, Verificar_empresa(request))


@require_GET
def bandeja(request):
    from apps.home.views import Verificar_empresa
    empresa = Verificar_empresa(request)
    if not muestreo.puede_consultar(request.user, empresa):
        return JsonResponse({'success': False, 'message': 'No tiene permisos para consultar Calidad SBH.'}, status=403)
    # La fecha del día se calcula explícitamente en Santiago, incluso si la sesión
    # del servidor usa otra zona horaria.
    from django.utils import timezone
    with timezone.override(muestreo.ZONA):
        return render(request, 'home/CALIDAD_PATIO/bandeja.html', {
            'filas': muestreo.filas_bandeja(), 'hoy': timezone.localdate(),
            'puede_operar': muestreo.puede_calidad(request.user, empresa),
            'citacion_foco': request.GET.get('citacion') if str(request.GET.get('citacion') or '').isdigit() else '',
        })


@require_POST
def accion(request, pk):
    if not _autorizado(request):
        return JsonResponse({'success': False, 'message': 'Acceso exclusivo de Calidad SBH.'}, status=403)
    try:
        toma = muestreo.accionar(pk, request.POST.get('camion_id'), request.user,
                                request.POST.get('accion'), request.POST.get('comentario', ''))
    except CITACION.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Citación no encontrada.'}, status=404)
    except PermissionError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=409)
    return JsonResponse({'success': True, 'toma_id': toma.pk, 'finalizada': bool(toma.termino)})
