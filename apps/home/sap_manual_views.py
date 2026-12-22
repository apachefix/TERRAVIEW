"""Entradas HTTP de SAP manual. El alcance se verifica también al guardar."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.http import Http404, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from pathlib import Path

from apps.home import models as m, views
from apps.home.services import sap_manual as manual


def _empresa(request):
    empresa = views.Verificar_empresa(request)
    if empresa != 2:
        raise PermissionDenied
    return empresa


@require_http_methods(['GET', 'POST'])
def planificar(request, tipo):
    empresa = _empresa(request)
    tipo = tipo.upper()
    if not manual.puede_planificar(request.user, empresa, tipo):
        raise PermissionDenied
    form = manual.PlanificacionManualForm(request.POST or None, tipo=tipo, initial={'clave': uuid4()})
    if request.method == 'POST' and form.is_valid():
        try:
            citacion = manual.crear_planificacion(request.user, empresa, tipo, form.cleaned_data)
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            return redirect('sap_manual_citacion', pk=citacion.pk)
    citaciones = m.CITACION.objects.filter(EP_NID_id=empresa, SC_NID__SE_CCODIGO__in=manual.codigos_tipo(tipo),
        CI_BHABILITADO=True).select_related('PL_NID', 'SC_NID', 'detalle_operacional').order_by('-pk')
    return render(request, 'home/PLANIFICACION/sap_manual.html', {
        'titulo': manual.NOMBRES[tipo], 'form': form, 'citaciones': citaciones,
    }, status=400 if request.method == 'POST' else 200)


def _citacion(request, pk):
    empresa = _empresa(request)
    citacion = get_object_or_404(m.CITACION.objects.select_related('SC_NID', 'PL_NID', 'detalle_operacional'),
        pk=pk, EP_NID_id=empresa, SC_NID__SE_CCODIGO__in=manual.CODIGOS_MANUALES, CI_BHABILITADO=True)
    if not manual.puede_ver(request.user, citacion):
        raise PermissionDenied
    return citacion


@require_http_methods(['GET', 'POST'])
def operacion(request, pk):
    citacion = _citacion(request, pk)
    paso, responsables = manual.paso_actual(citacion)
    cierre_administrativo = views.operacion_planta_cierre_administrativo(citacion)
    editable = not cierre_administrativo and manual.puede_operar_etapa(request.user, paso, responsables) and not citacion.PL_NID.PL_BARCHIVADO
    form = None
    status = 200
    if request.method == 'POST':
        if not editable:
            raise PermissionDenied
        try:
            form = manual.completar(citacion, request.user, request.POST, request.FILES)
            if form is None:
                return redirect('sap_manual_citacion', pk=pk)
            status = 400
        except ValueError as exc:
            form = manual.PasoManualForm(request.POST, request.FILES, citacion=citacion)
            form.full_clean()
            form.add_error(None, str(exc))
            status = 409
    elif editable:
        form = manual.PasoManualForm(citacion=citacion)
    datos = m.DATO_OPERACION.objects.filter(CI_NID=citacion, EP_NID=citacion.EP_NID).exclude(CAMP_NID__CA_CCODIGO__startswith='MANUAL_HUELLA_').select_related('CAMP_NID', 'US_NID').order_by('pk')
    return render(request, 'home/CITACION/sap_manual.html', {
        'citacion': citacion, 'paso': 'Retorno a planta desde bodega externa' if paso == manual.REGRESO_BODEGA else views.nombre_visible_paso_operacion(citacion, paso), 'responsables': responsables, 'form': form,
        'cierre_administrativo': cierre_administrativo,
        'datos': datos, 'documentos': citacion.documentos_expediente.filter(CD_BACTIVO=True),
        'historial': m.ETAPA_LOG.objects.filter(CI_NID=citacion, EL_FFECHAFIN__isnull=False).select_related('ET_NID', 'US_FIN_ID').order_by('EL_FFECHAFIN'),
    }, status=status)


@require_http_methods(['GET'])
def documento(request, pk, documento_id):
    citacion = _citacion(request, pk)
    doc = get_object_or_404(citacion.documentos_expediente, pk=documento_id, EP_NID=citacion.EP_NID, CD_BACTIVO=True)
    ruta = Path(doc.CD_CRUTA_ARCHIVO)
    if not ruta.is_file():
        raise Http404
    return FileResponse(ruta.open('rb'), as_attachment=True, filename=doc.CD_CNOMBRE_ARCHIVO)
