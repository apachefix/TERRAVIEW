"""Ingreso definitivo de Estanque SBH y Trasvasije sin apertura; saga persistente."""
import uuid
import hashlib
import json
from copy import deepcopy
from decimal import Decimal
from decimal import InvalidOperation

from django.db import connection, transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from requests import HTTPError
from apps.home.models import CITACION, EMPRESA, INGRESO_SAP_SBH, RESULTADO_CALIDAD_OPERACION, CAMION_PATIO
from apps.home.services import apertura_lote as apertura
from apps.home.services import apertura_lote_nomenclatura as nombres
from apps.home.services import sbh_transporte
from apps.home.services.sbh_ruta_calidad import calidad_opcional
from apps.home.services.apertura_lote_sap import codigos_hana, codigos_terraview
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.integrations.sap_b1 import recepcion_valorizacion as valorizacion
from apps.integrations.sap_b1 import recepcion_borrador_sbh as borrador_sbh
from apps.integrations.sap_b1.document_destination import validate_citation_destination
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient, load_config
from apps.integrations.sap_b1.sap_config import (normalize_sap_environment, get_sap_company_db, sap_destination, validate_sap_destination)


def aplica(citacion):
    from apps.home.views import es_flujo_recepcion_estanque_sbh
    return es_flujo_recepcion_estanque_sbh(citacion)


FLUJO_CIERRE_TRASVASIJE = 'TRASVASIJE_SIN_APERTURA'


def aplica_trasvasije(citacion):
    """Trasvasije sin apertura y sus intentos persistidos de cierre definitivo."""
    if (not sap.es_recepcion_borrador_sbh(citacion)
            or getattr(citacion.SC_NID, 'SE_CCODIGO', '') != 'RECEPCION_TRASVASIJE'):
        return False
    detalle = getattr(citacion, 'detalle_operacional', None)
    return (getattr(detalle, 'CDO_BREQUIERE_APERTURA_LOTE', None) is False
            or INGRESO_SAP_SBH.objects.filter(CI_NID=citacion, preparacion__flujo_cierre=FLUJO_CIERRE_TRASVASIJE).exists())


def aplica_cierre(citacion):
    # Las reglas anteriores a Pesaje Salida siguen siendo exclusivas de Estanque SBH.
    return aplica(citacion) or aplica_trasvasije(citacion)


def requiere_calidad_planta(citacion):
    """Estanque SBH conserva toma y analisis en planta cuando no muestrea en patio."""
    return (aplica(citacion) and getattr(citacion, 'CI_BMUESTREO_PATIO', None) is not True
            and not calidad_opcional(citacion))


def borrador_en_planta(citacion):
    """En C/D solo se confirma la documentación de estas rutas."""
    return requiere_calidad_planta(citacion) or calidad_opcional(citacion)


def calidad_planta_aprobada(citacion):
    return RESULTADO_CALIDAD_OPERACION.objects.filter(
        CI_NID=citacion, RCO_CESTADO=RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
    ).exists()


def estado(citacion):
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first() if aplica_cierre(citacion) else None
    return {'estado': registro.estado, 'docentry': registro.docentry,
            'docnum': registro.respuesta.get('DocNum'), 'error': registro.error,
            'advertencias_fechas': _advertencias_fechas(registro)} if registro else {}


def _advertencias_fechas(registro):
    verificacion = registro.preparacion.get('verificacion_fechas') or {}
    if registro.estado != 'CONFIRMADO' or str(verificacion.get('docentry')) != str(registro.docentry):
        return []
    return verificacion.get('diferencias') or []


def qa_peso_manual_habilitado():
    from django.conf import settings
    return (normalize_sap_environment(empresa_id=2) == 'QA'
            and getattr(settings, 'QA_PESAJE', False) is True)


def _registro_cierre(citacion):
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    if not registro or not registro.preparacion.get('borrador_docentry'):
        raise ValueError('Falta el borrador SAP asociado a esta citación.')
    return registro


def peso_efectivo_kg(citacion, registro=None):
    """La apertura usa el SAL confirmado; QA admite peso manual sin apertura."""
    from apps.home import views
    if aplica_trasvasije(citacion):
        return Decimal(borrador_sbh.sal_confirmado(citacion)['peso_kg'])
    if not views._ticket_pesaje_obligatorio_guardado(
            citacion, 'Pesaje Salida', validar_en_cierre=views._ticket_salida_completada_sbh(citacion)):
        raise ValueError('Falta el ticket confirmado de Pesaje Salida.')
    ticket = sap.get_exit_weight_from_citation(citacion)
    if ticket is None or ticket <= 0:
        raise ValueError('Falta el peso neto del ticket confirmado.')
    registro = registro or INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    manual = (registro.preparacion.get('peso_prueba_sap') or {}) if registro else {}
    if (qa_peso_manual_habilitado() and manual.get('kg')
            and apertura.requisito(citacion, solo_planificacion=True) is not True):
        dato = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
        if (manual.get('ticket_dato_id') == dato.id
                and manual.get('ticket_huella') == huella(views._leer_metadata_ticket_dato(dato))):
            return Decimal(str(manual['kg']))
    return Decimal(str(ticket))


def _linea_confirmada(citacion, registro=None):
    """Saldo y unidad actuales de la línea base del borrador, leídos en HANA."""
    from apps.home import sap_di_api
    registro = registro or _registro_cierre(citacion)
    lineas = _payload_creacion_borrador(citacion, registro).get('DocumentLines') or []
    if len(lineas) != 1:
        raise ValueError('El borrador confirmado debe tener una línea SAP.')
    base = lineas[0]
    _validar_destino_registro(citacion, registro)
    filas = sap_di_api._rows(
        'SELECT "ItemCode", "OpenQty", "unitMsr" FROM "POR1" WHERE "DocEntry" = ? AND "LineNum" = ?',
        [base['BaseEntry'], base['BaseLine']],
        empresa_id=2,
    )
    if len(filas) != 1 or filas[0]['ItemCode'] != base['ItemCode']:
        raise ValueError('La línea del pedido ya no coincide con el borrador confirmado.')
    return filas[0]


def _payload_creacion_borrador(citacion, registro):
    """Solicitud de creación local; nunca la respuesta SAP ni un PATCH posterior."""
    payload = registro.preparacion.get('borrador_payload')
    if payload:
        if 'recuperacion_sbh_importacion_v1' in registro.preparacion:
            from .recuperacion_sbh import vigente
            return vigente(registro)
        return payload
    # Los borradores anteriores a la saga conservan su POST en el log operacional.
    from apps.home.models import OPERACION_PLANTA_LOG
    for log in OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO__in=[sap.LOG_BORRADOR_SAP_GUIA_ENVIO,
                                          sap.LOG_BORRADOR_SAP_GUIA_ENVIO_LEGACY],
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).order_by('OPL_FFECHAREGISTRO', 'id'):
        dato = sap._parse_log_json(log)
        respuesta = dato.get('response') or {}
        docentry = respuesta.get('DocEntry') or respuesta.get('docentry')
        if dato.get('success') and docentry and str(docentry) == str(registro.preparacion.get('borrador_docentry')):
            return dato.get('payload') or {}
    raise ValueError('Falta el registro de creación del borrador SAP con el peso informado original. Concilie antes de preparar.')


def _ajuste_lotes_cierre(citacion, registro, detalle, cantidad, unidad):
    """Ajusta lo declarado en Apertura al SAL y conserva la referencia del borrador."""
    lineas = _payload_creacion_borrador(citacion, registro).get('DocumentLines') or []
    if len(lineas) != 1:
        raise ValueError('El registro de creación del borrador debe tener una línea SAP.')
    base = lineas[0]
    try:
        original = Decimal(str(base.get('Quantity')))
    except InvalidOperation:
        raise ValueError('Falta el peso informado original en el registro de creación del borrador SAP.')
    if not original.is_finite() or original <= 0:
        raise ValueError('El peso informado original del borrador SAP debe ser positivo.')
    # Quantity ya está en la unidad SAP del pedido. Los POST antiguos solo
    # guardan la línea base; los que incluyen unidad se convierten explícitamente.
    unidad_original = base.get('UoMCode') or base.get('MeasureUnit') or unidad
    original = apertura.cantidades_en_unidad_sap(
        [{'cantidad': str(original)}], unidad_original, unidad)[0]
    filas = [f for g in detalle.get('grupos', []) for f in g.get('filas', [])]
    cantidades = apertura.cantidades_en_unidad_sap(filas, detalle.get('unidad'), unidad)
    if not cantidades:
        raise ValueError('Debe guardar al menos un lote antes de ajustar el pesaje.')
    if any(not c.is_finite() or c <= 0 for c in cantidades):
        raise ValueError('Todas las cantidades originales de los lotes deben ser positivas.')
    total_original = sum(cantidades, Decimal(0))
    ultimo_original = cantidades[-1]
    diferencia = total_original - cantidad
    cantidades[-1] -= diferencia
    total_ajustado = sum(cantidades, Decimal(0))
    motivos = []
    if cantidades[-1] <= 0:
        motivos.append(f'El descuento de {diferencia} {unidad} deja el último lote ({ultimo_original} {unidad}) en cero o negativo.')
    if total_ajustado != cantidad:
        motivos.append(f'El total ajustado de lotes ({total_ajustado} {unidad}) no coincide con la cantidad del ingreso ({cantidad} {unidad}).')
    return {
        'peso_original': str(original), 'neto_final': str(cantidad), 'unidad': unidad,
        'diferencia_borrador': str(cantidad - original),
        'diferencia': str(diferencia), 'excedente': str(max(diferencia, Decimal(0))),
        'tiene_excedente': diferencia > 0,
        'total_original': str(total_original), 'total_ajustado': str(total_ajustado),
        'ultimo_original': str(ultimo_original), 'ultimo_ajustado': str(cantidades[-1]),
        'cantidades': [str(c) for c in cantidades], 'motivos': motivos, 'pendiente': bool(motivos),
    }


def _cantidad_validada(citacion, peso_kg, registro=None, *, avisos_saldo=None):
    linea = _linea_confirmada(citacion, registro)
    cantidad, factor = sap.convertir_peso_guia_kg_a_unidad_linea_sap(
        peso_kg, linea.get('unitMsr'))
    if cantidad is None:
        raise ValueError('La unidad de la línea SAP no permite convertir el peso en kg.')
    saldo = sap._line_open_quantity(linea)
    if saldo is None or not saldo.is_finite() or saldo < 0:
        raise ValueError('Saldo SAP no verificable para la línea del pedido.')
    if not cantidad.is_finite() or cantidad <= 0:
        raise ValueError('La cantidad SAP debe ser positiva.')
    if cantidad > saldo and avisos_saldo is not None:
        faltante = (cantidad - saldo) / factor
        mensaje = (f'La cantidad {cantidad} {linea["unitMsr"]} supera el saldo SAP {saldo} {linea["unitMsr"]}. '
                   f'El pedido tiene {format(faltante.normalize(), "f")} kg de saldo insuficiente.')
        avisos_saldo.append(mensaje + ' SAP decide si acepta el ingreso.')
    if cantidad.as_tuple().exponent < -6:
        raise ValueError('La cantidad SAP no puede tener más de seis decimales.')
    return cantidad, str(linea['unitMsr'])


def _fuentes_cierre(citacion, registro=None):
    from apps.home import views
    registro = registro or _registro_cierre(citacion)
    dato = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
    return huella({
        'ticket_dato_id': dato.id if dato else None,
        'ticket_metadata': views._leer_metadata_ticket_dato(dato),
        'peso_efectivo_kg': str(peso_efectivo_kg(citacion, registro)),
        'apertura_requerida': apertura.requisito(citacion, solo_planificacion=True),
        'apertura': apertura.detalle_con_sui_comun(citacion, apertura.cargar(citacion)),
        'borrador_docentry': registro.preparacion.get('borrador_docentry'),
        'creacion_borrador': _payload_creacion_borrador(citacion, registro),
        'regla_ajuste_lotes': 4,
    })


def presentacion_cierre(citacion):
    from apps.home import views
    if not aplica(citacion):
        return {}
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    dato = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
    metadata = views._leer_metadata_ticket_dato(dato) or {}
    ticket = sap.get_exit_weight_from_citation(citacion) if metadata else None
    requisito = apertura.requisito(citacion, solo_planificacion=True)
    preparacion = registro.preparacion if registro else {}
    lotes = preparacion.get('lotes_cierre') or {}
    peso_efectivo = None
    error_peso = ''
    if ticket:
        try:
            peso_efectivo = peso_efectivo_kg(citacion, registro)
        except ValueError as exc:
            # Un ticket registrado puede perder vigencia o dejar de estar disponible.
            # La presentación conserva la evidencia y el error sin abortar el GET.
            error_peso = str(exc)
    ajuste = {}
    vigente = False
    propuesta = []
    token = ''
    avisos_saldo = []
    if requisito is True and peso_efectivo is not None and registro:
        try:
            cantidad, unidad = _cantidad_validada(citacion, peso_efectivo, registro,
                                                 avisos_saldo=avisos_saldo)
            detalle = apertura.cargar(citacion)
            ajuste = _ajuste_lotes_cierre(citacion, registro, detalle, cantidad, unidad)
            fuentes = _fuentes_cierre(citacion, registro)
            token = huella({'fuentes': fuentes, 'ajuste': ajuste})
            vigente = bool(lotes.get('confirmacion_peso') and not ajuste['pendiente']
                           and lotes.get('fuentes') == fuentes
                           and lotes.get('token') == token)
            filas = [(grupo.get('referencia') or apertura.referencia(i), j, fila)
                     for i, grupo in enumerate(detalle['grupos'], 1)
                     for j, fila in enumerate(grupo['filas'], 1)]
            propuesta = [dict(lote=nombre, fila=numero, original=fila['cantidad'],
                              unidad_original=detalle['unidad'], ajustada=ajustada)
                         for (nombre, numero, fila), ajustada in zip(filas, ajuste['cantidades'])]
        except Exception as exc:
            ajuste = {'pendiente': True, 'motivos': exc.messages if isinstance(exc, ValidationError) else [str(exc)]}
            vigente = False
    return {
        'qa_manual': qa_peso_manual_habilitado() and requisito is not True,
        'peso_ticket_kg': str(ticket or ''),
        'peso_efectivo_kg': str(peso_efectivo) if peso_efectivo is not None else '',
        'error_peso': error_peso,
        'peso_prueba': preparacion.get('peso_prueba_sap') or {},
        'requiere_apertura': requisito,
        'lotes_preparados': lotes if vigente else {},
        'preparacion_vigente': vigente,
        'propuesta': propuesta,
        'token_confirmacion': token,
        'aviso_saldo': ' '.join(avisos_saldo),
        'bloquea_autorizacion': (requisito is True and not vigente
                                 and (not registro or registro.estado in ('NUEVO', 'ERROR') and not registro.docentry)),
        'ajuste': ajuste,
        'ticket_folio': metadata.get('folio', ''),
        'ticket_nombre': metadata.get('nombre_archivo_pdf', '') if ticket else '',
    }


