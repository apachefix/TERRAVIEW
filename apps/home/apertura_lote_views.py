import json
import logging
import re

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.home import views
from apps.home.models import CITACION, CITACION_DOCUMENTO
from apps.home.services import apertura_lote as apertura
from apps.home.services import muestreo_patio as mp
from apps.integrations.sap_b1 import sap_recepcion as technical
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient, load_config

logger = logging.getLogger(__name__)


def sin_folio_sap(valor):
    """El folio manual no se presenta en la pantalla de apertura."""
    if isinstance(valor, dict):
        return {clave: sin_folio_sap(dato) for clave, dato in valor.items()
                if clave != 'U_FolioSerna'}
    if isinstance(valor, list):
        return [sin_folio_sap(dato) for dato in valor]
    return valor


def unidad_pedido(citacion, *, incluir_linea=False):
    """Lee la misma línea del pedido que usa New Jersey, sin convertir cantidades."""
    from apps.home import sap_di_api
    config = load_config(citacion.EP_NID_id)
    detalle = views.detalle_operacional_dict(citacion)
    docentry = technical._resolve_doc_entry(citacion, technical._latest_detail(citacion))
    codigo = str(detalle.get('codigo') or '').strip()
    if not docentry or not codigo:
        return {} if incluir_linea else ''
    client = SapServiceLayerClient(config)
    try:
        client.login()
        pedido = client.get_json(f'PurchaseOrders({docentry})', 'Unidad apertura lote SBH')
        lineas = [linea for linea in pedido.get('DocumentLines', [])
                  if technical._line_item_code(linea) == codigo]
        if detalle.get('line_num') is not None:
            lineas = [linea for linea in lineas if technical._line_num(linea) == int(detalle['line_num'])]
        if len(lineas) == 1:
            linea = lineas[0]
            unidad = str(linea.get('UoMCode') or '').strip()
            if incluir_linea:
                return {'docentry': docentry, 'item_code': codigo,
                        'line_num': technical._line_num(linea), 'unidad': unidad,
                        'cantidad_original': linea.get('Quantity')}
            return unidad
        return {} if incluir_linea else ''
    finally:
        client.logout()


def datos_ventana(citacion):
    camion = mp.camion_actual(citacion)
    numero = views.resolver_numero_guia_seguimiento(citacion, camiones=[camion] if camion else [])
    if numero == 'Sin registrar' or re.search(r'[/\\]|\.(pdf|jpg|png)$', numero, re.I):
        numero = ''
    documentos = []
    if camion:
        documentos.extend({'url': reverse('camion_patio_adjunto_ver', args=[doc.pk]), 'nombre': 'Ver guía proveedor'}
                          for doc in camion.adjuntos.filter(CPA_CTIPO_DOCUMENTO='GUIA'))
    documentos.extend({'url': reverse('expediente_citacion_documento_descargar', args=[doc.pk]), 'nombre': 'Ver guía en expediente'}
                      for doc in CITACION_DOCUMENTO.objects.filter(
                          CI_NID=citacion, EP_NID_id=2, CD_CTIPO='GUIA', CD_BACTIVO=True))
    # SUI y documentos adjuntos no identifican un código Sernapesca por fila.
    return numero, documentos, ''


@require_http_methods(['GET', 'POST'])
def ventana(request, plan_id, pk):
    return _ventana(request, plan_id, pk, apertura=apertura)


@require_http_methods(['GET', 'POST'])
def ventana_new_jersey(request, plan_id, pk):
    from apps.home.services import apertura_lote_new_jersey
    return _ventana(request, plan_id, pk, apertura=apertura_lote_new_jersey,
                    new_jersey=True)


