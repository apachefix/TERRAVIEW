"""Bloquea rutas operativas de una citación archivada antes de ejecutar la vista."""

from django.http import JsonResponse
from django.db import transaction
from django.db.models import Q
from django.urls import Resolver404, resolve

from apps.home.models import (
    CAMION_PATIO, CAMION_PATIO_NO_PLANIFICADO,
    CAMION_PATIO_TRAZABILIDAD_PLANIFICACION, CITACION, DATO_OPERACION,
    OPERACION_NEW_JERSEY_PROCESO,
)


class CitacionArchivadaMiddleware:
    RUTAS_CITACION_PK = frozenset({
        'cit_listone', 'cit_update_data', 'cit_finalizar_secuencia',
        'cit_finalizar', 'cit_delete', 'cit_iniciar_secuencia', 'cit_addstep',
        'cit_editar_secuencia', 'cit_replace', 'cit_data',
        'cit_entrega_conforme', 'cit_ruta_edit', 'cit_edit_flete',
    })
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            try:
                match = resolve(request.path_info)
            except Resolver404:
                return self.get_response(request)
            citacion_id = self._citacion_id(request, match, match.kwargs)
            if citacion_id:
                if match.url_name == 'pla_citacion_new_jersey_p1_ingreso_sap':
                    # Ruta exclusiva NJ P1. Su sender serializa con archivo y
                    # confirma la intención durable antes del POST; process_view
                    # conserva la prohibición de operar citaciones archivadas.
                    return self.get_response(request)
                if match.url_name == 'ingreso_sbh_accion' and match.kwargs.get('accion') == 'borrador':
                    # El servicio confirma ENVIANDO antes del POST SAP y concilia
                    # los reintentos. process_view sigue bloqueando archivadas.
                    return self.get_response(request)
                if match.url_name == 'ajax_operacion_planta_reintentar_draft_sap_recepcion' and request.method == 'POST':
                    from apps.home.services import ingreso_sap_sbh
                    ci = CITACION.objects.select_related('SC_NID').filter(pk=citacion_id).first()
                    if ci and (ingreso_sap_sbh.requiere_calidad_planta(ci) or ingreso_sap_sbh.calidad_opcional(ci)):
                        # process_view bloquea archivadas. El servicio vuelve a comprobar
                        # la citación bajo lock y confirma ENVIANDO antes del POST SAP.
                        return self.get_response(request)
                if match.url_name == 'ajax_operacion_planta_autorizar_salida':
                    from apps.home.services import ingreso_sap_sbh
                    ci = CITACION.objects.select_related('SC_NID').filter(pk=citacion_id).first()
                    accion = str(request.POST.get('accion') or '').strip()
                    if (ci and ingreso_sap_sbh.aplica_cierre(ci)
                            and (accion not in ('guardar_conformidad', 'guardar_vencimiento_trasvasije') or ingreso_sap_sbh.aplica(ci))):
                        # El cierre persiste ENVIANDO y la reserva del lote antes de SAP.
                        # La vista realiza la transición local en su propio atomic.
                        return self.get_response(request)
                if self._solicitud_transferencia_sbh_fuera_de_atomic(request, match, citacion_id):
                    # El sender reserva ENVIANDO bajo su propio lock y hace POST SAP
                    # solo despues del commit. process_view sigue bloqueando archivadas.
                    return self.get_response(request)
                # Serializa las escrituras operacionales con el archivo de la misma citación.
                with transaction.atomic():
                    CITACION.objects.select_for_update().filter(pk=citacion_id).first()
                    return self.get_response(request)
        return self.get_response(request)

    @staticmethod
    def _solicitud_transferencia_sbh_fuera_de_atomic(request, match, citacion_id):
        if match.url_name == 'transferencia_sbh_documento':
            return ((match.kwargs.get('tipo') == 'solicitud'
                     and match.kwargs.get('accion') in {'crear', 'reenviar'})
                    or (match.kwargs.get('tipo') == 'final'
                        and match.kwargs.get('accion') == 'crear'))
        if (match.url_name != 'ajax_operacion_planta_registrar_resultado_calidad'
                or str(request.POST.get('resultado_calidad') or '').strip().upper() != 'APROBADO'):
            return False
        from apps.home import transferencia_sbh
        citacion = CITACION.objects.select_related('SC_NID').filter(
            pk=citacion_id, EP_NID_id=2, CI_CTIPO='RECEPCION',
        ).first()
        return transferencia_sbh.es_nuevo(citacion)

    def _citacion_id(self, request, match, view_kwargs):
        if not match or match.url_name == 'archivar_citacion_forzada':
            return None
        route = str(match.route).lstrip('/')
        pk = view_kwargs.get('pk')
        citacion_id = None
        if pk is not None and route.startswith((
            'operacion-planta/', 'pla-citacion', 'editar-citacion-',
            'update_citation/', 'sap/despacho/',
            'recepcion-servicio/citacion/', 'servicios/despacho/citacion/',
            'camiones-patio/pendientes-citacion/',
        )) or pk is not None and match.url_name in self.RUTAS_CITACION_PK:
            citacion_id = pk
        elif pk is not None and route.startswith((
            'camiones-patio/<int:pk>/', 'recepcion-servicio/camion/<int:pk>/',
        )) and request.method == 'POST':
            citacion_id = CAMION_PATIO.objects.filter(pk=pk).values_list('CI_NID_id', flat=True).first()
            if citacion_id is None:
                citacion_id = CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.filter(
                    CPA_NID_id=pk,
                ).values_list('CI_NID_id', flat=True).first()
        elif pk is not None and route.startswith('camiones-patio/no-planificado/<int:pk>/') and request.method == 'POST':
            citacion_id = CAMION_PATIO_NO_PLANIFICADO.objects.filter(pk=pk).values_list(
                'CI_NID_id', flat=True,
            ).first()
        elif view_kwargs.get('proceso_id') and match.url_name == 'planificacion_activar_new_jersey_p2':
            citacion_id = OPERACION_NEW_JERSEY_PROCESO.objects.filter(
                pk=view_kwargs['proceso_id'],
            ).values_list('CI_NID_id', flat=True).first()
        elif match.url_name == 'cit_editar_etapa_terminada' and request.method == 'POST':
            dato_ids = [
                int(clave[6:]) for clave in request.POST
                if clave.startswith('campo_') and clave[6:].isdigit()
            ]
            from apps.home.services.sap_manual import CODIGOS_MANUALES
            citacion_id = DATO_OPERACION.objects.filter(
                Q(CI_NID__CI_BARCHIVADO=True) | Q(CI_NID__EP_NID_id=2, CI_NID__SC_NID__SE_CCODIGO__in=CODIGOS_MANUALES),
                pk__in=dato_ids,
            ).values_list('CI_NID_id', flat=True).first()
        elif request.method == 'POST':
            # Rutas operativas antiguas sin PK en la URL.
            for clave in ('citacion_id', 'id_citacion', 'CI_NID'):
                valor = request.POST.get(clave)
                if valor and str(valor).isdigit():
                    citacion_id = int(valor)
                    break
        return citacion_id

    def process_view(self, request, view_func, view_args, view_kwargs):
        citacion_id = self._citacion_id(request, request.resolver_match, view_kwargs)
        from apps.home.services.sap_manual import CODIGOS_MANUALES
        if citacion_id and CITACION.objects.filter(pk=citacion_id, EP_NID_id=2,
                SC_NID__SE_CCODIGO__in=CODIGOS_MANUALES).exists():
            rutas_lectura = {'cit_listone', 'operacion_planta_citacion', 'pla_citacion_resumen'}
            if request.method != 'GET' or request.resolver_match.url_name not in rutas_lectura:
                return JsonResponse({'success': False, 'message': 'Use la operacion SAP manual.'}, status=409)
        archivada = citacion_id and CITACION.objects.filter(pk=citacion_id, CI_BARCHIVADO=True).exists()
        if archivada:
            if (request.method in ('GET', 'HEAD')
                    and request.resolver_match.url_name in {
                        'operacion_planta_citacion',
                        'ajax_operacion_planta_documentacion_despacho_terramar_guia_ver',
                        'ajax_operacion_planta_ciclo_carga_terramar_documento_ver',
                    }):
                from apps.home.views import operacion_planta_esta_terminada
                citacion = CITACION.objects.select_related('SC_NID').get(pk=citacion_id)
                if operacion_planta_esta_terminada(citacion):
                    # La vista comprueba empresa y permisos de historial.
                    return None
            return JsonResponse({
                'success': False,
                'message': 'La citación está archivada y no admite operaciones.',
            }, status=409)
        if citacion_id and request.method not in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            from apps.home.vars import CIT_TERMINADO
            citacion = CITACION.objects.select_related('SC_NID').filter(
                pk=citacion_id, CI_CESTADO=CIT_TERMINADO, CI_FFECHATERMINO__isnull=False,
            ).first()
            if citacion:
                from apps.home.views import operacion_planta_cierre_administrativo
                if operacion_planta_cierre_administrativo(citacion):
                    return JsonResponse({'success': False, 'message': 'La citación tiene cierre administrativo y solo admite consulta.'}, status=409)
        return None