@transaction.atomic
def guardar_peso_prueba(citacion, usuario, valor):
    if not qa_peso_manual_habilitado():
        raise ValueError('El peso manual solo está permitido con QA_PESAJE en TerraView QA.')
    if apertura.requisito(citacion, solo_planificacion=True) is True:
        raise ValueError('El ingreso con Apertura de lotes utiliza el peso del ticket SAL confirmado.')
    validar_cierre(citacion)
    try:
        peso = Decimal(str(valor).strip().replace(',', '.'))
    except (InvalidOperation, ValueError):
        raise ValueError('Ingrese un peso neto válido en kg.')
    if not peso.is_finite() or peso <= 0:
        raise ValueError('El peso neto para SAP debe ser positivo.')
    registro = INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=citacion)
    if registro.estado not in ('NUEVO', 'ERROR'):
        raise ValueError('El ingreso ya fue enviado o requiere conciliación.')
    _cantidad_validada(citacion, peso, registro)
    from apps.home import views
    dato = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
    prep = dict(registro.preparacion)
    prep['peso_prueba_sap'] = {
        'kg': format(peso, 'f'), 'ticket_dato_id': dato.id,
        'ticket_huella': huella(views._leer_metadata_ticket_dato(dato)),
        'usuario_id': usuario.id, 'usuario': usuario.username,
        'fecha_iso': timezone.now().isoformat(),
    }
    prep.pop('lotes_cierre', None)
    registro.preparacion = prep
    registro.save(update_fields=['preparacion', 'actualizado'])
    return presentacion_cierre(citacion)


@transaction.atomic
def preparar_lotes_cierre(citacion, usuario, *, token_confirmacion=None):
    from apps.home import views
    citacion = CITACION.objects.select_for_update().get(pk=citacion.pk)
    validar_cierre(citacion)
    requisito = apertura.requisito(citacion, solo_planificacion=True)
    if requisito is None:
        raise ValueError('Planificación debe indicar si requiere apertura de lote.')
    if requisito is False:
        raise ValueError('Planificación no requiere apertura de lotes.')
    registro = INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=citacion)
    if registro.estado not in ('NUEVO', 'ERROR'):
        raise ValueError('El ingreso ya fue enviado o requiere conciliación.')
    peso_kg = peso_efectivo_kg(citacion, registro)
    cantidad, unidad = _cantidad_validada(citacion, peso_kg, registro)
    detalle = apertura.cargar(citacion)
    ajuste = _ajuste_lotes_cierre(citacion, registro, detalle, cantidad, unidad)
    if ajuste['pendiente']:
        raise ValueError(' '.join(ajuste['motivos']))
    fuentes = _fuentes_cierre(citacion, registro)
    token = huella({'fuentes': fuentes, 'ajuste': ajuste})
    if token_confirmacion is not None and token_confirmacion != token:
        raise ValueError('El ticket o la distribución cambió. Recargue y confirme nuevamente el peso de romana.')
    payload = construir(citacion, final=True, requiere_apertura=requisito)
    linea = payload['DocumentLines'][0]
    if Decimal(str(linea['Quantity'])) != cantidad:
        raise ValueError('El total de lotes no coincide con el peso efectivo.')
    lotes = linea['BatchNumbers']
    if sum((Decimal(str(b['Quantity'])) for b in lotes), Decimal(0)) != cantidad:
        raise ValueError('La suma de lotes no coincide con el peso efectivo.')
    if ([Decimal(str(b['Quantity'])) for b in lotes] != [Decimal(c) for c in ajuste['cantidades']]
            or fuentes != _fuentes_cierre(citacion, registro)):
        raise ValueError('El ticket o la distribución cambió. Confirme nuevamente el peso de romana.')
    filas = [fila for grupo in detalle['grupos'] for fila in grupo['filas']]
    if len(filas) != len(lotes):
        raise ValueError('El detalle de Apertura cambió durante la preparación.')
    prep = dict(registro.preparacion)
    prep['lotes_cierre'] = {
        'fuentes': fuentes, 'token': token, 'confirmacion_peso': True,
        'folio_sal': (views._leer_metadata_ticket_dato(views._dato_ticket_pesaje(citacion, 'Pesaje Salida')) or {}).get('folio', ''),
        'peso_ticket_kg': str(peso_kg),
        'cantidad': str(cantidad), 'unidad': unidad,
        'ajuste': ajuste,
        'batch_numbers': lotes,
        'filas': [dict(codigo=lote['BatchNumber'], original=fila['cantidad'],
                       unidad_original=detalle.get('unidad'),
                       ajustada=str(lote['Quantity']), elaboracion=fila['elaboracion'],
                       vencimiento=fila['vencimiento'], sui=lote['U_SUI'],
                       item_serna=fila['sernapesca']) for fila, lote in zip(filas, lotes)],
        'usuario_id': usuario.id, 'usuario': usuario.username,
        'fecha_iso': timezone.now().isoformat(),
    }
    prep['historial_confirmacion_peso'] = [*prep.get('historial_confirmacion_peso', []),
                                          deepcopy(prep['lotes_cierre'])]
    registro.preparacion = prep
    registro.save(update_fields=['preparacion', 'actualizado'])
    return presentacion_cierre(citacion)


def _reservas_lotes_cierre(citacion, linea, reservas, *, final):
    """Solo la línea del borrador asociado puede reutilizar sus reservas vigentes."""
    if not final or not reservas:
        return [], reservas
    from apps.home import sap_di_api
    registro = _registro_cierre(citacion)
    borrador = int(registro.preparacion['borrador_docentry'])
    filas = sap_di_api._rows(
        'SELECT b."DistNumber", a."AbsEntry" AS "DocEntry", a."SnBIndex", '
        'd."DocStatus", l."BaseEntry", l."BaseLine", l."WhsCode" '
        'FROM "ODBN" b LEFT JOIN "DRF16" a ON a."ObjAbs" = b."AbsEntry" '
        'AND a."ItemCode" = b."ItemCode" AND a."ObjId" = 10000068 '
        'LEFT JOIN "ODRF" d ON d."DocEntry" = a."AbsEntry" '
        'LEFT JOIN "DRF1" l ON l."DocEntry" = a."AbsEntry" AND l."LineNum" = a."LineNum" '
        'WHERE b."ItemCode" = ? ORDER BY a."SnBIndex"',
        [linea['ItemCode']],
        empresa_id=2,
    )
    propios, ajenos = [], set()
    for fila in filas:
        codigo = fila['DistNumber']
        if codigo not in reservas:
            continue
        if (fila['DocEntry'] == borrador and fila['DocStatus'] == 'O'
                and fila['BaseEntry'] == linea['BaseEntry'] and fila['BaseLine'] == linea['BaseLine']
                and fila['WhsCode'] == linea['WarehouseCode']):
            propios.append(codigo)
        else:
            ajenos.add(codigo)
    return propios, (reservas - set(propios)) | ajenos


def _codigos_lotes(citacion, linea, cantidad_lotes, codigos_candidatos=None, *, final):
    item = linea['ItemCode']
    get_sap_company_db(citacion.EP_NID_id)
    reservas = codigos_hana(item)
    propios, ajenos = _reservas_lotes_cierre(citacion, linea, reservas['ODBN'], final=final)
    ocupados = reservas['OBTN'] | ajenos | codigos_terraview(item, citacion)
    for intento in INGRESO_SAP_SBH.objects.exclude(CI_NID=citacion):
        for l in intento.payload.get('DocumentLines', []):
            if l.get('ItemCode') == item:
                ocupados.update(b['BatchNumber'] for b in l.get('BatchNumbers', []))
    if codigos_candidatos is not None:
        codigos = codigos_candidatos
        if len(codigos) != cantidad_lotes or len(set(codigos)) != cantidad_lotes or ocupados.intersection(codigos):
            raise ValueError('Un código candidato ya no está disponible. Cree los lotes candidatos y revise una nueva vista previa.')
    elif len(propios) == cantidad_lotes and len(set(propios)) == cantidad_lotes and not ocupados.intersection(propios):
        codigos = propios
    else:
        # Un juego parcial del borrador no se reasigna a otras filas.
        ocupados.update(propios)
        numero = nombres.correlativo(item)
        while True:
            codigos = [nombres.componer('PD', item, numero, 1, i+1) for i in range(cantidad_lotes)]
            if not ocupados.intersection(codigos):
                break
            numero += 1
    return codigos


def lote_automatico_sin_apertura(citacion, requiere_apertura):
    # La modalidad de muestreo y la obligatoriedad de SUI son reglas separadas.
    return aplica_cierre(citacion) and requiere_apertura is False


def _articulo_requiere_lote_ingreso(citacion, item_code):
    client = SapServiceLayerClient(load_config(citacion.EP_NID_id))
    try:
        client.login()
        articulo = client.get_json("Items('" + item_code.replace("'", "''") + "')",
                                   'Gestión de lotes al ingreso Estanque SBH')
        if articulo.get('ItemCode') != item_code:
            raise ValueError('SAP no confirmó el artículo para determinar si exige lote al ingreso.')
        gestion = articulo.get('ManageBatchNumbers')
        if gestion == 'tNO':
            return False
        metodo = articulo.get('SRIAndBatchManageMethod')
        if gestion != 'tYES' or metodo not in ('bomm_OnEveryTransaction', 'bomm_OnReleaseOnly'):
            raise ValueError('SAP no confirmó la gestión de lotes al ingreso del artículo.')
        return metodo == 'bomm_OnEveryTransaction'
    finally:
        client.logout()


def _identidad_lote_automatico(registro, linea):
    return {'borrador_docentry': registro.preparacion['borrador_docentry'],
            **{campo: linea.get(campo) for campo in ('ItemCode', 'BaseEntry', 'BaseLine', 'WarehouseCode')},
            'LineNum': linea.get('LineNum', 0)}


def _validar_lote_automatico(linea):
    lotes = linea.get('BatchNumbers') or []
    cantidad = Decimal(str(linea['Quantity']))
    if (len(lotes) != 1 or not lotes[0].get('BatchNumber')
            or not cantidad.is_finite() or cantidad <= 0
            or Decimal(str(lotes[0]['Quantity'])) != cantidad
            or lotes[0].get('BaseLineNumber') != linea.get('LineNum', 0)):
        raise ValueError('El lote automático debe cubrir el 100 % de la línea en la unidad SAP.')


def _lote_automatico(citacion, linea):
    registro = _registro_cierre(citacion)
    anterior = registro.preparacion.get('lote_automatico_cierre') or {}
    identidad = _identidad_lote_automatico(registro, linea)
    if anterior and anterior.get('identidad') != identidad:
        raise ValueError('El borrador o la línea del lote automático cambiaron. Concilie antes de cerrar.')
    candidatos = [anterior['batch_number']] if anterior else None
    codigo = _codigos_lotes(citacion, linea, 1, candidatos, final=True)[0]
    lote = {'BatchNumber': codigo, 'Quantity': linea['Quantity'],
            'BaseLineNumber': linea.get('LineNum', 0)}
    # Estos campos ya fueron resueltos y normalizados por el builder documental.
    for origen, destino in (('U_HCO_FVEN', 'ManufacturingDate'), ('U_NXFlote', 'ExpiryDate')):
        if linea.get(origen):
            lote[destino] = str(linea[origen])[:10]
    if linea.get('U_SUI'):
        lote['U_SUI'] = linea['U_SUI']
    linea['BatchNumbers'] = [lote]
    _validar_lote_automatico(linea)


