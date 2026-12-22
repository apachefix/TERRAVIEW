"""Registro provisorio SBH. Los códigos definitivos requieren confirmación SAP."""
import json
import sys
from copy import deepcopy
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.home.models import CAMPO, CITACION, DATO_OPERACION, DETALLE_SECUENCIA, ETAPA_LOG

# HANA QA CUFD (2026-12-07): DRF1/PDN1.U_SUI = 30; OBTN.U_SUI = 50.
# El SUI comun se usa en linea y lotes: el limite tecnico efectivo es 30.
SUI_COMUN_MAX_SAP = 30

CAMPO_SUI_CONFIRMADO = 'SBH_SUI_RECEPCION_CONFIRMADO'
SUI_SIN_CONFIRMAR = 'Confirma el SUI de la recepción antes de guardar los lotes'

CAMPO_CONTENEDOR_REVISION = 'SBH_CONTENEDOR_REVISION_EXPLICITO'
CAMPO_BL_REVISION = 'SBH_BL_REVISION_EXPLICITO'
CAMPO_APERTURA = 'SBH_APERTURA_LOTE'
CAMPO_RESULTADO = 'SBH_APERTURA_LOTE_RESULTADO_SAP'
INTEGRACION_PENDIENTE = (
    'Esta revisión prepara los lotes. SBH crea el borrador después de aprobar Calidad '
    'y lo actualiza en Autorizar salida. Falta confirmar la contabilización del ingreso, '
    'el campo Sernapesca, el mapeo de filas y la reserva del correlativo.'
)


class CatalogoSernapescaNoDisponible(Exception):
    pass


class CodigosSernapescaInvalidos(ValidationError):
    def __init__(self, filas):
        self.filas = filas
        super().__init__(filas[0]['mensaje'])


def validar_catalogo_sernapesca(grupos):
    from apps.home import sap_di_api

    codigos = list(dict.fromkeys(fila['sernapesca'] for grupo in grupos for fila in grupo['filas']))
    try:
        catalogo = {producto['Code']: producto for producto in sap_di_api.consultar_catalogo_sernapesca(codigos)}
    except sap_di_api.SapDiApiError as exc:
        raise CatalogoSernapescaNoDisponible('No se pudo validar el catálogo Sernapesca en SAP') from exc
    errores = []
    productos = {}
    for numero_grupo, grupo in enumerate(grupos, 1):
        nombre_grupo = grupo.get('referencia') or referencia(numero_grupo)
        for numero_fila, fila in enumerate(grupo['filas'], 1):
            codigo = fila['sernapesca']
            producto = catalogo.get(codigo)
            if producto is not None and producto['Canceled'] == 'N':
                productos[codigo] = producto['Name'] or ''
                continue
            motivo = 'no existe en SAP' if producto is None else 'está cancelado en SAP'
            errores.append({
                'grupo_id': grupo['id'], 'lote': nombre_grupo,
                'fila': numero_fila, 'campo': 'sernapesca', 'codigo': codigo,
                'fila_id': fila['id'],
                'mensaje': (f'{nombre_grupo}, fila {numero_fila}: el código de producto Sernapesca {codigo} {motivo}. '
                            'Verifica el código e inténtalo nuevamente.'),
            })
    if errores:
        raise CodigosSernapescaInvalidos(errores)
    return productos


def motivos_bloqueo():
    return [
        'Esta revisión prepara los lotes. La etapa que contabiliza el ingreso SAP está pendiente de confirmar.',
        'SBH crea el borrador tras aprobar Calidad y lo actualiza en Autorizar salida; esa actualización excluye lotes.',
        'Falta validar el campo SAP de Sernapesca por fila.',
        'Falta confirmar cómo conservar códigos y fechas distintos dentro de un grupo provisorio.',
        'Falta reservar el correlativo y conciliar resultados inciertos antes de reintentar.',
    ]


def analizar_detalle(detalle):
    """Conserva la granularidad interna, sin elegir códigos ni cardinalidad SAP."""
    grupos = []
    total = Decimal('0')
    for grupo in detalle['grupos']:
        subtotal = sum((Decimal(fila['cantidad'] or '0') for fila in grupo['filas']), Decimal('0'))
        atributos = {(fila['sernapesca'], fila['elaboracion'], fila['vencimiento']) for fila in grupo['filas']}
        grupos.append({'id': grupo['id'], 'referencia': grupo.get('referencia'),
                       'subtotal': format(subtotal, 'f'), 'filas': grupo['filas'],
                       'atributos_distintos': len(atributos),
                       'requiere_mapeo_detallado': len(atributos) > 1})
        total += subtotal
    return {'grupos': grupos, 'total': format(total, 'f'), 'unidad': detalle.get('unidad', ''),
            'mapeo_confirmado': False}


