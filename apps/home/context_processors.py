##########################################################################
#####################  CONTEXTO GLOBAL EMPRESA ACTIVA  ###################
##########################################################################

from .models import USERS_EMPRESA

EMPRESA_ACTIVA_PARAM = '_empresa_id'


def obtener_empresa_request_id(request):
    empresa_id = request.GET.get(EMPRESA_ACTIVA_PARAM) or request.POST.get(EMPRESA_ACTIVA_PARAM)

    if empresa_id and str(empresa_id).isdigit():
        return int(empresa_id)

    return None


def empresa_context(request):
    """
    Context processor para dejar disponible la empresa activa
    en todos los templates del sistema.

    Variables disponibles en templates:
    - empresa_activa
    - empresas_usuario
    - total_empresas_usuario
    """

    empresa_activa = None
    empresas_usuario = []
    total_empresas_usuario = 0
    operacion_planta_indicador_visible = False
    operaciones_terminadas_visible = False
    operacion_planta_tiene_pendiente = False
    operacion_planta_indicador_disponible = False
    mantencion_servicio_sbh = False
    servicio_sbh = False

    try:
        if request.user.is_authenticated:
            empresas_usuario = USERS_EMPRESA.objects.filter(
                US_NID=request.user
            ).select_related('EP_NID').order_by('EP_NID_id')
            empresas_usuario_lista = list(empresas_usuario)
            empresas_por_id = {
                int(relacion.EP_NID_id): relacion.EP_NID
                for relacion in empresas_usuario_lista
            }
            total_empresas_usuario = len(empresas_usuario_lista)
            empresa_request_id = obtener_empresa_request_id(request)

            empresa_sesion_id = request.session.get('empresa_id')
            try:
                empresa_sesion_id = int(empresa_sesion_id)
            except (TypeError, ValueError):
                empresa_sesion_id = None

            if empresa_request_id is not None:
                if empresa_request_id in empresas_por_id:
                    empresa_activa = empresas_por_id[empresa_request_id]
                    if request.session.get('empresa_id') != empresa_request_id:
                        request.session['empresa_id'] = empresa_request_id
                else:
                    # El parametro explicito no autorizado invalida cualquier
                    # contexto residual. Con una sola asignacion, normalizamos
                    # inmediatamente a esa empresa permitida.
                    request.session.pop('empresa_id', None)
                    if total_empresas_usuario == 1:
                        empresa_activa = empresas_usuario_lista[0].EP_NID
                        request.session['empresa_id'] = int(empresa_activa.id)
            elif empresa_sesion_id in empresas_por_id:
                empresa_activa = empresas_por_id[empresa_sesion_id]
                if request.session.get('empresa_id') != empresa_sesion_id:
                    request.session['empresa_id'] = empresa_sesion_id
            else:
                request.session.pop('empresa_id', None)
                if total_empresas_usuario == 1:
                    empresa_activa = empresas_usuario_lista[0].EP_NID
                    request.session['empresa_id'] = int(empresa_activa.id)

            if empresa_activa:
                # Import local para evitar acoplar la carga inicial de views con
                # el registro de context processors.
                from .views import (
                    construir_contexto_permisos_operacion_planta,
                    usuario_puede_consultar_operaciones_terminadas,
                    usuario_puede_ver_operacion_planta,
                    usuario_tiene_acciones_operacion_planta,
                )

                permisos_operacion = construir_contexto_permisos_operacion_planta(
                    request.user, empresa_activa.id,
                )
                mantencion_servicio_sbh = permisos_operacion.get('es_mantencion_servicio_sbh', False)
                servicio_sbh = permisos_operacion.get('es_servicio_sbh', False)
                operacion_planta_indicador_visible = (
                    usuario_puede_ver_operacion_planta(
                        request.user, empresa_activa.id, permisos_operacion,
                    )
                )
                operaciones_terminadas_visible = (
                    usuario_puede_consultar_operaciones_terminadas(
                        request.user, empresa_activa.id, permisos_operacion,
                    )
                )
                if operacion_planta_indicador_visible:
                    operacion_planta_tiene_pendiente = (
                        usuario_tiene_acciones_operacion_planta(
                            request.user,
                            empresa_activa.id,
                            permisos_contexto=permisos_operacion,
                            acceso_verificado=True,
                        )
                    )
                operacion_planta_indicador_disponible = True

    except Exception as e:
        print(f'Error empresa_context: {str(e)}')

    return {
        'empresa_activa': empresa_activa,
        'empresas_usuario': empresas_usuario,
        'total_empresas_usuario': total_empresas_usuario,
        'operacion_planta_indicador_visible': operacion_planta_indicador_visible,
        'operaciones_terminadas_visible': operaciones_terminadas_visible,
        'operacion_planta_tiene_pendiente': operacion_planta_tiene_pendiente,
        'operacion_planta_indicador_disponible': operacion_planta_indicador_disponible,
        'mantencion_servicio_sbh': mantencion_servicio_sbh,
        'servicio_sbh': servicio_sbh,
    }