def resolver_vencimiento_trasvasije(citacion, draft, registro=None):
    """Recupera una fecha documental o la confirmación explícita del responsable."""
    confirmacion = (registro.preparacion.get('vencimiento_confirmado_trasvasije') or {}) if registro else {}
    if confirmacion.get('fecha') and str(confirmacion.get('borrador_docentry')) == str(draft.get('docentry')):
        normalizada = sap.normalizar_fecha_documental_sap(confirmacion['fecha'])
        if normalizada:
            return {'fecha': normalizada[:10], 'valor_sap': normalizada,
                    'fuente': 'Confirmación documental de Asistente Recepción', 'error': ''}
    datos = sap.resolver_datos_documentales_recepcion(citacion)
    candidatos = [
        (datos.get('fecha_vencimiento'), datos['fuentes'].get('fecha_vencimiento')),
        (CAMION_PATIO.objects.filter(pk=datos.get('camion_patio_id')).values_list(
            'CPA_CFECHAVENCIMIENTOPRODUCTO', flat=True).first(), 'CAMION_PATIO.CPA_CFECHAVENCIMIENTOPRODUCTO'),
        (citacion.CI_CFECHAVENCIMIENTOPRODUCTO, 'CITACION.CI_CFECHAVENCIMIENTOPRODUCTO'),
    ]
    for campo in ('request_json', 'response_json'):
        lineas = (draft.get(campo) or {}).get('DocumentLines') or []
        if len(lineas) == 1:
            candidatos.append((lineas[0].get('U_NXFlote'), f'Borrador original {campo}.U_NXFlote'))
            lotes = lineas[0].get('BatchNumbers') or []
            if len(lotes) == 1:
                candidatos.append((lotes[0].get('ExpiryDate'), f'Borrador original {campo}.BatchNumbers.ExpiryDate'))
    fechas = [(normalizada, fuente) for valor, fuente in candidatos
              if (normalizada := sap.normalizar_fecha_documental_sap(valor))]
    if not fechas:
        return {'fecha': '', 'valor_sap': '', 'fuente': '',
                'error': 'Falta fecha de vencimiento válida. Revise los documentos y confirme la fecha real antes de autorizar.'}
    if len({fecha for fecha, _ in fechas}) > 1:
        return {'fecha': '', 'valor_sap': '', 'fuente': '',
                'error': 'Las fechas de vencimiento registradas difieren. Revise los documentos y confirme la fecha real.'}
    fecha, fuente = fechas[0]
    return {'fecha': fecha[:10], 'valor_sap': fecha, 'fuente': fuente, 'error': ''}


@transaction.atomic
def guardar_vencimiento_trasvasije(citacion, usuario, valor):
    from apps.home import views
    from apps.home.services.archivo_citacion import citacion_operable
    c = CITACION.objects.select_for_update().get(pk=citacion.pk)
    if (not aplica_trasvasije(c) or not citacion_operable(c)
            or c.CI_FFECHATERMINO or views.obtener_paso_activo_operacion(c)[0] != views.PASO_AUTORIZAR_SALIDA):
        raise ValueError('La fecha solo puede confirmarse durante Autorizar Salida de Trasvasije sin apertura.')
    if not (usuario.is_superuser or views.usuario_es_asistente_recepcion(usuario)):
        raise PermissionError('Solo Asistente Recepción puede confirmar la fecha de vencimiento.')
    fecha = sap.normalizar_fecha_documental_sap(valor)
    if not fecha:
        raise ValueError('Ingrese una fecha de vencimiento válida según la documentación.')
    registro, _ = INGRESO_SAP_SBH.objects.select_for_update().get_or_create(CI_NID=c, defaults={'clave': uuid.uuid4()})
    if registro.docentry or registro.estado not in ('NUEVO', 'ERROR'):
        raise ValueError('El ingreso está confirmado o pendiente de conciliación. No modifique la fecha.')
    draft = sap.get_goods_receipt_draft_guide_status(c)
    validate_citation_destination(c)
    _validar_destino_registro(c, registro)
    draft_id, _ = borrador_sbh.referencia(c, draft)
    if registro.preparacion.get('borrador_docentry') and int(registro.preparacion['borrador_docentry']) != draft_id:
        raise ValueError('El borrador asociado cambió. Concilie antes de confirmar la fecha.')
    vencimiento = resolver_vencimiento_trasvasije(c, draft, registro)
    if not vencimiento['error']:
        raise ValueError('Ya existe una fecha de vencimiento válida para esta recepción.')
    confirmacion = {'fecha': fecha[:10], 'usuario_id': usuario.pk, 'usuario': usuario.username,
                    'fecha_iso': timezone.now().isoformat(), 'borrador_docentry': draft['docentry']}
    registro.preparacion['vencimiento_confirmado_trasvasije'] = confirmacion
    registro.save(update_fields=['preparacion', 'actualizado'])
    return confirmacion


def _construir_trasvasije(citacion, registro, draft, client):
    """Conserva la línea y los datos del borrador, con cantidad y valoración de romana."""
    from apps.home import views
    if getattr(citacion.detalle_operacional, 'CDO_BREQUIERE_APERTURA_LOTE', None) is not False:
        raise ValueError('La recepción ya no está declarada sin apertura de lote. Concilie el cierre.')
    estado = views._estado_destino_descarga_borrador_sbh(citacion)
    _, identidad = borrador_sbh.referencia(citacion, draft)
    if (not estado['confirmado'] or estado['destino'] != identidad['WarehouseCode']
            or estado['eta3'] and estado['eta3'] != estado['destino']):
        raise ValueError('El destino de descarga no coincide con la bodega del borrador. Concilie antes del cierre.')
    vencimiento = resolver_vencimiento_trasvasije(citacion, draft, registro)
    if vencimiento['error']:
        raise ValueError(vencimiento['error'])
    borrador_sbh.verificar_destino_descarga(citacion, estado['destino'])
    # referencia() resuelve la misma bodega de planificación que la creación del Draft.
    # OWHS confirma su vigencia en la sociedad SAP sin depender de la proyección Service Layer.
    from apps.home.sap_di_api import bodega_sap_activa
    if not bodega_sap_activa(identidad['WarehouseCode'], empresa_id=citacion.EP_NID_id):
        raise ValueError('No existe una correspondencia SAP activa para el estanque confirmado: ' + identidad['WarehouseCode'])
    sal = borrador_sbh.sal_confirmado(citacion)
    pedido = client.get_json(f'PurchaseOrders({identidad["BaseEntry"]})', 'Pedido base del cierre Trasvasije SBH')
    if sap._clean_int(pedido.get('DocEntry')) != identidad['BaseEntry']:
        raise ValueError('SAP devolvió otro pedido de compra.')
    linea, motivo = sap.find_matching_purchase_order_line(pedido, {
        'line_num': identidad['BaseLine'], 'item_code': identidad['ItemCode'],
    })
    if linea is None:
        raise ValueError(motivo)
    unidad = linea.get('UoMCode') or linea.get('MeasureUnit')
    payload = deepcopy(draft['request_json'])
    recorte = sbh_transporte.completar_cabecera(citacion, payload)
    registro.preparacion['borrador_recorte_transporte'] = recorte
    original = payload['DocumentLines'][0]
    if original.get('UoMCode') and original['UoMCode'] != unidad:
        raise ValueError('La unidad del pedido SAP cambió respecto del borrador confirmado.')
    cantidad, factor = sap.convertir_peso_guia_kg_a_unidad_linea_sap(sal['peso_kg'], unidad)
    saldo = sap._line_open_quantity(linea)
    if (cantidad is None or cantidad <= 0 or cantidad.as_tuple().exponent < -6
            or saldo is None or not saldo.is_finite() or saldo < 0):
        raise ValueError('No se pudo verificar la cantidad, unidad o saldo de la línea SAP.')
    esperado = valorizacion.condiciones(pedido, linea, cantidad, citacion.EP_NID_id)
    original.update(identidad, Quantity=sap._json_safe(cantidad), **valorizacion.campos_linea(esperado))
    original['U_NXFlote'] = vencimiento['valor_sap']
    original.pop('LineTotal', None)
    payload.update(DocCurrency=esperado['moneda'], DiscountPercent=float(esperado['descuento_documento']))
    for campo in ('DocObjectCode', 'Series'):
        payload.pop(campo, None)
    for campo in ('DocDate', 'DocDueDate', 'TaxDate'):
        payload[campo] = timezone.localdate().isoformat()
    _lote_automatico(citacion, original)
    aviso = ''
    if cantidad > saldo:
        aviso = (f'El peso de romana supera el saldo abierto del pedido en {(cantidad - saldo) / factor:f} kg '
                 f'({cantidad - saldo:f} {unidad}). SAP decidirá si acepta el ingreso.')
    sap.incluir_ticket_sal(original, sal['folio'])
    registro.preparacion.update(sal_confirmado=sal, aviso_saldo_cierre=aviso, vencimiento_trasvasije=vencimiento)
    return payload


def _campo_referencia(payload):
    # La intencion persistida decide como recuperar envios anteriores al cambio.
    if str(payload.get('Comments') or '').startswith(('TerraView SBH borrador ', 'TerraView SBH ingreso ')):
        return 'Comments'
    ref = payload.get('Reference2') or ''
    if not isinstance(ref, str) or not ref.startswith('TV') or not ref[2:].isdigit() or len(ref) > 11:
        raise ValueError('Falta la referencia del intento SAP. Concilie antes de continuar.')
    return 'Reference2'


def _filtro_referencia(payload):
    campo = _campo_referencia(payload)
    valor = payload[campo].replace("'", "''")
    return f"{campo} eq '{valor}'"


def _coincide_referencia(documento, payload):
    campo = _campo_referencia(payload)
    return documento.get(campo) == payload[campo]


def _buscar_ingresos(client, payload, contexto):
    consulta = client.get_json("PurchaseDeliveryNotes?$select=DocEntry&$filter=" + _filtro_referencia(payload), contexto)
    filas = consulta.get('value')
    if (not isinstance(filas, list) or len(filas) > 1
            or consulta.get('odata.nextLink') or consulta.get('@odata.nextLink')):
        raise ValueError('Resultado de ingreso ambiguo o incompleto. Requiere conciliacion manual.')
    if filas and (not isinstance(filas[0], dict) or not str(filas[0].get('DocEntry') or '').isdigit()
                  or int(filas[0]['DocEntry']) <= 0):
        raise ValueError('Ingreso SAP sin DocEntry. Requiere conciliacion manual.')
    return filas


def _ingreso_vinculado_trasvasije(draft_id, payload):
    """Busca también por draftKey, incluso si el ingreso tiene otra referencia."""
    from apps.home import sap_di_api
    campo = _campo_referencia(payload)
    columna = 'Ref2' if campo == 'Reference2' else 'Comments'
    filas = sap_di_api._rows(
        'SELECT "DocEntry", "draftKey", "CANCELED", "Comments", "Ref2" FROM "OPDN" '
        f'WHERE "draftKey" = ? OR "{columna}" = ?', [int(draft_id), payload[campo]], empresa_id=2,
    )
    if not isinstance(filas, list) or len(filas) > 1:
        raise ValueError('No se pudo verificar de forma inequívoca si el borrador ya tiene un ingreso. Concilie.')
    if not filas:
        return None
    fila = filas[0]
    if (fila.get('draftKey') != int(draft_id) or fila.get('CANCELED') != 'N'
            or fila.get(columna) != payload[campo] or not fila.get('DocEntry')):
        raise ValueError(f'El borrador SAP #{draft_id} tiene un ingreso o referencia existente '
                         f'(DocEntry {fila.get("DocEntry")}). Concilie antes de continuar.')
    return int(fila['DocEntry'])


def _errores_documento_trasvasije(documento, intento, *, borrador=False):
    errores = verificar(documento, intento.payload, lote_automatico=True)
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1 or len(lineas[0].get('BatchNumbers') or []) != 1:
        errores.append('El documento debe contener exactamente un lote automático.')
    elif lineas[0].get('LineNum') != intento.payload['DocumentLines'][0].get('LineNum'):
        errores.append('El número de línea del documento cambió.')
    fecha = intento.payload['DocumentLines'][0].get('U_NXFlote')
    if fecha and (len(lineas) != 1 or str(lineas[0].get('U_NXFlote') or '')[:10] != str(fecha)[:10]):
        errores.append('Línea: U_NXFlote (fecha de vencimiento)')
    if not _coincide_referencia(documento, intento.payload):
        errores.append('La referencia del intento no coincide.')
    if borrador and (sap._clean_int(documento.get('DocEntry')) != int(intento.preparacion['borrador_docentry'])
                     or documento.get('DocumentStatus') != 'bost_Open'):
        errores.append('El borrador no está abierto o cambió su DocEntry.')
    return errores


def trasvasije_verificado(citacion):
    from apps.home import views
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    if not registro or registro.estado != 'CONFIRMADO' or not registro.docentry:
        return False
    verificacion = registro.preparacion.get('verificacion_valorizacion') or {}
    try:
        draft_id, identidad = borrador_sbh.referencia(citacion, sap.get_goods_receipt_draft_guide_status(citacion))
        linea = registro.payload['DocumentLines'][0]
        sal = borrador_sbh.sal_confirmado(citacion)
        destino = views._estado_destino_descarga_borrador_sbh(citacion)
        cantidad, _ = sap.convertir_peso_guia_kg_a_unidad_linea_sap(sal['peso_kg'], linea.get('UoMCode'))
        _validar_lote_automatico(linea)
        return (verificacion.get('verificada') is True
                and str(verificacion.get('docentry')) == str(registro.docentry)
                and sap._clean_int(registro.respuesta.get('DocEntry')) == registro.docentry
                and int(registro.preparacion['borrador_docentry']) == draft_id
                and registro.preparacion.get('sal_confirmado') == sal
                and registro.payload['DocumentLines'][0].get('U_NXTicket') == sal['folio']
                and destino['confirmado'] and destino['destino'] == identidad['WarehouseCode']
                and (not destino['eta3'] or destino['eta3'] == destino['destino'])
                and cantidad == Decimal(str(linea['Quantity']))
                and all(linea.get(campo) == valor for campo, valor in identidad.items())
                and not _errores_documento_trasvasije(registro.respuesta, registro))
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return False