def peso_real_confirmado_kg(citacion):
    """Solo el ticket de Pesaje Salida confirmado aporta peso real, nunca la guía."""
    from apps.home import views
    from apps.integrations.sap_b1 import sap_recepcion

    if not views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida'):
        return None
    return sap_recepcion.get_exit_weight_from_citation(citacion)


def ajuste_pesaje(detalle, peso_real_kg=None):
    """Calcula desde cantidades originales; solo modifica el último lote en memoria."""
    filas = [fila for grupo in detalle.get('grupos', []) for fila in grupo.get('filas', [])]
    cantidades = {fila['id']: Decimal(str(fila['cantidad'] or '0')) for fila in filas}
    declarado = sum(cantidades.values(), Decimal('0'))
    unidad = str(detalle.get('unidad') or '').strip().upper()
    if peso_real_kg is None:
        return {'pendiente': True, 'total_declarado': format(declarado, 'f'),
                'total_real': None, 'diferencia': None,
                'cantidades': {clave: format(valor, 'f') for clave, valor in cantidades.items()},
                'ultimo_ajustado': None, 'unidad': unidad}
    peso = Decimal(str(peso_real_kg))
    if not peso.is_finite() or peso <= 0:
        raise ValidationError('El peso neto real confirmado debe ser positivo.')
    if unidad in {'MT', 'TM', 'TON', 'TONELADAS METRICAS', 'TONELADAS MÉTRICAS'}:
        real = peso / Decimal('1000')
    elif unidad in {'KG', 'KGM', 'KILOGRAMOS'}:
        real = peso
    else:
        raise ValidationError('No se conoce la conversión del peso real a la unidad del pedido SAP: ' + unidad)
    if real != real.quantize(Decimal('0.000001')):
        raise ValidationError('El peso real excede seis decimales en la unidad del pedido SAP.')
    if not filas:
        raise ValidationError('Debe guardar al menos un lote antes de ajustar el pesaje.')
    diferencia = real - declarado
    ultimo = filas[-1]['id']
    cantidades[ultimo] += diferencia
    if cantidades[ultimo] <= 0:
        raise ValidationError('El ajuste de pesaje deja el último lote en cero o negativo.')
    return {'pendiente': False, 'total_declarado': format(declarado, 'f'),
            'total_real': format(real, 'f'), 'diferencia': format(diferencia, 'f'),
            'cantidades': {clave: format(valor, 'f') for clave, valor in cantidades.items()},
            'ultimo_ajustado': format(cantidades[ultimo], 'f'), 'unidad': unidad}


def validar_asignaciones(detalle, asignaciones, cantidad_linea, cantidades_por_fila=None):
    """Valida conservación decimal de un mapeo explícito, sin enviar a SAP.

    En el modelo estándar, un código de lote tiene atributos escalares. Un
    eventual contrato con detalle adicional deberá validar su propio mapeo.
    """
    filas = {fila['id']: fila for grupo in detalle['grupos'] for fila in grupo['filas']}
    cantidades = {clave: Decimal('0') for clave in filas}
    atributos = {}
    for asignacion in asignaciones:
        fila = filas.get(asignacion.get('fila_id'))
        codigo = asignacion.get('batch_number')
        try:
            cantidad = Decimal(str(asignacion.get('cantidad')))
        except InvalidOperation:
            raise ValidationError('La cantidad asignada debe ser decimal.')
        if not fila or not codigo or not cantidad.is_finite() or cantidad <= 0:
            raise ValidationError('La asignación debe identificar fila, lote y cantidad positiva.')
        atributo = (fila['sernapesca'], fila['elaboracion'], fila['vencimiento'])
        if codigo in atributos and atributos[codigo] != atributo:
            raise ValidationError('Un lote estándar no conserva varios códigos o fechas distintos sin un detalle adicional validado.')
        atributos[codigo] = atributo
        cantidades[fila['id']] += cantidad
    if any(cantidades[clave] != Decimal(str((cantidades_por_fila or {}).get(clave, fila['cantidad'])))
           for clave, fila in filas.items()):
        raise ValidationError('Las asignaciones deben conservar la cantidad de cada fila.')
    total = sum(cantidades.values(), Decimal('0'))
    if total != Decimal(str(cantidad_linea)):
        raise ValidationError('La suma asignada a lotes debe coincidir con la cantidad de la línea SAP.')
    return total