def _ventana(request, plan_id, pk, *, apertura, new_jersey=False):
    if views.Verificar_empresa(request) != 2 or not views._usuario_tiene_acceso_empresa(request.user, 2):
        return JsonResponse({'message': 'Seleccione SBH con un perfil autorizado.'}, status=403)
    citacion = get_object_or_404(
        CITACION.objects.select_related('PL_NID', 'SC_NID', 'EP_NID'),
        pk=pk, PL_NID_id=plan_id, EP_NID_id=2, PL_NID__EP_NID_id=2,
        CI_BHABILITADO=True, CI_BARCHIVADO=False)
    editable = apertura.puede_editar(request.user, citacion)
    if not editable and not (new_jersey and request.method == 'GET'
                             and apertura.puede_leer(request.user, citacion)):
        return JsonResponse({'message': 'Se requiere Asistente de Recepción en la etapa de revisión.'}, status=403)
    requerido = apertura.requisito(citacion)
    if requerido is not True:
        return JsonResponse({'message': 'Planificación debe confirmar apertura de lote requerida.'}, status=409)
    if request.GET.get('accion') == 'preview':
        return JsonResponse({'message': 'La apertura de lotes solo guarda datos en TerraView.'}, status=410)
    if request.method == 'POST' and apertura.sui_comun_aplica(citacion):
        try:
            datos = json.loads(request.body)
            if not isinstance(datos, dict):
                raise ValueError('Detalle invalido')
        except (ValueError, TypeError):
            return JsonResponse({'message': 'Detalle inválido.'}, status=400)
        if datos.get('accion') == 'confirmar_sui':
            try:
                confirmado = apertura.confirmar_sui(citacion, request.user, datos.get('sui_comun'))
                return JsonResponse({'message': 'SUI confirmado', **confirmado})
            except ValidationError as exc:
                return JsonResponse({'message': ' '.join(exc.messages)}, status=400)
            except Exception:
                logger.exception('No se pudo confirmar SUI de citacion %s', citacion.pk)
                return JsonResponse({'message': 'No se pudo guardar el SUI. Conserva el valor y vuelve a intentarlo.'}, status=503)
    try:
        # New Jersey obtiene la identidad de su operación P1 al guardar. No
        # necesita consultar el pedido SAP para capturar una apertura local.
        pedido_sap = {} if new_jersey else unidad_pedido(citacion, incluir_linea=True)
        unidad = pedido_sap.get('unidad', '') if isinstance(pedido_sap, dict) else pedido_sap
        pedido_sap = pedido_sap if isinstance(pedido_sap, dict) else {}
    except Exception:
        logger.warning('No se pudo consultar unidad SAP de citación %s', citacion.pk)
        unidad = ''
        pedido_sap = {}
    if request.method == 'POST':
        try:
            datos = json.loads(request.body)
            if datos.get('accion') == 'sap':
                return JsonResponse({'message': 'La apertura de lotes solo guarda datos en TerraView.'}, status=410)
            if datos.get('accion') != 'guardar':
                raise ValidationError('Acción inválida.')
            unidad_captura = apertura.unidad_captura(datos.get('unidad'))
            if not apertura.captura_en_mt(citacion) and not unidad_captura:
                raise ValidationError('Confirme la unidad de las cantidades de Apertura de lotes: kg o MT.')
            guardado = apertura.guardar(citacion, request.user, datos, unidad_captura, pedido_sap=pedido_sap)
            guardado = apertura.detalle_con_sui_comun(citacion, guardado)
            return JsonResponse({'message': 'Datos de lotes guardados en TerraView', 'detalle': guardado})
        except apertura.CodigosSernapescaInvalidos as exc:
            return JsonResponse({'message': '\n'.join(f['mensaje'] for f in exc.filas),
                                 'errores_sernapesca': exc.filas}, status=400)
        except apertura.CatalogoSernapescaNoDisponible as exc:
            logger.exception('No se pudo consultar catálogo Sernapesca para citación %s', citacion.pk)
            return JsonResponse({'message': str(exc)}, status=503)
        except (ValidationError, ValueError, TypeError, AttributeError) as exc:
            mensaje = ' '.join(exc.messages) if isinstance(exc, ValidationError) else 'Detalle inválido.'
            return JsonResponse({'message': mensaje}, status=400)
        except Exception:
            logger.exception('Error al guardar apertura de lotes para citación %s', citacion.pk)
            return JsonResponse({'message': 'No fue posible guardar la apertura por un problema del servidor. '
                                 'Conservamos lo ingresado en pantalla. Inténtalo nuevamente.'}, status=500)
    detalle = apertura.cargar(citacion)
    numero, documentos, sernapesca = datos_ventana(citacion)
    detalle['numero_guia'] = detalle['numero_guia'] or numero
    unidad_sin_confirmar = bool(detalle['version'] and not apertura.unidad_captura(detalle.get('unidad')))
    unidad_fija_mt = apertura.captura_en_mt(citacion)
    if unidad_fija_mt:
        detalle = apertura.detalle_para_captura(citacion, detalle)
    else:
        detalle['unidad'] = apertura.unidad_captura(detalle.get('unidad') if detalle['version'] else unidad)
    if apertura.sui_comun_aplica(citacion):
        detalle = apertura.detalle_con_sui_comun(citacion, detalle)
    item_code = views.detalle_operacional_dict(citacion).get('codigo')
    volver_url = (reverse('pla_listone', args=[citacion.PL_NID_id])
                  + f'?_empresa_id=2&tipo=RECEPCION&flujo=INGRESO_MERCADERIA&revision_citacion={citacion.pk}&revision_seccion=validacion')
    volver_texto = 'Volver a la recepción'
    if new_jersey and request.GET.get('origen') == 'asistente_cd':
        volver_url = (views._url_notificacion_asistente_cd(citacion, incluir_evento=False)
                      + '&abrir_ingreso=1&ingreso_seccion=lotes')
        volver_texto = 'Volver al ingreso de camión'
    return render(request, 'home/PLANIFICACION/apertura_lote.html', {
        'citacion': citacion, 'detalle': detalle, 'documentos': documentos,
        'volver_url': volver_url, 'volver_texto': volver_texto, 'item_code': item_code,
        'cantidad_original': pedido_sap.get('cantidad_original'),
        'unidad_sap': unidad,
        'unidad_sin_confirmar': unidad_sin_confirmar,
        'unidad_fija_mt': unidad_fija_mt,
        'sui_comun_aplica': apertura.sui_comun_aplica(citacion),
        'conservar_sui_fila': views.es_recepcion_prosesa_piso_1(citacion),
        'sui_desde_ingreso': bool(apertura.sui_ingreso(citacion)) and detalle.get('sui_comun') == apertura.sui_ingreso(citacion) if apertura.sui_comun_aplica(citacion) else False,
        'sui_comun_max_sap': apertura.SUI_COMUN_MAX_SAP,
        'new_jersey': new_jersey,
        'solo_lectura': new_jersey and not editable,
        'aviso_apertura': detalle.get('error_apertura') or (
            'Sin apertura registrada. Si este camión ya estaba en curso, solicite a Operaciones confirmar su regularización antes de contabilizar.'
            if new_jersey and not detalle['version'] else ''),
    })