def presentacion_trasvasije(citacion):
    from apps.home import views
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    draft = sap.get_goods_receipt_draft_guide_status(citacion)
    preparacion = registro.preparacion if registro else {}
    linea = ((registro.payload if registro and registro.payload else draft.get('request_json') or {})
             .get('DocumentLines') or [{}])[0]
    try:
        sal = borrador_sbh.sal_confirmado(citacion)
        cantidad, _ = sap.convertir_peso_guia_kg_a_unidad_linea_sap(sal['peso_kg'], linea.get('UoMCode'))
        error_sal = ''
    except ValueError as exc:
        sal, cantidad, error_sal = {}, None, str(exc)
    destino = views._estado_destino_descarga_borrador_sbh(citacion)
    verificado = trasvasije_verificado(citacion)
    estado = registro.estado if registro else 'PENDIENTE'
    error = (registro.error if registro else '') or error_sal
    if estado == 'CONFIRMADO' and not verificado:
        estado = 'CONCILIAR'
        error = 'El ingreso definitivo registrado no coincide con el SAL o destino actual. Concilie antes de autorizar.'
    vencimiento = (preparacion.get('vencimiento_trasvasije') if verificado else None) or resolver_vencimiento_trasvasije(citacion, draft, registro)
    vencimiento = {**vencimiento, 'pendiente': bool(vencimiento.get('error')) and estado in ('PENDIENTE', 'NUEVO', 'ERROR')}
    return {'borrador': draft.get('docentry'), 'bodega': destino['destino'], 'vencimiento': vencimiento,
            'peso_kg': sal.get('peso_kg'), 'folio_sal': sal.get('folio'), 'cantidad': sap._json_safe(cantidad),
            'unidad': linea.get('UoMCode'), 'lote': (preparacion.get('lote_automatico_cierre') or {}).get('batch_number'),
            'estado': estado, 'docentry': registro.docentry if registro else None,
            'verificado': verificado, 'error': error,
            'aviso_saldo': preparacion.get('aviso_saldo_cierre', ''),
            'aviso_transporte': sbh_transporte.aviso_recorte(preparacion)}


def construir(citacion, codigos_candidatos=None, *, final=False, requiere_apertura=..., avisos_saldo=None):
    if requiere_apertura is ...:
        requiere_apertura = apertura.requisito(citacion, solo_planificacion=final)
    if requiere_apertura is None:
        raise ValueError('Planificación debe indicar si requiere apertura de lote.')
    peso_final = peso_efectivo_kg(citacion) if final else None
    unidad_confirmada = ''
    if final:
        cantidad_validada, unidad_confirmada = _cantidad_validada(
            citacion, peso_final, avisos_saldo=avisos_saldo)
    preview = sap.build_goods_receipt_draft_preview(citacion, origen_cantidad=sap.ORIGEN_CANTIDAD_PESO_GUIA,
                                                   cantidad_informada=peso_final,
                                                   lotes_locales=requiere_apertura is True)
    if preview.get('errors') or not preview.get('payload'):
        raise ValueError('; '.join(preview.get('errors') or ['Faltan datos del ingreso.']))
    payload = preview['payload']
    payload.pop('DocObjectCode', None)
    # La serie de Drafts no identifica necesariamente una serie válida de OPDN.
    payload.pop('Series', None)
    linea = payload['DocumentLines'][0]
    if final:
        if citacion.pk in (40395, 40397) and citacion.EP_NID_id == 2:
            recuperado = _registro_cierre(citacion)
            if 'recuperacion_sbh_importacion_v1' in recuperado.preparacion:
                from .recuperacion_sbh import vigente
                base_confirmada = vigente(recuperado)['DocumentLines'][0]
                if linea.get('BaseLine') != base_confirmada['BaseLine']:
                    raise ValueError('La selección no coincide con el borrador conciliado.')
                linea['LineNum'] = base_confirmada['LineNum']
        if Decimal(str(linea['Quantity'])) != cantidad_validada:
            raise ValueError('La cantidad SAP no coincide con el peso neto efectivo.')
    if requiere_apertura:
        detalle = apertura.detalle_con_sui_comun(citacion, apertura.cargar(citacion), obligatorio=True)
        limpio = apertura.validar(detalle)
        linea['U_SUI'] = detalle['sui_comun']
        if str(limpio['numero_guia']).strip() != str(citacion.CI_CNUMERODOCUMENTO or '').strip():
            raise ValueError('La guía de Apertura de lotes no coincide con la guía de la citación.')
        filas = [f for g in limpio['grupos'] for f in g['filas']]
        if len(filas) > 99:
            raise ValueError('La nomenclatura de dos sufijos permite hasta 99 lotes por línea.')
        seleccionada = preview.get('selected_line') or {}
        unidad = unidad_confirmada or seleccionada.get('UoMCode') or seleccionada.get('MeasureUnit')
        cantidades = apertura.cantidades_en_unidad_sap(filas, detalle.get('unidad'), unidad)
        total = sum(cantidades, Decimal(0))
        cantidad = Decimal(str(linea['Quantity']))
        if final:
            ajuste = _ajuste_lotes_cierre(citacion, _registro_cierre(citacion), detalle, cantidad, unidad)
            if ajuste['pendiente']:
                raise ValueError(' '.join(ajuste['motivos']))
            cantidades = [Decimal(c) for c in ajuste['cantidades']]
        elif total != cantidad:
            raise ValueError(f'Lotes: {total} {unidad}; guía: {cantidad} {unidad}; diferencia: {total-cantidad} {unidad}. Revise las cantidades originales.')
        codigos = _codigos_lotes(citacion, linea, len(filas), codigos_candidatos, final=final)
        linea['BatchNumbers'] = [dict(BatchNumber=codigo, Quantity=float(cantidad_lote),
            ManufacturingDate=f['elaboracion'], ExpiryDate=f['vencimiento'],
            U_SUI=f['sui_reporte'], U_ItemSerna=f['sernapesca'], BaseLineNumber=0)
            for codigo, f, cantidad_lote in zip(codigos, filas, cantidades)]
    elif final:
        if (lote_automatico_sin_apertura(citacion, requiere_apertura)
                and _articulo_requiere_lote_ingreso(citacion, linea['ItemCode'])):
            _lote_automatico(citacion, linea)
        else:
            linea.pop('BatchNumbers', None)
    return payload


def rama_patio(citacion):
    from apps.home.services import muestreo_patio as mp
    toma = mp.toma_actual(citacion) if aplica(citacion) else None
    return bool(aplica(citacion) and mp.derivacion_aplica(citacion) and toma and toma.resultado == 'APROBADO')