def aplica(citacion):
    from apps.home import views
    return bool(
        getattr(citacion, 'EP_NID_id', None) == 2 and getattr(citacion, 'PL_NID_id', None)
        and not str(getattr(citacion.SC_NID, 'SE_CCODIGO', '') or '').startswith('RECEPCION_NEW_JERSEY_')
        and citacion.PL_NID.EP_NID_id == 2
        and citacion.PL_NID.PL_CTIPOCUPO == 'RECEPCION'
        and citacion.CI_CTIPO == 'RECEPCION'
        and views.queryset_secuencias_recepcion_sbh_por_flujo(
            2, 'INGRESO_MERCADERIA').filter(pk=citacion.SC_NID_id).exists()
    )


def captura_en_mt(citacion):
    from apps.home.views import es_flujo_recepcion_estanque_sbh, es_recepcion_prosesa_piso_1
    return es_flujo_recepcion_estanque_sbh(citacion) or es_recepcion_prosesa_piso_1(citacion)



def sui_comun_aplica(citacion, *, servicio=None):
    from apps.home.views import es_recepcion_prosesa_piso_1
    servicio = servicio or sys.modules[__name__]
    return servicio.captura_en_mt(citacion) or es_recepcion_prosesa_piso_1(citacion)


def sui_ingreso(citacion, *, servicio=None):
    servicio = servicio or sys.modules[__name__]
    if not sui_comun_aplica(citacion, servicio=servicio):
        return ''
    from apps.home.services.muestreo_patio import camion_actual
    camion = camion_actual(citacion)
    return str(getattr(camion, 'CPA_CSUI', '') or '').strip()


def validar_sui(valor):
    if not isinstance(valor, str):
        raise ValidationError('El SUI de la recepción debe enviarse como texto.')
    valor = valor.strip()
    if not valor:
        raise ValidationError('Ingrese el SUI de la recepción.')
    if len(valor) > SUI_COMUN_MAX_SAP:
        raise ValidationError(f'El SUI de la recepción supera el límite técnico SAP de {SUI_COMUN_MAX_SAP} caracteres. No se guardó ni se truncó.')
    return valor


def estado_sui(citacion, *, servicio=None):
    servicio = servicio or sys.modules[__name__]
    if not sui_comun_aplica(citacion, servicio=servicio):
        return {'sui_comun': '', 'sui_confirmado': False}
    dato = DATO_OPERACION.objects.filter(
        CI_NID=citacion, EP_NID_id=2, CAMP_NID__CA_CCODIGO=CAMPO_SUI_CONFIRMADO,
    ).order_by('-pk').first()
    if dato:
        metadata = json.loads(dato.DO_CVALOR)
        if metadata.get('confirmado') is True:
            return {'sui_comun': validar_sui(metadata.get('sui')), 'sui_confirmado': True}
    return {'sui_comun': servicio.sui_ingreso(citacion), 'sui_confirmado': False}


@transaction.atomic
def confirmar_sui(citacion, usuario, valor, *, servicio=None):
    servicio = servicio or sys.modules[__name__]
    citacion = CITACION.objects.select_for_update(of=('self',)).select_related('PL_NID', 'SC_NID').get(pk=citacion.pk)
    if not sui_comun_aplica(citacion, servicio=servicio) or not servicio.puede_editar(usuario, citacion):
        raise ValidationError('La etapa o los permisos cambiaron. Vuelva a abrir la revisión.')
    if servicio.requisito(citacion) is not True:
        raise ValidationError('Planificación debe confirmar apertura de lote requerida.')
    valor = validar_sui(valor)
    estado = estado_sui(citacion, servicio=servicio)
    if estado['sui_confirmado']:
        if valor != estado['sui_comun']:
            raise ValidationError('El SUI de la recepción ya está confirmado y no puede modificarse.')
        return estado
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID_id=2, CA_CCODIGO=CAMPO_SUI_CONFIRMADO,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'SUI confirmado de la recepcion',
                  'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False},
    )
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, CAMP_NID=campo,
        defaults={'EP_NID_id': 2, 'SC_NID': citacion.SC_NID, 'ET_NID': citacion.ETAPA_ACTUAL,
                  'US_NID': usuario, 'DO_CVALOR': json.dumps({
                      'sui': valor, 'confirmado': True, 'usuario_id': usuario.pk,
                      'fecha_iso': timezone.now().isoformat(),
                  }, ensure_ascii=False), 'DO_FFECHAREGISTRO': timezone.now()},
    )
    return {'sui_comun': valor, 'sui_confirmado': True}


def sui_recepcion(citacion, detalle=None):
    return estado_sui(citacion)['sui_comun']


