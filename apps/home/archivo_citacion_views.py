import logging
from uuid import uuid4

from django.contrib import messages
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.home.models import CITACION
from apps.home.services.archivo_citacion import (
    _patente_citacion, _referencias_sap, _snapshot_etapas,
    archivar_citacion_forzada, usuario_puede_archivar_citacion,
)


logger = logging.getLogger(__name__)


def ARCHIVAR_CITACION_FORZADA(request, pk):
    if request.method not in {'GET', 'POST'}:
        return HttpResponseNotAllowed(['GET', 'POST'])
    citacion = get_object_or_404(
        CITACION.objects.select_related('EP_NID', 'PL_NID', 'SC_NID', 'CA_NID'), pk=pk,
    )
    if not usuario_puede_archivar_citacion(request.user, citacion.EP_NID_id):
        return HttpResponse('No tiene permiso para archivar esta citación.', status=403)
    if citacion.CI_BARCHIVADO:
        return HttpResponse('La citación ya está archivada.', status=409)

    etapa, paso = _snapshot_etapas(citacion)
    contexto = {
        'citacion': citacion,
        'etapa': etapa,
        'paso': paso,
        'patente': _patente_citacion(citacion, list(citacion.camiones_patio.all())),
        'referencias_sap': _referencias_sap(citacion),
        'error': '',
    }
    if request.method == 'GET':
        return render(request, 'home/CITACION/archivo_forzado_confirmar.html', contexto)

    motivo = str(request.POST.get('motivo') or '').strip()
    if not motivo:
        contexto['error'] = 'Debe indicar el motivo del archivo forzado.'
        return render(request, 'home/CITACION/archivo_forzado_confirmar.html', contexto, status=400)
    if request.POST.get('confirmacion') != str(citacion.id):
        contexto['error'] = 'Escriba el número de la citación para confirmar.'
        return render(request, 'home/CITACION/archivo_forzado_confirmar.html', contexto, status=400)
    try:
        archivo, _ = archivar_citacion_forzada(citacion.id, request.user, motivo)
    except CITACION.DoesNotExist:
        return HttpResponse('Citación no encontrada.', status=404)
    except PermissionError:
        return HttpResponse('No tiene permiso para archivar esta citación.', status=403)
    except ValueError as exc:
        contexto['error'] = str(exc)
        return render(request, 'home/CITACION/archivo_forzado_confirmar.html', contexto, status=409)
    except Exception:
        referencia = f'ARC-{citacion.id}-{uuid4().hex[:8].upper()}'
        logger.exception(
            'Fallo archivo forzado citacion=%s empresa=%s usuario=%s referencia=%s',
            citacion.id, citacion.EP_NID_id, request.user.id, referencia,
        )
        contexto['error'] = (
            'No fue posible archivar la citación. No se realizaron cambios. '
            f'Contacte a TI e indique el código {referencia}.'
        )
        return render(request, 'home/CITACION/archivo_forzado_confirmar.html', contexto, status=503)
    if archivo.CAF_CONFLICTOS:
        messages.warning(
            request,
            'La citación fue archivada con vínculos contradictorios de patio '
            f'resueltos de forma controlada. Auditoría #{archivo.id}.',
        )
    return redirect(
        f'{reverse("trazabilidad_buscar")}?q={citacion.id}&_empresa_id={citacion.EP_NID_id}'
    )