def huella(valor):
    return hashlib.sha256(json.dumps(valor, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def fuentes(citacion):
    from django.forms.models import model_to_dict
    from apps.home.views import obtener_peso_informado_guia
    from apps.home.services import muestreo_patio as mp
    toma = mp.toma_actual(citacion)
    detalle = sap._latest_detail(citacion)
    return huella({'destino_sap': sap_destination(citacion.EP_NID_id), 'detalle': model_to_dict(detalle) if detalle else {},
                  'guia': citacion.CI_CNUMERODOCUMENTO, 'tipo': citacion.CI_CTIPODOCUMENTO,
                  'peso_guia': obtener_peso_informado_guia(citacion),
                  'lotes': apertura.cargar(citacion), 'muestreo': toma.pk if toma else None,
                  'resultado': toma.resultado if toma else None,
                  'transporte': list(CAMION_PATIO.objects.filter(CI_NID=citacion).values(
                      'CPA_CRUT_TRANSPORTISTA','CPA_CTRANSPORTISTA_DECLARADO','CPA_CRUT_CONDUCTOR',
                      'CPA_CNOMBRE_CONDUCTOR','CPA_CTELEFONO_CONDUCTOR','CPA_CCODIGO_PAIS_TELEFONO','CPA_CPATENTE','CPA_CPATENTE_RAMPLA'))})


def preview_habilitado():
    from apps.home.views import preview_recepcion_estanque_sbh_habilitado
    return preview_recepcion_estanque_sbh_habilitado()


def revision_habilitada(citacion):
    if not aplica(citacion):
        return False
    get_sap_company_db(citacion.EP_NID_id)
    return True


def _validar_destino_registro(citacion, registro):
    destino = registro.preparacion.get('destino_sap')
    if not destino and (registro.docentry or registro.payload or registro.preparacion.get('borrador_docentry')):
        raise ValueError('El documento histórico no tiene destino SAP registrado. TI debe conciliar su sociedad antes de continuar.')
    validate_sap_destination(destino, citacion.EP_NID_id)


def validar_destino_actual(citacion):
    get_sap_company_db(citacion.EP_NID_id)
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    if registro:
        _validar_destino_registro(citacion, registro)



def confirmacion_documental_vigente(citacion, registro=None):
    """La confirmación explícita ya validó los documentos al guardar el destino."""
    registro = registro or INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    prep = registro.preparacion if registro else {}
    return bool(prep.get('confirmado') and prep.get('fuentes') == fuentes(citacion))


def confirmacion_documental_editable(citacion, registro):
    """Una nueva confirmación solo es segura antes de iniciar el envío SAP."""
    prep = registro.preparacion
    if (registro.estado not in ('NUEVO', 'ERROR') or registro.docentry or registro.payload
            or prep.get('borrador_docentry') or prep.get('borrador_estado', 'NUEVO') != 'NUEVO'):
        return False
    borrador = sap.get_goods_receipt_draft_guide_status(citacion)
    return not (borrador.get('sent') or borrador.get('docentry') or borrador.get('outcome_unknown'))


def validar_estanque_confirmado(citacion, registro):
    from apps.home.views import obtener_dato_estanque_operacional, validar_estanque_recepcion_persistido
    estanque, error = validar_estanque_recepcion_persistido(citacion)
    if error:
        raise ValueError(error)
    dato = obtener_dato_estanque_operacional(citacion)
    registrado = registro.preparacion.get('codigo_estanque_confirmado') or str(getattr(dato, 'DO_CVALOR', '') or '').strip()
    if registrado and registrado != estanque:
        raise ValueError('El estanque persistido difiere del confirmado. Concilie el destino antes de renovar los documentos.')
    return estanque


def presentacion(citacion):
    if not aplica(citacion):
        return {}
    validar_destino_actual(citacion)
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    prep = registro.preparacion if registro else {}
    confirmado = bool(prep.get('confirmado'))
    vigente = confirmado and prep.get('fuentes') == fuentes(citacion)
    return {'aplica': True, 'confirmado_estanque': confirmado,
            'confirmacion_documental_vigente': vigente,
            'puede_renovar_confirmacion_documental': bool(confirmado and not vigente and confirmacion_documental_editable(citacion, registro)),
            'calidad_aprobada': calidad_planta_aprobada(citacion),
            'sap_environment': normalize_sap_environment(empresa_id=citacion.EP_NID_id),
            'borrador_tras_calidad': requiere_calidad_planta(citacion),
            'borrador_manual_resultado': calidad_opcional(citacion),
            'rut_transportista': CAMION_PATIO.objects.filter(CI_NID=citacion).order_by('-CPA_FFECHAACTUALIZACION','-id').values_list('CPA_CRUT_TRANSPORTISTA',flat=True).first() or '',
            'requiere_apertura': apertura.requisito(citacion), 'preview_enabled': preview_habilitado() and not calidad_opcional(citacion),
            'revision_enabled': revision_habilitada(citacion) and not calidad_opcional(citacion),
            'candidatos': [],
            'preview_token': prep.get('token', '') if vigente else '',
            'preview_json': prep.get('payload') if vigente and prep.get('token') else None,
            'estado': prep.get('borrador_estado', 'NUEVO'), 'docentry': prep.get('borrador_docentry'),
            'docnum': prep.get('borrador_docnum'),
            'aviso_transporte': sbh_transporte.aviso_recorte(prep),
            'request_json': prep.get('borrador_payload', {}), 'response_json': prep.get('borrador_respuesta', {}),
            'error': prep.get('borrador_error', '')}


@transaction.atomic
def confirmar(citacion, usuario):
    CITACION.objects.select_for_update().get(pk=citacion.pk)
    registro, _ = INGRESO_SAP_SBH.objects.get_or_create(CI_NID=citacion, defaults={'clave': uuid.uuid4()})
    if not confirmacion_documental_editable(citacion, registro):
        raise ValueError('El borrador o ingreso SAP ya existe o requiere conciliación. No cambie su preparación.')
    _validar_destino_registro(citacion, registro)
    estanque = validar_estanque_confirmado(citacion, registro)
    registro.preparacion = {**{k:v for k,v in registro.preparacion.items() if k.startswith('borrador_')},
                           'destino_sap': sap_destination(citacion.EP_NID_id),
                           'confirmado': True, 'codigo_estanque_confirmado': estanque,
                           'fuentes': fuentes(citacion), 'usuario': usuario.pk,
                           'fecha_confirmacion': timezone.now().isoformat()}
    registro.save(update_fields=['preparacion', 'actualizado'])
    if requiere_calidad_planta(citacion) and calidad_planta_aprobada(citacion):
        from functools import partial
        from apps.home.services.calidad_service import crear_borrador_sap_recepcion_por_calidad_aprobada
        transaction.on_commit(partial(crear_borrador_sap_recepcion_por_calidad_aprobada, citacion.pk, usuario.pk))


def validar_destino(citacion, payload):
    from apps.home.views import validar_estanque_recepcion_persistido
    estanque, error = validar_estanque_recepcion_persistido(citacion)
    if error:
        raise ValueError(error)
    destino = payload['DocumentLines'][0].get('WarehouseCode')
    if destino != estanque:
        raise ValueError('El destino SAP no corresponde al estanque confirmado.')
    client = SapServiceLayerClient(load_config(citacion.EP_NID_id))
    try:
        client.login()
        almacen = client.get_json("Warehouses('" + destino.replace("'", "''") + "')", 'Destino SAP del estanque SBH')
        if almacen.get('WarehouseCode') != destino or almacen.get('Inactive') != 'tNO':
            raise ValueError('No existe una correspondencia SAP activa para el estanque confirmado: ' + destino)
    finally:
        client.logout()


def _bloquear_citacion_borrador(citacion, *, envio=False):
    from apps.home.services.archivo_citacion import citacion_operable
    from apps.home.vars import CIT_TERMINADO
    actual = CITACION.objects.select_for_update(of=('self',)).select_related('SC_NID', 'PL_NID').get(pk=citacion.pk)
    if calidad_opcional(actual):
        from apps.home import views
        if (not views.citacion_habilitada_operacion(actual) or views.operacion_planta_esta_terminada(actual)
                or views.obtener_paso_activo_operacion(actual)[0] != views.PASO_RESULTADO_CALIDAD):
            raise ValueError('Solo puede crear el borrador durante Resultado Calidad.')
    if envio and requiere_calidad_planta(actual) and not calidad_planta_aprobada(actual):
        raise ValueError('Calidad debe aprobar el analisis en planta antes de crear el borrador.')
    if (not citacion_operable(actual) or actual.CI_FFECHATERMINO or actual.CI_CESTADO == CIT_TERMINADO
            or actual.EP_NID_id != citacion.EP_NID_id or not aplica(actual)):
        raise ValueError('La citación ya no está vigente para crear el borrador de recepción Estanque SBH.')
    return actual


@transaction.atomic
def preparar(citacion, accion):
    if accion == 'preview' and not preview_habilitado():
        raise ValueError('Previsualización SAP QA deshabilitada.')
    if not revision_habilitada(citacion):
        raise ValueError('Se requiere Recepcion Estanque SBH.')
    citacion = _bloquear_citacion_borrador(citacion)
    registro = INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=citacion)
    _validar_destino_registro(citacion, registro)
    prep = registro.preparacion
    if registro.estado not in ('NUEVO', 'ERROR'):
        raise ValueError('El ingreso ya fue enviado. Consulte su resultado o concilie el intento.')
    if not prep.get('confirmado') or prep.get('fuentes') != fuentes(citacion):
        raise ValueError('Confirme el estanque y los documentos antes de preparar el ingreso.')
    if calidad_opcional(citacion):
        if accion != 'resultado':
            raise ValueError('Use Creador borrador SAP en Resultado Calidad.')
    elif accion not in ('preview', 'revision', 'calidad'):
        raise ValueError('Solo puede previsualizar el borrador en esta etapa.')
    if accion == 'calidad' and not (requiere_calidad_planta(citacion) and calidad_planta_aprobada(citacion)):
        raise ValueError('Calidad debe aprobar el analisis en planta antes de crear el borrador.')
    payload = construir_borrador(citacion)
    payload['Reference2'] = sap.referencia_recepcion_sbh(citacion)
    validar_destino(citacion, payload)
    prep['payload'] = payload
    prep['token'] = huella(payload)
    registro.preparacion = prep
    registro.save(update_fields=['preparacion', 'actualizado'])
    return presentacion(citacion)


def verificar(documento, payload, *, sui_comun=None, lote_automatico=False):
    errores = ['Cabecera: ' + campo for campo in sbh_transporte.diferencias(documento, payload)]
    esperada = payload['DocumentLines'][0]
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1:
        return ['No coincide la línea del ingreso SAP.']
    actual = lineas[0]
    if 'U_NXTicket' in esperada and actual.get('U_NXTicket') != esperada['U_NXTicket']:
        errores.append('Línea: U_NXTicket')
    for campo in ('ItemCode', 'WarehouseCode', 'BaseType', 'BaseEntry', 'BaseLine'):
        if actual.get(campo) != esperada.get(campo):
            errores.append(f'Línea: {campo}')
    if Decimal(str(actual.get('Quantity') or 0)) != Decimal(str(esperada['Quantity'])):
        errores.append('Línea: Quantity')
    recibidos = {b.get('BatchNumber'): b for b in actual.get('BatchNumbers', [])}
    for b in esperada.get('BatchNumbers', []):
        codigo = b['BatchNumber']
        a = recibidos.get(codigo, {})
        for campo in ('U_SUI', 'U_ItemSerna', 'ExpiryDate'):
            if lote_automatico and campo not in b:
                continue
            esperado = sui_comun if campo == 'U_SUI' and sui_comun is not None else b[campo]
            coincide = (str(a.get(campo) or '')[:10] == str(esperado)[:10]) if campo.endswith('Date') else a.get(campo) == esperado
            if not coincide:
                errores.append(f'{codigo}: {campo}')
        if Decimal(str(a.get('Quantity') or 0)) != Decimal(str(b['Quantity'])):
            errores.append(f'{codigo}: Quantity')
        if lote_automatico and a.get('BaseLineNumber') != b.get('BaseLineNumber'):
            errores.append(f'{codigo}: BaseLineNumber')
    if len(recibidos) != len(esperada.get('BatchNumbers', [])):
        errores.append('Cantidad de lotes SAP')
    return errores


def diferencias_elaboracion(documento, payload):
    """Compara con OBTN, donde queda la fecha tras las reglas posteriores de SAP."""
    from apps.home import sap_di_api
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1:
        return []  # verificar() ya rechaza un ingreso sin la línea esperada.
    esperada = payload['DocumentLines'][0]
    lotes = [b for b in esperada.get('BatchNumbers', []) if b.get('ManufacturingDate')]
    if not lotes:
        return []
    codigos = [lote['BatchNumber'] for lote in lotes]
    try:
        filas = sap_di_api._rows(
            'SELECT "ItemCode", "DistNumber", "MnfDate" FROM "OBTN" '
            f'WHERE "ItemCode" = ? AND "DistNumber" IN ({", ".join("?" for _ in codigos)})',
            [esperada['ItemCode'], *codigos],
            empresa_id=2,
        )
    except Exception:
        return [dict(lote=lote['BatchNumber'],
                     enviada=str(lote.get('ManufacturingDate') or '')[:10] or 'Sin fecha',
                     grabada=None, motivo='No fue posible consultar la fecha grabada en OBTN.')
                for lote in lotes]
    recibidos = {fila['DistNumber']: fila for fila in filas}
    diferencias = []
    for enviado in lotes:
        grabado = recibidos.get(enviado['BatchNumber'])
        if grabado is None:
            diferencias.append(dict(lote=enviado['BatchNumber'],
                enviada=str(enviado.get('ManufacturingDate') or '')[:10] or 'Sin fecha',
                grabada=None, motivo='No se encontró el lote en OBTN para verificar su elaboración.'))
            continue
        fecha_enviada = str(enviado.get('ManufacturingDate') or '')[:10]
        fecha_grabada = str(grabado.get('MnfDate') or '')[:10]
        if fecha_enviada != fecha_grabada:
            diferencias.append({
                'lote': enviado['BatchNumber'],
                'enviada': fecha_enviada or 'Sin fecha',
                'grabada': fecha_grabada or 'Sin fecha',
            })
    return diferencias


def validar_cierre(citacion):
    from apps.home import views
    from apps.home.models import OPERACION_PLANTA_LOG
    if views.obtener_paso_activo_operacion(citacion)[0] != views.PASO_AUTORIZAR_SALIDA:
        raise ValueError('El ingreso solo corresponde a Autorizar salida.')
    if aplica_trasvasije(citacion):
        borrador_sbh.sal_confirmado(citacion)
        return
    if not OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO='Pesaje Salida',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).exists():
        raise ValueError('Debe confirmar Pesaje Salida antes de contabilizar.')
    dato = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
    metadata = views._leer_metadata_ticket_dato(dato)
    if not dato or metadata.get('tipo_ticket') != 'SAL' or metadata.get('paso_operacion') != 'Pesaje Salida':
        raise ValueError('Falta el ticket confirmado de Pesaje Salida.')
    if not sap.get_exit_weight_from_citation(citacion):
        raise ValueError('Falta el peso neto real confirmado.')


def construir_borrador(citacion):
    preview = sap.build_goods_receipt_draft_preview(citacion,
        origen_cantidad=sap.ORIGEN_CANTIDAD_PESO_GUIA, lotes_locales=True)
    if preview.get('errors') or not preview.get('payload'):
        raise ValueError('; '.join(preview.get('errors') or ['Faltan datos del borrador.']))
    payload = deepcopy(preview['payload'])
    for linea in payload['DocumentLines']:
        linea.pop('BatchNumbers', None)
    return payload


def generar_borrador_por_calidad(citacion, usuario):
    if not requiere_calidad_planta(citacion) or not calidad_planta_aprobada(citacion):
        return {'success': True, 'skipped': True, 'reason': 'calidad_no_aprobada'}
    return _generar_borrador_documental(citacion, usuario, 'calidad')


def generar_borrador_en_resultado(citacion, usuario):
    from apps.home import views
    if not calidad_opcional(citacion) or not views.puede_crear_borrador_resultado(usuario):
        raise ValueError('Solo Asistente C/D puede crear este borrador SAP.')
    return _generar_borrador_documental(citacion, usuario, 'resultado')


def _generar_borrador_documental(citacion, usuario, accion):
    registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    try:
        if registro:
            _validar_destino_registro(citacion, registro)
            if registro.preparacion.get('borrador_estado') == 'CONFIRMADO' and registro.preparacion.get('borrador_docentry'):
                return {'success': True, 'reused': True, 'status': {'sent': True,
                    'docentry': registro.preparacion['borrador_docentry'],
                    'docnum': registro.preparacion.get('borrador_docnum')}}
        if not confirmacion_documental_vigente(citacion, registro):
            raise ValueError('Confirme el estanque y los documentos vigentes antes de crear el borrador SAP.')
        if registro.preparacion.get('borrador_estado', 'NUEVO') == 'NUEVO':
            preparar(citacion, accion)
            registro.refresh_from_db()
        resultado = generar_borrador(citacion, usuario, registro.preparacion.get('token'))
    except Exception as exc:
        # Conservar también los fallos previos al envío para el siguiente intento.
        if registro:
            with transaction.atomic():
                actual = INGRESO_SAP_SBH.objects.select_for_update().get(pk=registro.pk)
                if actual.preparacion.get('borrador_estado') != 'CONFIRMADO':
                    mensaje = (str(exc) if isinstance(exc, (ValueError, ValidationError))
                               else actual.preparacion.get('borrador_error') or 'No fue posible crear o verificar el borrador SAP.')
                    actual.preparacion['borrador_error'] = mensaje
                    actual.save(update_fields=['preparacion', 'actualizado'])
        raise
    return {'success': True, 'reused': bool(resultado.get('reused')), 'status': {
        'sent': resultado['estado'] == 'CONFIRMADO', 'docentry': resultado.get('docentry'),
        'aviso_transporte': resultado['aviso_transporte'],
        'docnum': resultado.get('docnum'),
    }}


def verificar_duplicados_borrador(client, registro, payload):
    filtro_ingreso = _filtro_referencia(payload) + f" or Comments eq 'TerraView SBH ingreso {registro.clave}'"
    proveedor = str(payload.get('CardCode') or '').strip().replace("'", "''")
    prefijo = str(payload.get('FolioPrefixString') or '').strip().replace("'", "''")
    folio = payload.get('FolioNumber')
    if proveedor and prefijo and str(folio).isdigit():
        filtro_guia = f"CardCode eq '{proveedor}' and FolioPrefixString eq '{prefijo}' and FolioNumber eq {int(folio)}"
        filtro_ingreso += f' or ({filtro_guia})'
        filtros = [("Drafts", f"DocObjectCode eq 'oPurchaseDeliveryNotes' and ({filtro_guia})"),
                   ("PurchaseDeliveryNotes", filtro_ingreso)]
    else:
        filtros = [("PurchaseDeliveryNotes", filtro_ingreso)]
    for entidad, filtro in filtros:
        consulta = client.get_json(f'{entidad}?$select=DocEntry&$filter={filtro}&$top=2',
                                   'Verificar duplicados antes de crear borrador SBH')
        encontrados = consulta.get('value')
        if not isinstance(encontrados, list):
            raise ValueError('No se pudo verificar si existen documentos SAP duplicados.')
        if encontrados or consulta.get('odata.nextLink') or consulta.get('@odata.nextLink'):
            raise ValueError('Existe un documento SAP con la misma guía o referencia. Concilie antes de crear otro borrador.')


def _persistir_verificacion_borrador(citacion, registro):
    if calidad_opcional(citacion):
        # El intento original y una conciliación por referencia pueden solaparse.
        # Ninguno puede degradar una lectura ya verificada por el otro.
        INGRESO_SAP_SBH.objects.filter(pk=registro.pk).exclude(
            preparacion__borrador_estado='CONFIRMADO',
        ).update(preparacion=registro.preparacion, actualizado=timezone.now())
    else:
        registro.save(update_fields=['preparacion', 'actualizado'])