def detalle_con_sui_comun(citacion, detalle, *, obligatorio=False, servicio=None):
    servicio = servicio or sys.modules[__name__]
    if not sui_comun_aplica(citacion, servicio=servicio):
        return deepcopy(detalle)
    if not isinstance(detalle, dict):
        raise ValidationError('Detalle de lotes invalido.')
    estado = estado_sui(citacion, servicio=servicio)
    if obligatorio and not estado['sui_confirmado']:
        raise ValidationError(SUI_SIN_CONFIRMAR)
    from apps.home.views import es_recepcion_prosesa_piso_1
    conservar_filas = es_recepcion_prosesa_piso_1(citacion)
    copia = deepcopy(detalle)
    copia.update(estado)
    for grupo in copia.get('grupos') or []:
        if isinstance(grupo, dict):
            for fila in grupo.get('filas') or []:
                if isinstance(fila, dict):
                    if not conservar_filas or not str(fila.get('sui_reporte') or '').strip():
                        fila['sui_reporte'] = estado['sui_comun'] if estado['sui_confirmado'] else ''
    return copia


def detalle_para_captura(citacion, detalle, *, servicio=None):
    servicio = servicio or sys.modules[__name__]
    detalle = deepcopy(detalle)
    if not servicio.captura_en_mt(citacion):
        return detalle
    unidad = unidad_captura(detalle.get('unidad'))
    if detalle.get('version') and not unidad:
        detalle['unidad'] = ''
        return detalle
    if unidad == 'KG':
        for grupo in detalle['grupos']:
            for fila in grupo['filas']:
                fila['cantidad'] = format(Decimal(str(fila['cantidad']).replace(',', '.')) / Decimal('1000'), 'f')
    detalle['unidad'] = 'MT'
    return detalle


def puede_editar(usuario, citacion):
    from apps.home import views
    if not (
        aplica(citacion) and usuario.is_active
        and views.usuario_es_asistente_recepcion(usuario)
        and views._usuario_tiene_acceso_empresa(usuario, 2)
        and citacion.CI_BHABILITADO and not citacion.CI_BARCHIVADO
        and citacion.CI_CESTADO != 'TERMINADO'
    ):
        return False
    if DETALLE_SECUENCIA.objects.filter(
        EP_NID_id=2, SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL,
        SE_NPASO=2, SE_BHABILITADO=True).exists() and ETAPA_LOG.objects.filter(
        EP_NID_id=2, CI_NID=citacion, SC_NID=citacion.SC_NID,
        ET_NID=citacion.ETAPA_ACTUAL, EL_FFECHAFIN=None).exists():
        return True
    # Recuperación en cierre: solo Estanque SBH, con el borrador verificado y
    # antes de que se haya preparado/enviado un intento de ingreso definitivo.
    from apps.home.services import ingreso_sap_sbh
    from apps.home.models import INGRESO_SAP_SBH
    if (not ingreso_sap_sbh.aplica(citacion) or citacion.CI_FFECHATERMINO
            or views.obtener_paso_activo_operacion(citacion)[0] != views.PASO_AUTORIZAR_SALIDA):
        return False
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion, estado='NUEVO', docentry__isnull=True).first()
    if not registro or registro.payload or registro.preparacion.get('borrador_estado') != 'CONFIRMADO':
        return False
    return bool(registro.preparacion.get('borrador_docentry'))


def requisito(citacion, detalle=None, *, solo_planificacion=False):
    from apps.home import views, sap_di_api
    detalle = detalle if detalle is not None else views.detalle_operacional_dict(citacion)
    heredado = detalle.get('requiere_apertura_lote')
    if heredado is True or heredado is False:
        return heredado
    if solo_planificacion:
        return None
    try:
        regla_sap = sap_di_api.consultar_apertura_lote_resumen_sbh(
            detalle.get('docentry') or detalle.get('sap_opor_id'),
            detalle.get('codigo'), detalle.get('line_num'), detalle.get('pedido'))
        return regla_sap
    except Exception:
        return None


def usa_bl_explicito_revision(citacion, detalle=None):
    return (
        citacion.EP_NID_id == 2
        and citacion.CI_CTIPO == 'RECEPCION'
        and requisito(citacion, detalle) is True
    )


def lote_contenedor_explicito_revision(citacion):
    if citacion.EP_NID_id != 2 or citacion.CI_CTIPO != 'RECEPCION':
        return None
    dato = DATO_OPERACION.objects.filter(
        CI_NID=citacion, EP_NID_id=2,
        CAMP_NID__CA_CCODIGO=CAMPO_CONTENEDOR_REVISION,
    ).order_by('-pk').first()
    if dato:
        try:
            return str(json.loads(dato.DO_CVALOR)['lote_contenedor']).strip()
        except (ValueError, TypeError, KeyError):
            return ''
    return None


