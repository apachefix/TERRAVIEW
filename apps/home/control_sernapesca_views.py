"""Mantención del maestro Sernapesca por SKU, limitada a SBH."""
from django.core.exceptions import ValidationError
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from apps.home import views
from apps.home.models import ITEM
from apps.home.services import trazabilidad_sernapesca as traza


@require_http_methods(['GET', 'POST'])
def control(request):
    if views.Verificar_empresa(request) != 2 or not traza.puede_mantener(request.user):
        return HttpResponseForbidden('Se requiere el permiso Control Sernapesca de SBH.')
    mensaje = ''
    error = ''
    if request.method == 'POST':
        valor = request.POST.get('estado')
        estados = {'SI': True, 'NO': False, 'SIN_CONFIGURAR': None}
        try:
            if valor not in estados:
                raise ValidationError('Seleccione la condición de trazabilidad.')
            mensaje = traza.configurar(request.user, request.POST.get('sku'),
                                       request.POST.get('nombre'), estados[valor])
        except ValidationError as exc:
            error = ' '.join(exc.messages)
    busqueda = str(request.GET.get('q') or '').strip()[:128]
    items = ITEM.objects.filter(EP_NID_id=2)
    if busqueda:
        items = items.filter(IT_CCODIGO__icontains=busqueda)
    items = items.order_by('IT_CCODIGO', 'id')[:100]
    return render(request, 'home/PLANIFICACION/control_sernapesca.html', {
        'items': items, 'busqueda': busqueda, 'mensaje': mensaje, 'error': error,
    })