def generar_borrador(citacion, usuario, token):
    if connection.in_atomic_block:
        raise ValueError('El borrador requiere persistir el intento antes de SAP.')
    if not revision_habilitada(citacion):
        raise ValueError('Se requiere Recepcion Estanque SBH.')
    from apps.home import views
    from apps.home.services import saldo_peso_guia
    if calidad_opcional(citacion) and not views.puede_crear_borrador_resultado(usuario):
        raise ValueError('Solo Asistente C/D puede crear este borrador SAP.')
    registro_previo = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
    if (registro_previo and not registro_previo.docentry
            and registro_previo.preparacion.get('borrador_estado', 'NUEVO') == 'NUEVO'
            and not sap.get_goods_receipt_draft_guide_status(citacion).get('sent')):
        datos_saldo, error_saldo = saldo_peso_guia.validar(citacion, usuario, views.obtener_peso_informado_guia(citacion), 'kg')
        if error_saldo:
            raise saldo_peso_guia.SaldoGuiaError(error_saldo, datos_saldo)
    with transaction.atomic():
        citacion = _bloquear_citacion_borrador(citacion, envio=True)
        r = INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=citacion)
        if r.docentry or r.payload:
            raise ValueError('Existe un ingreso histórico. Requiere conciliación; no cree otro borrador.')
        _validar_destino_registro(citacion, r)
        p = r.preparacion
        if p.get('borrador_docentry') and p.get('borrador_estado') == 'CONFIRMADO':
            return {**presentacion(citacion), 'reused': True}
        historico = {} if calidad_opcional(citacion) else sap.get_goods_receipt_draft_guide_status(citacion)
        if historico.get('sent') and historico.get('docentry') and not p.get('borrador_docentry'):
            p.update(borrador_docentry=historico['docentry'], borrador_estado='CONFIRMADO', borrador_docnum=historico.get('docnum'))
            r.save(update_fields=['preparacion','actualizado'])
            return {**presentacion(citacion), 'reused': True}
        nuevo = p.get('borrador_estado', 'NUEVO') == 'NUEVO'
        if calidad_opcional(citacion) and not nuevo and not p.get('borrador_payload'):
            raise ValueError('Falta la referencia para conciliar el envío SAP en curso.')
        if nuevo:
            if not confirmacion_documental_vigente(citacion, r) or not token or token != p.get('token'):
                raise ValueError('Confirme destino y revise una nueva vista previa del borrador.')
            payload = construir_borrador(citacion)
            payload['Reference2'] = sap.referencia_recepcion_sbh(citacion)
            if payload['DocumentLines'][0].get('WarehouseCode') != validar_estanque_confirmado(citacion, r):
                raise ValueError('La bodega SAP difiere del estanque confirmado. Concilie antes de enviar.')
            if huella(payload) != token:
                raise ValueError('Los datos cambiaron. Revise una nueva vista previa.')
            p.pop('borrador_recorte_transporte', None)
            p['borrador_payload'] = payload
            p['borrador_estado'] = 'ENVIANDO'
            r.save(update_fields=['preparacion','actualizado'])
    client = None
    post_iniciado = False
    try:
        client = SapServiceLayerClient(load_config(citacion.EP_NID_id, for_write=True))
        client.login()
        reutilizado = bool(p.get('borrador_docentry'))
        if p.get('borrador_docentry'):
            doc = {'DocEntry': p['borrador_docentry'], 'DocNum': p.get('borrador_docnum')}
        else:
            filtro = _filtro_referencia(p['borrador_payload'])
            if nuevo:
                # Un borrador creado antes del cambio puede seguir abierto en SAP.
                filtro += f" or Comments eq 'TerraView SBH borrador {r.clave}'"
            consulta = client.get_json("Drafts?$select=DocEntry,DocNum&$filter=" + filtro, 'Conciliar borrador SBH')
            existentes = consulta.get('value')
            if not isinstance(existentes, list):
                raise ValueError('No se pudo verificar si existe un borrador con la referencia SAP.')
            if len(existentes) > 1 or consulta.get('odata.nextLink') or consulta.get('@odata.nextLink'):
                raise ValueError('Varios borradores coinciden. Requiere conciliación.')
            if existentes:
                doc = existentes[0]
                reutilizado = True
            elif nuevo:
                verificar_duplicados_borrador(client, r, p['borrador_payload'])
                payload, recorte = sbh_transporte.preparar_nombre_sap(p['borrador_payload'], citacion.EP_NID_id)
                p.pop('borrador_error_longitud', None)
                if recorte:
                    p.update(borrador_payload=payload, borrador_recorte_transporte=recorte)
                    # La conciliación debe conocer el POST exacto aunque se pierda la respuesta.
                    r.save(update_fields=['preparacion', 'actualizado'])
                post_iniciado = True
                respuesta = client.post_draft(p['borrador_payload'])
                doc = respuesta.get('data') or {}
            else:
                raise ValueError('Resultado incierto: concilie el borrador antes de otro POST.')
        if not doc.get('DocEntry'):
            raise ValueError('Respuesta sin DocEntry. No repita el envío.')
        p.update(borrador_docentry=doc['DocEntry'], borrador_docnum=doc.get('DocNum'))
        r.preparacion = p
        _persistir_verificacion_borrador(citacion, r)
        guardado = client.get_json(f"Drafts({int(doc['DocEntry'])})", 'Verificar borrador SBH')
        p['borrador_respuesta'] = guardado
        if str(guardado.get('DocEntry')) != str(doc['DocEntry']):
            raise ValueError('SAP devolvió un DocEntry distinto. Concilie antes de avanzar.')
        sbh_transporte.verificar_borrador(guardado, p['borrador_payload'])
        if any(l.get('BatchNumbers') for l in guardado.get('DocumentLines', [])):
            raise ValueError('El borrador contiene lotes inesperados.')
        errores = verificar(guardado, p['borrador_payload'])
        if not _coincide_referencia(guardado, p['borrador_payload']):
            if (nuevo and reutilizado and not guardado.get('Reference2')
                    and guardado.get('Comments') == f'TerraView SBH borrador {r.clave}'):
                # Se recupero el POST anterior por UUID. Conservar su identidad historica.
                p['borrador_payload'].pop('Reference2', None)
                p['borrador_payload']['Comments'] = guardado['Comments']
            else:
                errores.append('Referencia del borrador')
        if errores:
            raise ValueError('Borrador sin verificar: ' + '; '.join(errores))
        p.update(borrador_estado='CONFIRMADO', borrador_respuesta=guardado,
                 borrador_docnum=guardado.get('DocNum'), borrador_error='')
        p.pop('borrador_diferencias_transporte', None)
        p.pop('borrador_error_longitud', None)
    except sbh_transporte.LongitudTransporteError as exc:
        # La longitud se comprueba antes del POST. El intento conserva su referencia y puede repetirse.
        p.update(borrador_estado='NUEVO', borrador_error=str(exc), borrador_error_longitud=True)
        raise
    except Exception as exc:
        # Una consulta fallida antes del POST puede repetirse con la misma referencia.
        # Una escritura iniciada o un documento localizado requiere conciliación.
        estado_error = 'NUEVO' if nuevo and not post_iniciado and not p.get('borrador_docentry') else 'INCIERTO'
        p.update(borrador_estado=estado_error, borrador_error=str(exc))
        if isinstance(exc, sbh_transporte.VerificacionTransporteError):
            p['borrador_diferencias_transporte'] = exc.campos
        raise
    finally:
        r.preparacion = p
        _persistir_verificacion_borrador(citacion, r)
        if client:
            client.logout()
    return {**presentacion(citacion), 'reused': reutilizado}


def _verificar_vinculo_conversion(draft_id, docentry, payload):
    from apps.home import sap_di_api

    get_sap_company_db(2)
    campo = _campo_referencia(payload)
    columna = 'Ref2' if campo == 'Reference2' else 'Comments'
    filas = sap_di_api._rows(
        'SELECT P."DocEntry", P."draftKey", P."CANCELED", P."Comments", P."Ref2", D."DocStatus" '
        'FROM "OPDN" P LEFT JOIN "ODRF" D ON D."DocEntry" = P."draftKey" '
        'WHERE P."draftKey" = ? OR P."DocEntry" = ?',
        [int(draft_id), int(docentry)],
        empresa_id=2,
    )
    if len(filas) != 1:
        raise ValueError('El ingreso vinculado al borrador no está disponible o es ambiguo.')
    fila = filas[0]
    if (fila['DocEntry'] != int(docentry) or fila['draftKey'] != int(draft_id)
            or fila['CANCELED'] != 'N' or fila['DocStatus'] != 'C' or fila.get(columna) != payload[campo]):
        raise ValueError('El ingreso SAP no coincide con el borrador cerrado y la referencia del cierre.')


def _condiciones_comerciales(client, payload):
    lineas = payload.get('DocumentLines') or []
    if len(lineas) != 1 or lineas[0].get('BaseType') != 22:
        raise ValueError('Falta la línea de pedido base para verificar la valorización.')
    destino = lineas[0]
    pedido = client.get_json(f'PurchaseOrders({int(destino["BaseEntry"])})', 'Condiciones comerciales del pedido SBH')
    origenes = [l for l in pedido.get('DocumentLines', []) if l.get('LineNum') == destino.get('BaseLine')]
    if len(origenes) != 1 or origenes[0].get('ItemCode') != destino.get('ItemCode'):
        raise ValueError('La línea comercial no coincide con el pedido base autorizado.')
    esperado = valorizacion.condiciones(pedido, origenes[0], destino['Quantity'])
    esperado['referencias'] = {campo: destino.get(campo) for campo in ('BaseType', 'BaseEntry', 'BaseLine', 'ItemCode')}
    return esperado


def _verificar_comerciales(documento, esperado, *, neto=True):
    errores = valorizacion.diferencias(documento, esperado, neto=neto)
    if errores:
        raise ValueError('Valorización SAP distinta de la autorizada: ' + '; '.join(errores))


@transaction.atomic
def habilitar_reintento_cierre_conciliado(citacion, usuario, motivo):
    """Intervencion administrativa: reabre un intento sin contabilizar ni crear documentos SAP."""
    from apps.home import views, sap_di_api

    if not (usuario.is_active and usuario.is_superuser and views._usuario_tiene_acceso_empresa(usuario, 2)):
        raise PermissionError('Solo un administrador de SBH puede habilitar un reintento conciliado.')
    motivo = str(motivo or '').strip()
    if not motivo:
        raise ValueError('Indique el motivo de la conciliacion administrativa.')
    EMPRESA.objects.select_for_update().get(pk=2)
    c = CITACION.objects.select_for_update().get(pk=citacion.pk, EP_NID_id=2)
    if not aplica_cierre(c) or c.CI_BARCHIVADO or not c.CI_BHABILITADO or c.CI_FFECHATERMINO:
        raise ValueError('La citacion no esta vigente para cierre definitivo SBH.')
    validar_cierre(c)
    peso_efectivo_kg(c)
    registro = INGRESO_SAP_SBH.objects.select_for_update().get(CI_NID=c)
    _validar_destino_registro(c, registro)
    draft_id = registro.preparacion.get('borrador_docentry')
    referencia = f'TerraView SBH ingreso {registro.clave}'
    referencia_actual = sap.referencia_recepcion_sbh(c)
    if (registro.estado != 'INCIERTO' or registro.docentry or not draft_id
            or (registro.payload.get('Comments') != referencia
                and registro.payload.get('Reference2') != referencia_actual)):
        raise ValueError('No existe un intento incierto sin ingreso y con borrador asociado que se pueda reintentar.')
    draft_id = int(draft_id)
    client = SapServiceLayerClient(load_config(c.EP_NID_id))
    try:
        client.login()
        consulta = client.get_json(
            "PurchaseDeliveryNotes?$select=DocEntry&$filter=" + _filtro_referencia(registro.payload),
            'Verificar ausencia de ingreso para reintento SBH')
        ingresos = consulta.get('value')
        if not isinstance(ingresos, list) or consulta.get('odata.nextLink') or consulta.get('@odata.nextLink'):
            raise ValueError('No se pudo verificar la ausencia de ingreso por referencia.')
        if ingresos:
            raise ValueError('Existe un ingreso SAP con esa referencia. Concilie su DocEntry antes de reintentar.')
        vinculados = sap_di_api._rows(
            'SELECT "DocEntry", "draftKey" FROM "OPDN" WHERE "draftKey" = ? OR "Comments" = ? OR "Ref2" = ?',
            [draft_id, referencia, referencia_actual], empresa_id=2,
        )
        if not isinstance(vinculados, list):
            raise ValueError('No se pudo verificar la ausencia de ingreso por borrador.')
        if vinculados:
            raise ValueError('Existe un ingreso vinculado al borrador. Concilie su DocEntry antes de continuar.')
        draft = client.get_json(f'Drafts({draft_id})', 'Verificar borrador abierto para reintento SBH')
        recuperacion_40397 = c.pk == 40397 and 'recuperacion_sbh_importacion_v1' in registro.preparacion
        if recuperacion_40397:
            from . import recuperacion_sbh
            recuperacion_sbh.validar_draft(registro, draft, cliente=client)
        if (str(draft.get('DocEntry')) != str(draft_id) or draft.get('DocumentStatus') != 'bost_Open'
                or str(draft.get('DocObjectCode')) not in ('20', 'oPurchaseDeliveryNotes')):
            raise ValueError('El borrador asociado no esta abierto. Concilie antes de reintentar.')
        if any(str(draft.get(campo) or '') != str(registro.payload.get(campo) or '')
               for campo in ('CardCode', 'FolioPrefixString', 'FolioNumber')):
            raise ValueError('El borrador no coincide con la guia y el proveedor del intento.')
        lineas = draft.get('DocumentLines') or []
        esperadas = registro.payload.get('DocumentLines') or []
        if (len(lineas) != 1 or len(esperadas) != 1 or any(
                lineas[0].get(campo) != esperadas[0].get(campo)
                for campo in ('ItemCode', 'BaseType', 'BaseEntry', 'BaseLine', 'WarehouseCode'))):
            raise ValueError('El borrador no coincide con la linea original del intento.')
        # El viaje es la fuente del transportista. No se altera el POST historico.
        transporte = registro.payload if aplica_trasvasije(c) else sbh_transporte.cabecera(c)
        if not aplica_trasvasije(c):
            sbh_transporte.aplicar_recorte_borrador(transporte, registro.preparacion)
        if recuperacion_40397:
            transporte = recuperacion_sbh.transporte_previo(registro, draft, transporte)
        sbh_transporte.verificar_borrador(draft, transporte)
    finally:
        client.logout()
    historial = list(registro.preparacion.get('historial_cierre') or [])
    historial.append({
        'fecha_iso': timezone.now().isoformat(), 'usuario_id': usuario.pk,
        'uuid': str(registro.clave), 'borrador_docentry': draft_id,
        'fase': 'conciliacion_manual_sin_ingreso', 'resultado': 'REINTENTO_HABILITADO',
        'estado_anterior': registro.estado, 'error': registro.error, 'motivo': motivo,
        'payload': deepcopy(registro.payload), 'docentry': None,
        'evidencia': {'ingresos_por_referencia': [], 'ingresos_por_borrador': [],
                      'estado_borrador': draft['DocumentStatus'],
                      'transportista_verificado': draft.get('U_NXNombreTransporte')},
    })
    registro.preparacion['historial_cierre'] = historial
    registro.estado = 'ERROR'
    registro.error = 'Conciliacion sin ingreso confirmada. Reintento del mismo borrador habilitado.'
    registro.save(update_fields=['estado', 'error', 'preparacion', 'actualizado'])
    return {'intento_id': registro.pk, 'borrador_docentry': draft_id, 'estado': registro.estado}