def unidad_captura(unidad):
    from apps.integrations.sap_b1.sap_recepcion import convertir_peso_guia_kg_a_unidad_linea_sap
    _, factor = convertir_peso_guia_kg_a_unidad_linea_sap(1, unidad)
    return {Decimal('1'): 'KG', Decimal('0.001'): 'MT'}.get(factor, '')


def cantidades_en_unidad_sap(filas, unidad_guardada, unidad_sap):
    from apps.integrations.sap_b1.sap_recepcion import convertir_peso_guia_kg_a_unidad_linea_sap
    if not unidad_guardada:
        raise ValueError('Falta confirmar la unidad de las cantidades guardadas en Apertura de lotes (kg o MT).')
    _, origen = convertir_peso_guia_kg_a_unidad_linea_sap(1, unidad_guardada)
    _, destino = convertir_peso_guia_kg_a_unidad_linea_sap(1, unidad_sap)
    if origen is None or destino is None:
        raise ValueError('La unidad de Apertura de lotes y la del pedido SAP deben ser kg o MT.')
    cantidades = [Decimal(f['cantidad']) * destino / origen for f in filas]
    if any(cantidad != cantidad.quantize(Decimal('0.000001')) for cantidad in cantidades):
        raise ValueError('Una cantidad de Apertura supera seis decimales al convertirla a la unidad SAP.')
    return cantidades


def cargar(citacion):
    registro = DATO_OPERACION.objects.filter(
        EP_NID_id=2, CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_APERTURA
    ).order_by('-id').first()
    if registro:
        return json.loads(registro.DO_CVALOR)
    return {'version': 0, 'numero_guia': '', 'unidad': '', 'grupos': []}


def resultados(citacion):
    registro = DATO_OPERACION.objects.filter(
        EP_NID_id=2, CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_RESULTADO
    ).order_by('-id').first()
    return depurar(json.loads(registro.DO_CVALOR)) if registro else []


def depurar(valor):
    """El historial nunca conserva cabeceras de autenticación ni secretos."""
    if isinstance(valor, dict):
        return {clave: depurar(dato) for clave, dato in valor.items()
                if not re.search(r'password|passwd|pwd|secret|token|cookie|authorization|session|credential|username|user_name|api.?key', str(clave), re.I)}
    if isinstance(valor, list):
        return [depurar(dato) for dato in valor]
    if isinstance(valor, str):
        valor = re.sub(r'(?i)Bearer\s+[^\s,;"\']+', '[oculto]', valor)
        return re.sub(
            r'''(?i)(["']?(?:password|passwd|pwd|token|B1SESSION|cookie|authorization|username)["']?\s*[=:]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)''',
            r'\1[oculto]', valor)
    return valor


@transaction.atomic
def registrar_resultado(citacion, usuario, *, intento_id, estado, payload, respuesta, confirmaciones=None,
                        tipo_documento='PurchaseDeliveryNotes'):
    """Entrada interna para el futuro emisor. Una vista previa nunca llama aquí.

    Cada confirmación identifica grupo, filas y códigos explícitamente, sin
    presuponer cuántos códigos produce una fila o un grupo.
    """
    citacion = CITACION.objects.select_for_update().get(pk=citacion.pk, EP_NID_id=2)
    if not aplica(citacion):
        raise ValidationError('El resultado corresponde a una recepción SBH de mercadería.')
    intento_id = str(uuid.UUID(str(intento_id)))
    historial = resultados(citacion)
    if any(intento['id'] == intento_id for intento in historial):
        return historial
    if estado not in {'confirmado', 'preparado', 'rechazado', 'no_confirmado'}:
        raise ValidationError('Estado de respuesta SAP inválido.')
    docentry = respuesta.get('DocEntry') if isinstance(respuesta, dict) else None
    confirmaciones = confirmaciones or []
    if estado == 'confirmado' and not docentry:
        raise ValidationError('SAP debe confirmar DocEntry.')
    if estado == 'confirmado' and tipo_documento != 'PurchaseDeliveryNotes':
        raise ValidationError('El DocEntry de un borrador no confirma la creación de lotes ni el ingreso.')
    if estado == 'preparado' and (tipo_documento != 'Drafts' or not docentry):
        raise ValidationError('La preparación debe identificar el borrador SAP.')
    if confirmaciones and estado != 'confirmado':
        raise ValidationError('Una respuesta sin confirmar conserva sus lotes pendientes.')
    detalle = cargar(citacion)
    grupos = {grupo['id']: grupo for grupo in detalle['grupos']}
    for confirmacion in confirmaciones:
        grupo = grupos.get(confirmacion['grupo_id'])
        filas = set(confirmacion['fila_ids'])
        if not grupo or not filas or not filas.issubset({fila['id'] for fila in grupo['filas']}) or not confirmacion['codigos']:
            raise ValidationError('La confirmación debe identificar filas y códigos del detalle guardado.')
    historial.append(depurar({
        'id': intento_id, 'fecha': timezone.now().isoformat(), 'estado': estado,
        'payload': payload, 'respuesta': respuesta, 'docentry': docentry if estado in {'confirmado', 'preparado'} else None,
        'tipo_documento': tipo_documento,
        'confirmaciones': confirmaciones, 'version_detalle': detalle['version'],
    }))
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID_id=2, CA_CCODIGO=CAMPO_RESULTADO,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'Resultado SAP apertura de lote',
                  'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False})
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, SC_NID=citacion.SC_NID, CAMP_NID=campo,
        defaults={'EP_NID_id': 2, 'ET_NID': citacion.ETAPA_ACTUAL, 'US_NID': usuario,
                  'DO_CVALOR': json.dumps(historial, ensure_ascii=False), 'DO_FFECHAREGISTRO': timezone.now()})
    return historial