def registrar(citacion, usuario, *, cierre=False, preview_token=None, solo_conciliar=False):
    trasvasije = aplica_trasvasije(citacion)
    if not (aplica(citacion) or trasvasije):
        return {'success': False, 'message': 'El ingreso no corresponde al cierre definitivo de recepción SBH.'}
    if not cierre:
        return {'success': False, 'message': 'El ingreso definitivo se registra únicamente al Autorizar salida con Pesaje Salida confirmado.'}
    if connection.in_atomic_block:
        raise ValueError('El ingreso SAP requiere persistir el intento fuera de la transición local.')
    config = load_config(citacion.EP_NID_id, for_write=True)
    client = SapServiceLayerClient(config)
    envio_iniciado = False
    sesion_iniciada = False
    fase = 'validacion_local'
    patch_http = None
    conversion_http = None
    docentry_conocido = None
    documento = None
    esperado_valorizacion = None
    aviso_saldo = ''
    try:
        with transaction.atomic():
            # Serializa también la selección del correlativo entre citaciones.
            EMPRESA.objects.select_for_update().get(pk=2)
            c = CITACION.objects.select_for_update().get(pk=citacion.pk)
            if c.CI_BARCHIVADO or not c.CI_BHABILITADO or c.CI_FFECHATERMINO:
                raise ValueError('La citación ya no está vigente.')
            if RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=c, RCO_CESTADO='RECHAZADO').exists():
                raise ValueError('Calidad rechazó esta recepción.')
            intento, _ = INGRESO_SAP_SBH.objects.get_or_create(CI_NID=c, defaults={'clave': uuid.uuid4()})
            docentry_conocido = intento.docentry
            _validar_destino_registro(c, intento)
            intento.preparacion.setdefault('destino_sap', sap_destination(c.EP_NID_id))
            verificacion_comercial = intento.preparacion.get('verificacion_valorizacion') or {}
            if (intento.estado == 'CONFIRMADO' and verificacion_comercial.get('verificada')
                    and str(verificacion_comercial.get('docentry')) == str(intento.docentry)):
                if trasvasije and not trasvasije_verificado(c):
                    return {'success': False, 'docentry': intento.docentry,
                            'message': 'El ingreso definitivo ya existe, pero cambió el SAL o su referencia. Concilie antes de autorizar.'}
                aviso_saldo = intento.preparacion.get('aviso_saldo_cierre')
                return {'success': True, 'docentry': intento.docentry, 'reused': True,
                        **({'aviso_saldo': aviso_saldo} if aviso_saldo else {}),
                        'advertencias_fechas': _advertencias_fechas(intento)}
            nuevo = intento.estado in ('NUEVO', 'ERROR') and not intento.docentry
            draft_trasvasije = None
            if trasvasije:
                validate_citation_destination(c)
                draft_trasvasije = sap.get_goods_receipt_draft_guide_status(c)
                try:
                    draft_id, _ = borrador_sbh.referencia(c, draft_trasvasije)
                except ValueError as exc:
                    raise ValueError(f'Concilie el borrador SAP asociado a Trasvasije. {exc}') from exc
                asociado = intento.preparacion.get('borrador_docentry')
                if asociado and int(asociado) != draft_id:
                    raise ValueError('El borrador confirmado cambió. Concilie antes del cierre de Trasvasije.')
                creacion = intento.preparacion.get('borrador_payload')
                if creacion and creacion != draft_trasvasije['request_json']:
                    raise ValueError('El registro de creación del borrador cambió. Concilie antes del cierre de Trasvasije.')
                intento.preparacion.update(flujo_cierre=FLUJO_CIERRE_TRASVASIJE, borrador_docentry=draft_id,
                                           borrador_payload=deepcopy(draft_trasvasije['request_json']))
                referencia_trasvasije = intento.payload or {'Reference2': sap.referencia_recepcion_sbh(c)}
                vinculado = _ingreso_vinculado_trasvasije(draft_id, referencia_trasvasije)
                if vinculado:
                    if not intento.payload or (intento.docentry and intento.docentry != vinculado):
                        raise ValueError(f'Ingreso vinculado #{vinculado} requiere conciliación del intento y del borrador.')
                    docentry_conocido = vinculado
                    intento.docentry = vinculado
                    nuevo = False
                    intento.save(update_fields=['docentry', 'preparacion', 'actualizado'])
                elif intento.estado == 'INCIERTO' and not intento.docentry and not solo_conciliar:
                    historial = intento.preparacion.get('historial_cierre') or []
                    # Si la falla ocurrió antes de convertir, un nuevo PATCH al mismo
                    # Draft es seguro tras verificar la ausencia de ingreso definitivo.
                    nuevo = bool(historial and historial[-1].get('fase') in {
                        'conciliacion', 'validacion_comercial', 'patch_borrador', 'verificacion_borrador',
                        'conciliacion_previa_conversion',
                    })
            conciliar_antes = (intento.preparacion.get('lote_automatico_cierre')
                              or (intento.estado == 'ERROR' and intento.preparacion.get('borrador_docentry')
                                  and apertura.requisito(c, solo_planificacion=True) is False))
            if nuevo and conciliar_antes and intento.payload:
                # Un ingreso ya materializado ocupa su código en OBTN. Conciliar
                # primero evita reconstruirlo o tratar su propio lote como ajeno.
                client.login()
                sesion_iniciada = True
                existentes = _buscar_ingresos(client, intento.payload, 'Conciliacion previa del lote automatico SBH')
                if existentes:
                    docentry_conocido = int(existentes[0]['DocEntry'])
                    intento.docentry = docentry_conocido
                    intento.save(update_fields=['docentry', 'actualizado'])
                    nuevo = False
            if solo_conciliar and (nuevo or not intento.payload or not intento.preparacion.get('borrador_docentry')):
                raise ValueError('No hay un intento de cierre pendiente que se pueda conciliar.')
            if not intento.preparacion.get('borrador_docentry') and intento.docentry:
                raise ValueError('Ingreso histórico de prueba: requiere conciliación manual. No se modificará.')
            if nuevo:
                validar_cierre(c)
                draft = draft_trasvasije if trasvasije else sap.get_goods_receipt_draft_guide_status(c)
                if not draft.get('docentry'):
                    raise ValueError('Falta el borrador SAP asociado. No se creará un ingreso paralelo.')
                asociado = intento.preparacion.get('borrador_docentry')
                if asociado and int(asociado) != int(draft['docentry']):
                    raise ValueError('El borrador SAP de la guia difiere del DocEntry asociado. Concilie antes del cierre.')
                intento.preparacion['borrador_docentry'] = draft['docentry']
                requisito = apertura.requisito(c, solo_planificacion=True)
                if requisito is None:
                    raise ValueError('Planificación debe indicar si requiere apertura de lote.')
                if intento.preparacion.get('lote_automatico_cierre') and not lote_automatico_sin_apertura(c, requisito):
                    raise ValueError('La variante del cierre con lote automático cambió. Concilie antes de continuar.')
                if trasvasije:
                    if requisito is not False:
                        raise ValueError('La modalidad de apertura de lote cambió. Concilie antes de continuar.')
                    # Guarda el vínculo dentro de la misma transacción que reserva el lote.
                    intento.save(update_fields=['preparacion', 'actualizado'])
                    if not sesion_iniciada:
                        client.login()
                        sesion_iniciada = True
                    intento.payload = _construir_trasvasije(c, intento, draft, client)
                    linea = intento.payload['DocumentLines'][0]
                    _validar_lote_automatico(linea)
                    intento.preparacion['lote_automatico_cierre'] = {
                        'identidad': _identidad_lote_automatico(intento, linea),
                        'batch_number': linea['BatchNumbers'][0]['BatchNumber'],
                        'batch_numbers': deepcopy(linea['BatchNumbers']),
                        'cantidad': str(linea['Quantity']), 'nomenclatura': nombres.VERSION, 'usuario_id': usuario.pk,
                    }
                else:
                    codigos = None
                    avisos_saldo = []
                    if requisito:
                        detalle = apertura.detalle_con_sui_comun(c, apertura.cargar(c), obligatorio=True)
                        preparada = intento.preparacion.get('lotes_cierre') or {}
                        if not preparada.get('confirmacion_peso') or preparada.get('fuentes') != _fuentes_cierre(c, intento):
                            raise ValueError('Prepare nuevamente los lotes SAP y confirme el uso del peso de romana con el ticket y detalle vigentes.')
                        cantidad, unidad = _cantidad_validada(c, peso_efectivo_kg(c, intento), intento)
                        ajuste = _ajuste_lotes_cierre(c, intento, detalle, cantidad, unidad)
                        if ajuste['pendiente'] or preparada.get('token') != huella({'fuentes': preparada['fuentes'], 'ajuste': ajuste}):
                            raise ValueError('La distribución cambió. Confirme nuevamente el peso de romana.')
                        codigos = [lote['BatchNumber'] for lote in preparada['batch_numbers']]
                    intento.payload = construir(c, codigos_candidatos=codigos, final=True,
                                                 requiere_apertura=requisito, avisos_saldo=avisos_saldo)
                    if requisito and intento.payload['DocumentLines'][0].get('BatchNumbers') != preparada['batch_numbers']:
                        raise ValueError('Los lotes preparados cambiaron. Prepare nuevamente los lotes SAP.')
                    intento.preparacion['aviso_saldo_cierre'] = ' '.join(avisos_saldo)
                    linea = intento.payload['DocumentLines'][0]
                    if lote_automatico_sin_apertura(c, requisito) and len(linea.get('BatchNumbers') or []) == 1:
                        _validar_lote_automatico(linea)
                        intento.preparacion['lote_automatico_cierre'] = {
                            'identidad': _identidad_lote_automatico(intento, linea),
                            'batch_number': linea['BatchNumbers'][0]['BatchNumber'],
                            'batch_numbers': deepcopy(linea['BatchNumbers']),
                            'cantidad': str(linea['Quantity']),
                            'nomenclatura': nombres.VERSION,
                            'usuario_id': usuario.pk,
                        }
                    elif intento.preparacion.get('lote_automatico_cierre'):
                        raise ValueError('La gestión de lotes del artículo cambió. Concilie el lote reservado antes de continuar.')
                intento.payload.pop('Comments', None)
                intento.payload['Reference2'] = sap.referencia_recepcion_sbh(c)
                if not trasvasije:
                    sbh_transporte.aplicar_recorte_borrador(intento.payload, intento.preparacion)
                    validar_destino(c, intento.payload)
                    sal = borrador_sbh.sal_confirmado(c)
                    sap.incluir_ticket_sal(intento.payload['DocumentLines'][0], sal['folio'])
                    intento.preparacion['sal_confirmado'] = sal
                intento.estado, intento.error = 'ENVIANDO', ''
                intento.save()
        aviso_saldo = intento.preparacion.get('aviso_saldo_cierre', '')
        envio_iniciado = nuevo
        fase = 'conciliacion'
        if not sesion_iniciada:
            client.login()
        encontrados = _buscar_ingresos(client, intento.payload, 'Conciliacion de ingreso SBH')
        if encontrados and intento.docentry and int(encontrados[0]['DocEntry']) != int(intento.docentry):
            raise ValueError('La referencia corresponde a otro DocEntry. Concilie antes de continuar.')
        if intento.docentry:
            docentry = intento.docentry
        elif encontrados:
            docentry = encontrados[0]['DocEntry']
        elif not nuevo:
            raise ValueError('Resultado SAP incierto: no se encontró el ingreso. Conciliar antes de permitir otro POST.')
        else:
            draft_id = int(intento.preparacion['borrador_docentry'])
            draft = client.get_json(f'Drafts({draft_id})', 'Borrador previo al cierre SBH')
            if draft.get('DocumentStatus') != 'bost_Open':
                raise ValueError('El borrador ya no está abierto. Conciliar antes de reintentar.')
            if trasvasije and (sap._clean_int(draft.get('DocEntry')) != draft_id
                    or str(draft.get('DocObjectCode', '20')) not in ('20', 'oPurchaseDeliveryNotes')):
                raise ValueError('SAP devolvió un documento distinto del borrador de recepción confirmado. Concilie.')
            if any(batch.get('U_FolioSerna') for line in draft.get('DocumentLines', [])
                   for batch in line.get('BatchNumbers', [])):
                raise ValueError('El borrador contiene un folio Sernapesca manual; no se modificará.')
            lineas_borrador = draft.get('DocumentLines') or []
            linea_final = intento.payload['DocumentLines'][0]
            if (len(lineas_borrador) != 1 or any(
                lineas_borrador[0].get(campo) != linea_final.get(campo)
                for campo in (('ItemCode', 'BaseType', 'BaseEntry', 'BaseLine', 'WarehouseCode', 'UoMCode')
                              if trasvasije else ('ItemCode', 'BaseEntry', 'BaseLine', 'WarehouseCode'))
            )):
                raise ValueError('La línea o bodega del borrador ya no coincide con el pedido confirmado. Concilie antes de cerrar.')
            if intento.preparacion.get('lote_automatico_cierre'):
                _validar_lote_automatico(linea_final)
                existentes = lineas_borrador[0].get('BatchNumbers') or []
                if (lineas_borrador[0].get('LineNum', 0) != linea_final.get('LineNum', 0)
                        or (existentes and [b.get('BatchNumber') for b in existentes]
                            != [linea_final['BatchNumbers'][0]['BatchNumber']])):
                    raise ValueError('El borrador tiene otra asignación de lotes. Concilie antes del cierre automático.')
            transporte = intento.payload
            recuperado = 'recuperacion_sbh_importacion_v1' in intento.preparacion
            if recuperado:
                from . import recuperacion_sbh as recuperacion
                recuperacion.vigente(intento)
                numero = recuperacion.validar_draft(intento, draft, cliente=client)
                if linea_final.get('LineNum') != numero:
                    raise ValueError('Cambió el LineNum conciliado. Detenga el cierre.')
                transporte = recuperacion.transporte_previo(intento, draft, transporte)
            if trasvasije:
                sbh_transporte.verificar_compatibilidad(draft, intento.payload)
            else:
                sbh_transporte.verificar_borrador(draft, transporte)
            actualizacion = deepcopy(intento.payload)
            if recuperado:
                actualizacion['DocumentLines'][0]['LineNum'] = numero
            actualizacion.pop('Series', None)
            actualizacion.pop('Comments', None)
            # Un PATCH sobre un borrador previo conserva el comentario almacenado en SAP.
            if draft.get('Reference2') and draft['Reference2'] != actualizacion.get('Reference2'):
                raise ValueError('El borrador tiene otra referencia SAP. Concilie antes de continuar.')
            fase = 'validacion_comercial'
            esperado_valorizacion = _condiciones_comerciales(client, intento.payload)
            _verificar_comerciales(actualizacion, esperado_valorizacion, neto=False)
            intento.preparacion['valorizacion_esperada'] = esperado_valorizacion
            INGRESO_SAP_SBH.objects.filter(pk=intento.pk).update(preparacion=intento.preparacion)
            fase = 'patch_borrador'
            ya_actualizado = (trasvasije and not _errores_documento_trasvasije(draft, intento, borrador=True)
                              and not valorizacion.diferencias(draft, esperado_valorizacion))
            if not ya_actualizado:
                parche = client.patch_json(f'Drafts({draft_id})', actualizacion,
                    'Peso real y lotes al cierre SBH', headers={'B1S-ReplaceCollectionsOnPatch': 'true'})
                patch_http = parche.get('status_code')
            fase = 'verificacion_borrador'
            borrador_actualizado = (draft if ya_actualizado else
                client.get_json(f'Drafts({draft_id})', 'Verificar valorización del borrador SBH después del PATCH'))
            if recuperado:
                recuperacion.validar_draft(intento, borrador_actualizado, posterior=True)
            if not _coincide_referencia(borrador_actualizado, intento.payload):
                raise ValueError('El borrador no conserva la referencia del cierre. Concilie antes de convertir.')
            _verificar_comerciales(borrador_actualizado, esperado_valorizacion)
            sbh_transporte.verificar_borrador(borrador_actualizado, intento.payload)
            sap.verificar_ticket(borrador_actualizado, intento.payload)
            sal_intento = intento.preparacion.get('sal_confirmado')
            if sal_intento and borrador_sbh.sal_confirmado(citacion) != sal_intento:
                raise ValueError('Cambió el SAL durante la actualización. Concilie antes de convertir.')
            if trasvasije:
                errores = _errores_documento_trasvasije(borrador_actualizado, intento, borrador=True)
                if errores:
                    raise ValueError('Borrador pendiente de conciliación: ' + '; '.join(errores))
                vencimiento = resolver_vencimiento_trasvasije(
                    CITACION.objects.get(pk=citacion.pk), sap.get_goods_receipt_draft_guide_status(citacion), intento)
                if vencimiento.get('valor_sap') != linea_final.get('U_NXFlote') or vencimiento.get('error'):
                    raise ValueError('Cambió la fecha de vencimiento durante la actualización. Concilie antes de convertir.')
                intento.preparacion['verificacion_vencimiento_borrador'] = {
                    'fecha': vencimiento['fecha'], 'docentry': draft_id, 'fecha_iso': timezone.now().isoformat()}
            if (trasvasije or intento.preparacion.get('borrador_diferencias_transporte')
                    or intento.preparacion.get('borrador_estado') != 'CONFIRMADO'):
                intento.preparacion.update(borrador_estado='CONFIRMADO', borrador_error='', borrador_respuesta=borrador_actualizado)
                intento.preparacion.pop('borrador_diferencias_transporte', None)
                INGRESO_SAP_SBH.objects.filter(pk=intento.pk).update(preparacion=intento.preparacion)
            fase = 'conciliacion_previa_conversion' if trasvasije else 'conversion_borrador'
            vinculado = _ingreso_vinculado_trasvasije(draft_id, intento.payload) if trasvasije else None
            if vinculado:
                docentry = vinculado
            else:
                fase = 'conversion_borrador'
                if recuperado:
                    recuperacion.sin_ingreso(intento, client)
                respuesta = client.post_json('DraftsService_SaveDraftToDocument',
                    {'Document': {'DocEntry': draft_id}}, diagnostic_context='Contabilizar borrador SBH al cierre',
                    allow_no_content=True)
                conversion_http = respuesta['status_code']
                respuesta_docentry = (respuesta.get('data') or {}).get('DocEntry')
                if respuesta_docentry:
                    docentry_conocido = int(respuesta_docentry)
                    INGRESO_SAP_SBH.objects.filter(pk=intento.pk).update(docentry=docentry_conocido)
                fase = 'verificacion_ingreso'
                creados = _buscar_ingresos(client, intento.payload, 'Recuperar ingreso convertido')
                if len(creados) != 1:
                    raise ValueError('Conversión respondida; ingreso pendiente de conciliación. No repetir POST.')
                docentry = creados[0]['DocEntry']
                if docentry_conocido and int(docentry) != docentry_conocido:
                    raise ValueError('SAP informó referencias distintas del ingreso convertido. Concilie antes de continuar.')
        # Conservar el identificador antes de cualquier lectura o validación que
        # pueda fallar. Un documento materializado nunca habilita otro POST.
        docentry_conocido = int(docentry)
        INGRESO_SAP_SBH.objects.filter(pk=intento.pk).update(docentry=docentry_conocido)
        documento = client.get_json(f'PurchaseDeliveryNotes({int(docentry)})', 'Verificación del ingreso definitivo SBH')
        fase = 'verificacion_ingreso'
        esperado_valorizacion = (esperado_valorizacion or intento.preparacion.get('valorizacion_esperada')
                                 or _condiciones_comerciales(client, intento.payload))
        _verificar_comerciales(documento, esperado_valorizacion)
        sui_comun = None
        automatico = bool(intento.preparacion.get('lote_automatico_cierre'))
        if automatico:
            _validar_lote_automatico(intento.payload['DocumentLines'][0])
        if intento.payload['DocumentLines'][0].get('BatchNumbers') and not automatico:
            detalle_sui = apertura.detalle_con_sui_comun(citacion, apertura.cargar(citacion), obligatorio=True)
            sui_comun = detalle_sui['sui_comun']
        # El payload enviado es historico; se valida contra el SUI operativo comun
        # sin reescribir ese payload ni su intento anterior.
        errores = (_errores_documento_trasvasije(documento, intento) if trasvasije else
                   verificar(documento, intento.payload, sui_comun=sui_comun, lote_automatico=automatico))
        if not trasvasije and not _coincide_referencia(documento, intento.payload):
            errores.append('La referencia del ingreso no coincide.')
        if sap._clean_int(documento.get('DocEntry')) != docentry_conocido:
            errores.append('DocEntry del ingreso distinto del esperado.')
        if errores:
            raise ValueError('Ingreso creado, verificación pendiente: ' + '; '.join(errores))
        draft_id = intento.preparacion.get('borrador_docentry')
        if draft_id:
            _verificar_vinculo_conversion(draft_id, docentry, intento.payload)
        advertencias = diferencias_elaboracion(documento, intento.payload)
        preparacion = {**intento.preparacion, 'valorizacion_esperada': esperado_valorizacion,
            'verificacion_valorizacion': {'verificada': True, 'docentry': docentry,
                                        'fecha_iso': timezone.now().isoformat()}, 'verificacion_fechas': {
            'docentry': docentry, 'verificadas': not advertencias,
            'diferencias': advertencias, 'fecha_iso': timezone.now().isoformat(),
        }}
        INGRESO_SAP_SBH.objects.filter(pk=intento.pk).update(
            estado='CONFIRMADO', docentry=docentry, respuesta=documento,
            preparacion=preparacion, error='',
        )
        return {'success': True, 'docentry': docentry,
                **({'aviso_saldo': aviso_saldo} if aviso_saldo else {}),
                'advertencias_fechas': advertencias}
    except Exception as exc:
        mensaje = ' '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        # Un ingreso identificado conserva su DocEntry y queda pendiente de
        # revisión si falla una lectura o una verificación posterior.
        if envio_iniciado or docentry_conocido:
            respuesta_http = exc.response if isinstance(exc, HTTPError) else None
            codigo_http = respuesta_http.status_code if respuesta_http is not None else None
            error_sap = {}
            if respuesta_http is not None:
                try:
                    error_sap = respuesta_http.json().get('error') or {}
                except (ValueError, AttributeError):
                    pass
            codigo_sap = error_sap.get('code') if isinstance(error_sap, dict) else None
            detalle_sap = error_sap.get('message') if isinstance(error_sap, dict) else None
            if isinstance(detalle_sap, dict):
                detalle_sap = detalle_sap.get('value')
            if detalle_sap and str(detalle_sap) not in mensaje:
                mensaje += ': ' + str(detalle_sap)
            if intento.preparacion.get('lote_automatico_cierre'):
                lote = intento.payload['DocumentLines'][0]['BatchNumbers'][0]
                for campo in ('ManufacturingDate', 'ExpiryDate', 'U_ItemSerna', 'U_FolioSerna'):
                    if campo not in lote and campo.lower() in str(detalle_sap).lower():
                        mensaje += f' Falta una fuente definida para {campo}; no se generó un valor automático.'
            rechazo = ((fase in ('patch_borrador', 'conversion_borrador')
                        and codigo_http in (400, 401, 403, 404, 422) and codigo_sap is not None)
                       or (isinstance(exc, sbh_transporte.VerificacionTransporteError)
                           and fase in ('conciliacion', 'verificacion_borrador')))
            with transaction.atomic():
                registro = INGRESO_SAP_SBH.objects.select_for_update().get(pk=intento.pk)
                if trasvasije and registro.estado == 'CONFIRMADO':
                    return {'success': False, 'message': mensaje, 'docentry': registro.docentry,
                            **({'aviso_saldo': aviso_saldo} if aviso_saldo else {})}
                if registro.estado == 'ENVIANDO' or docentry_conocido:
                    prep = dict(registro.preparacion)
                    historial = list(prep.get('historial_cierre') or [])
                    entrada = {
                        'fecha_iso': timezone.now().isoformat(), 'usuario_id': usuario.pk,
                        'uuid': str(registro.clave), 'borrador_docentry': prep.get('borrador_docentry'),
                        'fase': fase, 'patch_http': patch_http, 'http': codigo_http if codigo_http is not None else conversion_http,
                        'codigo_sap': codigo_sap, 'error': mensaje, 'payload': registro.payload,
                        'resultado': 'RECHAZADO' if rechazo else 'INCIERTO',
                        'docentry': docentry_conocido,
                    }
                    anterior = historial[-1] if historial else {}
                    if not docentry_conocido or any(anterior.get(campo) != entrada.get(campo)
                                                   for campo in ('docentry', 'fase', 'error')):
                        historial.append(entrada)
                    prep['historial_cierre'] = historial
                    if isinstance(exc, sbh_transporte.VerificacionTransporteError) and rechazo:
                        prep.update(borrador_estado='INCIERTO', borrador_error=mensaje,
                                    borrador_diferencias_transporte=exc.campos,
                                    borrador_respuesta=borrador_actualizado if fase == 'verificacion_borrador' else draft)
                    if esperado_valorizacion:
                        prep['valorizacion_esperada'] = esperado_valorizacion
                    if docentry_conocido:
                        prep['verificacion_valorizacion'] = {'verificada': False, 'docentry': docentry_conocido,
                            'fecha_iso': timezone.now().isoformat(), 'error': mensaje}
                        registro.docentry = docentry_conocido
                        if documento is not None:
                            registro.respuesta = documento
                    if rechazo:
                        prep.pop('lotes_cierre', None)
                    registro.preparacion = prep
                    registro.estado = 'ERROR' if rechazo else 'INCIERTO'
                    registro.error = mensaje
                    registro.save(update_fields=['estado', 'error', 'preparacion', 'docentry', 'respuesta', 'actualizado'])
        return {'success': False, 'message': mensaje, 'docentry': docentry_conocido,
                **({'aviso_saldo': aviso_saldo} if aviso_saldo else {})}
    finally:
        client.logout()