def resumen(citacion):
    detalle = cargar(citacion)
    return {'estado': 'Datos de lotes guardados en TerraView' if detalle['version'] else 'Sin registrar',
            'grupos': len(detalle['grupos'])}



def construir_payload(citacion, detalle):
    """Generador único para preview y futuro envío, bloqueado hasta completar contrato."""
    from apps.home import views
    from apps.integrations.sap_b1 import sap_recepcion as technical
    operacional = views.detalle_operacional_dict(citacion)
    pendientes = motivos_bloqueo()
    draft = technical.get_goods_receipt_draft_guide_status(citacion)
    linea = {}
    if operacional.get('codigo'):
        linea['ItemCode'] = operacional['codigo']
    else:
        pendientes.append('Artículo SAP de planificación')
    docentry = operacional.get('docentry') or operacional.get('sap_opor_id')
    if str(docentry or '').isdigit():
        linea.update(BaseType=22, BaseEntry=int(docentry))
    else:
        pendientes.append('DocEntry del pedido SAP')
    pendientes.append('Cabecera y destino del documento de ingreso SAP')
    identidad = detalle.get('pedido_sap') or {}
    identidad_valida = (str(identidad.get('docentry')) == str(docentry)
                        and identidad.get('item_code') == operacional.get('codigo'))
    if identidad_valida and identidad.get('line_num') is not None:
        linea['BaseLine'] = int(identidad['line_num'])
    elif operacional.get('line_num') is not None:
        linea['BaseLine'] = int(operacional['line_num'])
    else:
        pendientes.append('Línea del pedido SAP confirmada')
    if detalle.get('unidad'):
        linea['UoMCode'] = detalle['unidad']
    else:
        pendientes.append('Unidad del pedido SAP confirmada')
    try:
        validar(detalle, para_sap=True)
    except ValidationError as exc:
        pendientes.extend(exc.messages)
    # El total de la línea se obtiene de las filas, sin usar el peso de la guía.
    cantidades = [fila['cantidad'] for grupo in detalle['grupos'] for fila in grupo['filas']]
    if cantidades and all(cantidades):
        linea['Quantity'] = technical._json_safe(sum((Decimal(cantidad) for cantidad in cantidades), Decimal('0')))
    payload = {'DocType': 'dDocument_Items', 'DocumentLines': [linea]}
    if draft.get('sent') and draft.get('docentry'):
        metodo, endpoint = 'PATCH', f"/Drafts({int(draft['docentry'])})"
        original = draft.get('request_json') or {}
        candidatas = [fila for fila in original.get('DocumentLines', [])
                      if fila.get('ItemCode') == linea.get('ItemCode')
                      and fila.get('BaseEntry') == linea.get('BaseEntry')
                      and 'BaseLine' in linea and fila.get('BaseLine') == linea['BaseLine']]
        if len(candidatas) == 1 and candidatas[0].get('LineNum') is not None:
            linea['LineNum'] = candidatas[0]['LineNum']
            if candidatas[0].get('WarehouseCode'):
                linea['WarehouseCode'] = candidatas[0]['WarehouseCode']
        else:
            pendientes.append('Línea exacta del borrador SAP que se actualizaría')
        for campo in ('CardCode', 'DocDate', 'DocDueDate', 'TaxDate', 'Series', 'FolioPrefixString', 'FolioNumber'):
            if original.get(campo) is not None:
                payload[campo] = original[campo]
    else:
        metodo, endpoint = 'POST', '/Drafts'
        payload['DocObjectCode'] = technical._draft_object_code()
    return {'method': metodo, 'endpoint': endpoint,
            'payload': payload,
            'ready_for_post': False, 'titulo': 'Previsualización parcial · no apta para envío',
            'pendientes': pendientes, 'version_detalle': detalle['version'],
            'detalle_provisorio': detalle['grupos'], 'analisis': analizar_detalle(detalle),
            'etapa_destino': 'Borrador tras aprobación de Calidad / actualización en Autorizar salida',
            'preparacion_posterior': True}


def referencia(numero):
    letras = ''
    while numero:
        numero, resto = divmod(numero - 1, 26)
        letras = chr(65 + resto) + letras
    return 'Lote ' + letras


def validar(datos, para_sap=False, requiere_serna=True):
    """Valida todas las filas antes de guardar; conserva el orden y las cantidades originales."""
    if not isinstance(datos, dict) or not isinstance(datos.get('grupos'), list):
        raise ValidationError('Detalle de lotes inválido.')
    guia = str(datos.get('numero_guia') or '').strip()
    if not guia or len(guia) > 128 or re.search(r'[/\\]|\.(pdf|jpg|png)$', guia, re.I):
        raise ValidationError('Número de guía proveedor: informe un número válido.')
    if not datos['grupos']:
        raise ValidationError('Agregue al menos un lote.')
    grupos = []
    identificadores = set()
    for numero_grupo, grupo in enumerate(datos['grupos'], 1):
        nombre_grupo = str(grupo.get('referencia') or referencia(numero_grupo)) if isinstance(grupo, dict) else referencia(numero_grupo)
        if not isinstance(grupo, dict) or not isinstance(grupo.get('filas'), list):
            raise ValidationError(f'{nombre_grupo}: detalle inválido.')
        try:
            grupo_id = str(uuid.UUID(str(grupo.get('id'))))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValidationError(f'{nombre_grupo}: identificador inválido.') from exc
        if grupo_id in identificadores:
            raise ValidationError(f'{nombre_grupo}: identificador repetido.')
        identificadores.add(grupo_id)
        if not grupo['filas']:
            raise ValidationError(f'{nombre_grupo}, fila 1: agregue una fila de lote.')
        filas = []
        for numero_fila, fila in enumerate(grupo['filas'], 1):
            etiqueta = f'{nombre_grupo}, fila {numero_fila}'
            if not isinstance(fila, dict):
                raise ValidationError(f'{etiqueta}: detalle inválido.')
            try:
                fila_id = str(uuid.UUID(str(fila.get('id'))))
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValidationError(f'{etiqueta}: identificador inválido.') from exc
            if fila_id in identificadores:
                raise ValidationError(f'{etiqueta}: identificador repetido.')
            identificadores.add(fila_id)
            sui_reporte = str(fila.get('sui_reporte') or '').strip()
            codigo_ingresado = fila.get('sernapesca')
            codigo = codigo_ingresado.strip() if isinstance(codigo_ingresado, str) else ''
            if not sui_reporte or len(sui_reporte) > 50:
                raise ValidationError(f'{etiqueta}: N.º SUI o N.º de reporte Sernapesca obligatorio (máximo 50 caracteres).')
            if not codigo or len(codigo) > 10:
                raise ValidationError(f'{etiqueta}: Producto Sernapesca (código) obligatorio (máximo 10 caracteres).')
            cantidad = str(fila.get('cantidad') if fila.get('cantidad') is not None else '').strip().replace(',', '.')
            if not re.fullmatch(r'\d+(?:\.\d{1,6})?', cantidad):
                raise ValidationError(f'{etiqueta}: Cantidad por lote debe ser positiva y tener hasta seis decimales.')
            try:
                decimal = Decimal(cantidad)
                if (not decimal.is_finite() or decimal <= 0 or decimal >= Decimal('1000000000000')
                        or decimal.as_tuple().exponent < -6):
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                raise ValidationError(f'{etiqueta}: Cantidad por lote debe ser positiva y tener hasta seis decimales.')
            fechas = {}
            for campo, titulo in (('elaboracion', 'Fecha de elaboración'), ('vencimiento', 'Fecha de vencimiento')):
                valor = str(fila.get(campo) or '').strip()
                if not valor:
                    raise ValidationError(f'{etiqueta}: {titulo} obligatoria.')
                try:
                    fechas[campo] = date.fromisoformat(valor).isoformat()
                except ValueError as exc:
                    raise ValidationError(f'{etiqueta}: {titulo} inválida.') from exc
            if fechas['vencimiento'] < fechas['elaboracion']:
                raise ValidationError(f'{etiqueta}: Fecha de vencimiento anterior a Fecha de elaboración.')
            filas.append({'id': fila_id, 'sui_reporte': sui_reporte,
                          'sernapesca': codigo, 'cantidad': format(decimal, 'f'), **fechas})
        grupos.append({'id': grupo_id, 'filas': filas})
    return {'numero_guia': guia, 'grupos': grupos}



@transaction.atomic
def guardar(citacion, usuario, datos, unidad=None, *, pedido_sap=None):
    citacion = CITACION.objects.select_for_update().select_related('PL_NID', 'SC_NID').get(pk=citacion.pk)
    if not puede_editar(usuario, citacion):
        raise ValidationError('La etapa o los permisos cambiaron. Vuelva a abrir la revisión.')
    if requisito(citacion) is not True:
        raise ValidationError('Planificación debe confirmar apertura de lote requerida.')
    if sui_comun_aplica(citacion) and not estado_sui(citacion)['sui_confirmado']:
        raise ValidationError(SUI_SIN_CONFIRMAR)
    anterior = cargar(citacion)
    if captura_en_mt(citacion):
        if any(str(valor or '').strip() and unidad_captura(valor) != 'MT'
               for valor in (unidad, datos.get('unidad'))):
            raise ValidationError('Esta recepcion captura las cantidades de Apertura de lotes solo en MT.')
        if anterior['version'] and not unidad_captura(anterior.get('unidad')):
            raise ValidationError('Las cantidades historicas no tienen unidad confirmada. Verifique su unidad de origen antes de guardar.')
        anterior = detalle_para_captura(citacion, anterior)
        unidad = 'MT'
    else:
        unidad = unidad or anterior.get('unidad', '')
    if datos.get('version') != anterior['version']:
        raise ValidationError('El detalle fue actualizado en otra ventana. Recargue antes de guardar.')
    datos = detalle_con_sui_comun(citacion, datos, obligatorio=True)
    limpio = validar(datos)
    if sui_comun_aplica(citacion):
        limpio['sui_comun'] = datos['sui_comun']
    antiguos = {g['id']: g for g in anterior['grupos']}
    nuevos = {g['id']: g for g in limpio['grupos']}
    for intento in resultados(citacion):
        for confirmacion in intento['confirmaciones']:
            grupo_id = confirmacion['grupo_id']
            previas = {fila['id']: fila for fila in antiguos[grupo_id]['filas']}
            actuales = {fila['id']: fila for fila in nuevos.get(grupo_id, {}).get('filas', [])}
            if any(actuales.get(fila_id) != previas[fila_id] for fila_id in confirmacion['fila_ids']):
                raise ValidationError('Las filas confirmadas en SAP conservan su detalle.')
            if limpio['numero_guia'] != anterior['numero_guia'] or unidad != anterior['unidad']:
                raise ValidationError('La guía y la unidad de las filas confirmadas deben conservarse.')
    # Las confirmaciones son propiedad del servidor y nunca se aceptan del cliente.
    confirmados = {k: g for k, g in antiguos.items() if g.get('lotes_sap')}
    if confirmados and (limpio['numero_guia'] != anterior['numero_guia'] or unidad != anterior['unidad']):
        raise ValidationError('La guía y la unidad de los lotes confirmados deben conservarse.')
    for clave, grupo in confirmados.items():
        if clave not in nuevos or nuevos[clave]['filas'] != grupo['filas']:
            raise ValidationError('Un lote confirmado en SAP conserva su detalle.')
    siguiente = anterior.get('siguiente_referencia', len(antiguos) + 1)
    for grupo in limpio['grupos']:
        previo = antiguos.get(grupo['id'])
        if previo:
            grupo['referencia'] = previo['referencia']
            grupo['lotes_sap'] = previo.get('lotes_sap', [])
        else:
            grupo.update(referencia=referencia(siguiente), lotes_sap=[])
            siguiente += 1
    productos = validar_catalogo_sernapesca(limpio['grupos'])
    limpio.update(version=anterior['version'] + 1, unidad=unidad, productos_sernapesca=productos,
                  pedido_sap=pedido_sap or anterior.get('pedido_sap', {}),
                  siguiente_referencia=siguiente, actualizado=timezone.now().isoformat())
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID_id=2, CA_CCODIGO=CAMPO_APERTURA,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'Apertura de lote',
                  'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False})
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, SC_NID=citacion.SC_NID, CAMP_NID=campo,
        defaults={'EP_NID_id': 2, 'ET_NID': citacion.ETAPA_ACTUAL, 'US_NID': usuario,
                  'DO_CVALOR': json.dumps(limpio, ensure_ascii=False), 'DO_FFECHAREGISTRO': timezone.now()})
    return limpio
