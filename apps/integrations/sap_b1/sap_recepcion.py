from __future__ import annotations

from apps.integrations.sap_b1.document_destination import citation_destination

import json
import logging
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from requests import HTTPError, RequestException

from apps.home.models import (
    CAMPO,
    CAMION_PATIO,
    CITACION,
    CITACION_DETALLE_OPERACIONAL,
    DATO_OPERACION,
    OPERACION_PLANTA_LOG,
)
from apps.home.phone_utils import split_legacy_phone
from apps.home import sap_recepcion_transferencia as transferencia_sbh
from apps.home.sap_di_api import HANA_IDENTIFIER_RE, SapDiApiError, _first_row, _load_config as load_hana_config
from apps.integrations.sap_b1.sap_config import SAP_ENV_QA, normalize_sap_environment, company_value, get_sap_company_db
from apps.integrations.sap_b1.service_layer_probe import (
    SapServiceLayerClient,
    SapServiceLayerProbeError,
    load_config,
)


PASO_PESAJE_SALIDA = "Pesaje Salida"
PASO_BORRADOR_SAP = "Borrador SAP"
LOG_BORRADOR_SAP_ENVIADO = "BORRADOR_SAP_ENVIADO"
LOG_BORRADOR_SAP_RECEPCION_ENVIO = "BORRADOR_SAP_RECEPCION_ENVIO"
LOG_BORRADOR_SAP_GUIA_ENVIO = LOG_BORRADOR_SAP_RECEPCION_ENVIO
LOG_BORRADOR_SAP_GUIA_ENVIO_LEGACY = "BORRADOR_SAP_GUIA_ENVIO"
LOG_UPDATE_SAP_RECEPCION_ENVIO = "UPDATE_SAP_RECEPCION_ENVIO"
LOG_UPDATE_SAP_RECEPCION_ERROR = "UPDATE_SAP_RECEPCION_ERROR"
LOG_PURCHASE_DELIVERY_NOTE_PROSESA_PISO_1 = "PURCHASE_DELIVERY_NOTE_PROSESA_PISO_1_ENVIO"


def resolver_bodega_virtual_prosesa():
    """Resuelve el almacén SAP intermedio sin depender de settings.py local/ignorado."""
    if hasattr(settings, 'BODEGA_VIRTUAL'):
        return str(settings.BODEGA_VIRTUAL or '').strip()
    return str(os.environ.get('BODEGA_VIRTUAL') or '').strip()


LOG_LOTE_SAP_PROSESA_PISO_1_CAMBIO = "LOTE_SAP_PROSESA_PISO_1_CAMBIO"
CAMPO_LOTE_RECEPCION_SAP = "SAP_RECEPCION_LOTE_GENERADO"
CAMPO_LOTE_SAP_PROSESA_PISO_1 = "SAP_LOTE_INGRESO_PROSESA_PISO1"
CAMPO_TICKET_PESAJE_SAL = "OP_TICKET_PESAJE_SAL"
CAMPO_PESO_INFORMADO_GUIA = "SAP_PESO_INFORMADO_GUIA"
ORIGEN_CANTIDAD_PESAJE_SALIDA = "pesaje_salida"
ORIGEN_CANTIDAD_PESO_GUIA = "peso_guia"
ORIGEN_CANTIDAD_DISPONIBLE = "cantidad_disponible"
DEFAULT_DRAFT_SERIES = 17
KILOGRAMOS_POR_TONELADA_METRICA = Decimal('1000')
UNIDAD_SAP_TONELADA_METRICA = 'MT'
MODO_LOTE_MANUAL_SAP = 'MANUAL_SAP'
MODO_LOTE_AUTOMATICO_TERRAVIEW = 'AUTOMATICO_TERRAVIEW'
MODO_LOTE_NO_APLICA = 'NO_APLICA'
DEFAULT_DRAFT_OBJECT_CODE = "oPurchaseDeliveryNotes"
SECUENCIA_RECEPCION_PROSESA_DESCARGA_CAMION = "RECEPCION_BODEGA_EXTERNA"
SECUENCIA_RECEPCION_PROSESA_CONTENEDOR_PISO_1 = "RECEPCION_PROSESA_PISO_1"
SECUENCIA_RECEPCION_ESTANQUE_SBH = "RECEPCION_ESTANQUE_SBH"
logger = logging.getLogger(__name__)


class GoodsReceiptDraftError(Exception):
    pass


def _clean_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"\d+", text.replace(".", ""))
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _as_decimal(value: Any) -> Optional[Decimal]:
    if value in [None, ""]:
        return None
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return None


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _decimal_text(value: Any) -> str:
    decimal_value = _as_decimal(value)
    return format(decimal_value, "f") if decimal_value is not None else ""


def _enviar_lote_en_update_draft_recepcion(citacion: Optional[CITACION] = None) -> bool:
    # Recepcion Estanque SBH no utiliza lote. Las demas recepciones conservan
    # exactamente la configuracion global de marcha blanca.
    if citacion is not None and es_recepcion_estanque_sbh(citacion):
        return False
    return bool(getattr(settings, 'SAP_RECEPCION_ENVIAR_LOTE_EN_UPDATE_DRAFT', False))


def convertir_peso_salida_kg_a_cantidad_sap_mt(peso_salida_kg: Any) -> Optional[Decimal]:
    peso = _as_decimal(peso_salida_kg)
    if peso is None:
        return None
    return peso / KILOGRAMOS_POR_TONELADA_METRICA


def es_recepcion_estanque_sbh(citacion: CITACION) -> bool:
    if getattr(citacion, "EP_NID_id", None) != 2:
        return False
    tipo = _clean_text(getattr(citacion, "CI_CTIPO", ""))
    if not tipo:
        planificacion = getattr(citacion, "PL_NID", None)
        tipo = _clean_text(getattr(planificacion, "PL_CTIPOCUPO", ""))
    secuencia = getattr(citacion, "SC_NID", None)
    return bool(
        tipo.upper() == "RECEPCION"
        and _clean_text(getattr(secuencia, "SE_CCODIGO", "")).upper()
        == SECUENCIA_RECEPCION_ESTANQUE_SBH
    )


def referencia_recepcion_sbh(citacion):
    # ODRF.Ref2 y OPDN.Ref2 admiten 11 caracteres. La citacion es unica en TerraView.
    numero = str(citacion.id)
    if not numero.isascii() or not numero.isdigit() or len(numero) > 9 or int(numero) <= 0:
        raise ValueError('La citacion no cabe en la referencia SAP de recepcion.')
    return f'TV{numero}'


def es_recepcion_borrador_sbh(citacion: CITACION) -> bool:
    """Recepciones SBH que cierran localmente conservando el Draft abierto."""
    return (
        getattr(citacion, 'EP_NID_id', None) == 2
        and _clean_text(getattr(citacion, 'CI_CTIPO', '')).upper() == 'RECEPCION'
        and _clean_text(getattr(getattr(citacion, 'SC_NID', None), 'SE_CCODIGO', '')).upper() in {
            'RECEPCION_TRASVASIJE', 'RECEPCION_PATIO_LF_CON_CALIDAD',
            'RECEPCION_PATIO_LF_SIN_CALIDAD',
        }
    )


def _validar_destino_borrador_sbh(detalle):
    from apps.home.recepcion_sbh_destinos import validar_destino_borrador_recepcion
    almacen = getattr(detalle, 'CDO_CALMACEN_DESTINO', '')
    destino = _clean_text(getattr(detalle, 'CDO_CESTANQUE_DESTINO', ''))
    if not validar_destino_borrador_recepcion(almacen, destino):
        raise ValueError('El destino operativo debe corresponder a una bodega del almacén de planificación.')
    return destino


def convertir_peso_guia_kg_a_unidad_linea_sap(
    peso_guia_kg: Any,
    unidad_sap: Any,
) -> Tuple[Optional[Decimal], Optional[Decimal]]:
    """Normaliza el peso externo solo cuando la linea SAP declara kg o MT."""
    peso = _as_decimal(peso_guia_kg)
    if peso is None:
        return None, None
    unidad_normalizada = re.sub(r"[^A-Z]", "", _clean_text(unidad_sap).upper())
    if unidad_normalizada in {"MT", "TM", "TON", "TONELADA", "TONELADAS", "TONELADAMETRICA", "TONELADASMETRICAS"}:
        return peso / KILOGRAMOS_POR_TONELADA_METRICA, Decimal("0.001")
    if unidad_normalizada in {"KG", "KGM", "KGS", "KILOGRAMO", "KILOGRAMOS"}:
        return peso, Decimal("1")
    return None, None

def obtener_fecha_sistema_sap(company_db_esperada: str = "", *, empresa_id=None) -> str:
    """Obtiene CURRENT_DATE de HANA y valida la CompanyDB configurada."""
    hana_config = load_hana_config(empresa_id=empresa_id)
    company_db = _clean_text(hana_config.get("CompanyDB"))
    company_db_esperada = _clean_text(company_db_esperada)
    if not company_db or not HANA_IDENTIFIER_RE.match(company_db):
        raise GoodsReceiptDraftError(
            "No se pudo resolver una CompanyDB HANA valida para la fecha SAP."
        )
    if (
        company_db_esperada
        and company_db.upper() != company_db_esperada.upper()
    ):
        raise GoodsReceiptDraftError(
            "La CompanyDB HANA configurada no coincide con la CompanyDB "
            "de Service Layer."
        )

    row = _first_row("SELECT CURRENT_DATE FROM DUMMY", empresa_id=empresa_id)
    fecha_raw = (row or {}).get("CURRENT_DATE")
    if isinstance(fecha_raw, datetime):
        fecha_raw = fecha_raw.date()
    if isinstance(fecha_raw, date):
        return fecha_raw.isoformat()
    try:
        return date.fromisoformat(_clean_text(fecha_raw)[:10]).isoformat()
    except (TypeError, ValueError):
        raise GoodsReceiptDraftError(
            "SAP HANA no devolvio una fecha de sistema valida."
        )


def _latest_detail(citacion: CITACION) -> Optional[CITACION_DETALLE_OPERACIONAL]:
    return CITACION_DETALLE_OPERACIONAL.objects.filter(CI_NID=citacion).order_by("-id").first()


def es_recepcion_prosesa_descarga_camion(
    citacion: CITACION,
    detalle: Optional[CITACION_DETALLE_OPERACIONAL] = None,
) -> bool:
    """Aisla la integracion documental de Recepcion PROSESA sobre camion."""
    if getattr(citacion, "EP_NID_id", None) != 2:
        return False
    tipo = _clean_text(getattr(citacion, "CI_CTIPO", ""))
    if not tipo:
        planificacion = getattr(citacion, "PL_NID", None)
        tipo = _clean_text(getattr(planificacion, "PL_CTIPOCUPO", ""))
    if tipo.upper() != "RECEPCION":
        return False
    secuencia = getattr(citacion, "SC_NID", None)
    if _clean_text(getattr(secuencia, "SE_CCODIGO", "")).upper() != SECUENCIA_RECEPCION_PROSESA_DESCARGA_CAMION:
        return False
    detalle = detalle if detalle is not None else _latest_detail(citacion)
    almacen = _clean_text(detalle.CDO_CALMACEN_DESTINO if detalle else "").upper()
    return almacen in {"PROSESA", "PROCESA"}


def es_recepcion_prosesa_contenedor_piso_1(citacion: CITACION) -> bool:
    """Identifica exclusivamente Recepcion PROSESA Contenedor a Piso 1."""
    if getattr(citacion, "EP_NID_id", None) != 2:
        return False
    tipo = _clean_text(getattr(citacion, "CI_CTIPO", ""))
    if not tipo:
        planificacion = getattr(citacion, "PL_NID", None)
        tipo = _clean_text(getattr(planificacion, "PL_CTIPOCUPO", ""))
    secuencia = getattr(citacion, "SC_NID", None)
    return bool(
        tipo.upper() == "RECEPCION"
        and _clean_text(getattr(secuencia, "SE_CCODIGO", "")).upper()
        == SECUENCIA_RECEPCION_PROSESA_CONTENEDOR_PISO_1
    )


def _bl_explicito_revision(citacion, detalle):
    if getattr(citacion, "EP_NID_id", None) != 2 or getattr(citacion, "CI_CTIPO", "") != "RECEPCION":
        return None
    from apps.home.services.apertura_lote import CAMPO_BL_REVISION
    registro = _dato_valor(citacion, CAMPO_BL_REVISION)
    if registro:
        try:
            return _clean_text(json.loads(registro)["bl"])
        except (ValueError, TypeError, KeyError):
            return ""
    if getattr(detalle, "CDO_BREQUIERE_APERTURA_LOTE", None) is True:
        return ""
    return None


def _contenedor_explicito_revision(citacion, detalle):
    if getattr(citacion, "EP_NID_id", None) != 2 or getattr(citacion, "CI_CTIPO", "") != "RECEPCION":
        return None
    from apps.home.services.apertura_lote import CAMPO_CONTENEDOR_REVISION
    registro = _dato_valor(citacion, CAMPO_CONTENEDOR_REVISION)
    if registro:
        try:
            return _clean_text(json.loads(registro)["lote_contenedor"])
        except (ValueError, TypeError, KeyError):
            return ""
    if getattr(detalle, "CDO_BREQUIERE_APERTURA_LOTE", None) is True:
        return ""
    return None


def resolver_datos_documentales_recepcion(
    citacion: CITACION,
    detalle: Optional[CITACION_DETALLE_OPERACIONAL] = None,
) -> Dict[str, Any]:
    """Resuelve el snapshot documental sin persistir ni modificar sus fuentes."""
    detalle = detalle if detalle is not None else _latest_detail(citacion)
    camion = (
        CAMION_PATIO.objects.filter(CI_NID=citacion)
        .order_by("-CPA_FFECHAACTUALIZACION", "-id")
        .first()
    )

    def primero(*candidatos: Tuple[Any, str]) -> Tuple[str, str]:
        for valor, fuente in candidatos:
            limpio = _clean_text(valor)
            if limpio:
                return limpio, fuente
        return "", ""

    campos = {
        "cda": primero(
            (getattr(detalle, "CDO_CCDA", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CCDA"),
            (getattr(camion, "CPA_CCDA", ""), "CAMION_PATIO.CPA_CCDA"),
        ),
        "di": primero(
            (getattr(detalle, "CDO_CDI", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CDI"),
            (getattr(camion, "CPA_CDI", ""), "CAMION_PATIO.CPA_CDI"),
        ),
        "bl": primero(
            (getattr(detalle, "CDO_CBL_CONTENEDOR", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CBL_CONTENEDOR"),
            (getattr(detalle, "CDO_CBL", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CBL"),
            (_dato_valor(citacion, "AR_BL_VALIDADO"), "DATO_OPERACION.AR_BL_VALIDADO"),
            (_dato_valor(citacion, "ING_BL"), "DATO_OPERACION.ING_BL"),
            (getattr(camion, "CPA_CBL", ""), "CAMION_PATIO.CPA_CBL"),
        ),
        # La prioridad historica anterior permanece para PROSESA. Los nuevos
        # ingresos requieren una fuente de BL explicita, independiente del contenedor.
        "bl_documental": primero(
            (getattr(detalle, "CDO_CBL", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CBL"),
            (_dato_valor(citacion, "AR_BL_VALIDADO"), "DATO_OPERACION.AR_BL_VALIDADO"),
            (_dato_valor(citacion, "ING_BL"), "DATO_OPERACION.ING_BL"),
            (getattr(camion, "CPA_CBL", ""), "CAMION_PATIO.CPA_CBL"),
        ),
        "nave_naviera": primero(
            (getattr(detalle, "CDO_CNAVE_NAVIERA", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CNAVE_NAVIERA"),
            (getattr(camion, "CPA_CNAVE_NAVIERA", ""), "CAMION_PATIO.CPA_CNAVE_NAVIERA"),
        ),
        "fecha_produccion": primero(
            (getattr(detalle, "CDO_CFECHA_PRODUCCION", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CFECHA_PRODUCCION"),
            (getattr(camion, "CPA_CFECHAPRODUCCION", ""), "CAMION_PATIO.CPA_CFECHAPRODUCCION"),
        ),
        "fecha_vencimiento": primero(
            (getattr(detalle, "CDO_CFECHA_VENCIMIENTO", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CFECHA_VENCIMIENTO"),
            (getattr(camion, "CPA_CFECHAVENCIMIENTOPRODUCTO", ""), "CAMION_PATIO.CPA_CFECHAVENCIMIENTOPRODUCTO"),
        ),
        "sui": primero(
            (getattr(detalle, "CDO_CSUI", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CSUI"),
            (getattr(camion, "CPA_CSUI", ""), "CAMION_PATIO.CPA_CSUI"),
        ),
        "booking": primero(
            (getattr(detalle, "CDO_CBOOKING", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CBOOKING"),
        ),
    }
    if es_recepcion_prosesa_contenedor_piso_1(citacion):
        from apps.home.services.muestreo_patio import camion_actual

        # Las fechas registradas al ingreso físico prevalecen sobre la planificación.
        camion_fechas = camion_actual(citacion) or camion
        campos["fecha_produccion"] = primero(
            (getattr(camion_fechas, "CPA_CFECHAPRODUCCION", ""), "CAMION_PATIO.CPA_CFECHAPRODUCCION"),
            (getattr(detalle, "CDO_CFECHA_PRODUCCION", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CFECHA_PRODUCCION"),
        )
        campos["fecha_vencimiento"] = primero(
            (getattr(camion_fechas, "CPA_CFECHAVENCIMIENTOPRODUCTO", ""), "CAMION_PATIO.CPA_CFECHAVENCIMIENTOPRODUCTO"),
            (getattr(citacion, "CI_CFECHAVENCIMIENTOPRODUCTO", ""), "CITACION.CI_CFECHAVENCIMIENTOPRODUCTO"),
            (getattr(detalle, "CDO_CFECHA_VENCIMIENTO", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CFECHA_VENCIMIENTO"),
        )
    bl_revision = _bl_explicito_revision(citacion, detalle)
    if bl_revision is not None:
        fuente = "DATO_OPERACION.SBH_BL_REVISION_EXPLICITO"
        campos["bl"] = (bl_revision, fuente)
        campos["bl_documental"] = (bl_revision, fuente)
    datos = {nombre: valor for nombre, (valor, _) in campos.items()}
    fuentes = {nombre: fuente for nombre, (_, fuente) in campos.items()}
    return {
        **datos,
        "fuentes": fuentes,
        "camion_patio_id": getattr(camion, "id", None),
    }


def resolver_datos_documentales_estanque_sbh(
    citacion: CITACION,
    detalle: Optional[CITACION_DETALLE_OPERACIONAL] = None,
) -> Dict[str, Any]:
    """Prioriza el ingreso fisico; conserva el resolver historico para otros flujos."""
    detalle = detalle if detalle is not None else _latest_detail(citacion)
    datos = resolver_datos_documentales_recepcion(citacion, detalle)
    camion = (
        CAMION_PATIO.objects.filter(CI_NID=citacion)
        .order_by("-CPA_FFECHAACTUALIZACION", "-id")
        .first()
    )
    campos_patio = {
        "cda": "CPA_CCDA",
        "di": "CPA_CDI",
        "bl": "CPA_CBL",
        "nave_naviera": "CPA_CNAVE_NAVIERA",
        "fecha_produccion": "CPA_CFECHAPRODUCCION",
        "fecha_vencimiento": "CPA_CFECHAVENCIMIENTOPRODUCTO",
        "sui": "CPA_CSUI",
    }

    def valor_util(valor: Any) -> str:
        texto = _clean_text(valor)
        return "" if texto.casefold() in {"-", "none", "null", "sin información", "sin informacion"} else texto

    for campo, atributo in campos_patio.items():
        valor_patio = valor_util(getattr(camion, atributo, ""))
        if valor_patio:
            datos[campo] = valor_patio
            datos["fuentes"][campo] = f"CAMION_PATIO.{atributo}"
        else:
            if campo == "bl":
                candidatos_bl = (
                    (_dato_valor(citacion, "ING_BL"), "DATO_OPERACION.ING_BL"),
                    (_dato_valor(citacion, "AR_BL_VALIDADO"), "DATO_OPERACION.AR_BL_VALIDADO"),
                    (getattr(detalle, "CDO_CBL", ""), "CITACION_DETALLE_OPERACIONAL.CDO_CBL"),
                )
                datos[campo], datos["fuentes"][campo] = next(
                    ((valor_util(valor), fuente) for valor, fuente in candidatos_bl if valor_util(valor)),
                    ("", ""),
                )
            else:
                datos[campo] = valor_util(datos.get(campo))
            if not datos[campo]:
                datos["fuentes"][campo] = ""
    bl_revision = _bl_explicito_revision(citacion, detalle)
    if bl_revision is not None:
        datos["bl"] = bl_revision
        datos["fuentes"]["bl"] = "DATO_OPERACION.SBH_BL_REVISION_EXPLICITO"
    tipo_patio = valor_util(getattr(camion, "CPA_CTIPO_RECEPCION", "")).upper()
    tipo_detalle = valor_util(getattr(detalle, "CDO_CTIPO_RECEPCION", "")).upper()
    datos["tipo_recepcion"] = tipo_patio or tipo_detalle
    datos["fuentes"]["tipo_recepcion"] = (
        "CAMION_PATIO.CPA_CTIPO_RECEPCION" if tipo_patio else
        "CITACION_DETALLE_OPERACIONAL.CDO_CTIPO_RECEPCION" if tipo_detalle else ""
    )
    datos["camion_patio_id"] = getattr(camion, "id", None)
    return datos


def resolver_datos_transporte_recepcion(citacion: CITACION) -> Dict[str, Any]:
    """Resuelve el snapshot de transporte y conductor sin modificar sus fuentes."""
    camion = (
        CAMION_PATIO.objects.filter(CI_NID=citacion)
        .select_related("CON_NID", "CON_NID__SN_NID")
        .order_by("-CPA_FFECHAACTUALIZACION", "-id")
        .first()
    )
    conductor = getattr(camion, "CON_NID", None) or getattr(citacion, "CON_NID", None)
    transportista = getattr(conductor, "SN_NID", None)
    cargo = _clean_text(getattr(camion, "transporte_a_cargo", "")).upper()

    def resolver(camion_attr, dato_codigo, maestro, fuente_maestro):
        candidatos = (
            (getattr(camion, camion_attr, ""), "CAMION_PATIO." + camion_attr),
            (_dato_valor(citacion, dato_codigo), "DATO_OPERACION." + dato_codigo),
            (maestro, fuente_maestro),
        )
        return next(
            ((_clean_text(valor), fuente) for valor, fuente in candidatos if _clean_text(valor)),
            ("", ""),
        )

    nombre_maestro = _clean_text(getattr(conductor, "CON_CNOMBRE", ""))
    apellido_maestro = _clean_text(getattr(conductor, "CON_CAPELLIDO", ""))
    nombre_maestro = " ".join(filter(None, (nombre_maestro, apellido_maestro)))
    campos = {
        "rut_conductor": resolver(
            "CPA_CRUT_CONDUCTOR", "ING_RUT_CONDUCTOR",
            getattr(conductor, "CON_CRUT", ""), "CONDUCTOR.CON_CRUT",
        ),
        "nombre_conductor": resolver(
            "CPA_CNOMBRE_CONDUCTOR", "ING_NOMBRE_CONDUCTOR",
            nombre_maestro, "CONDUCTOR.CON_CNOMBRE_CON_CAPELLIDO",
        ),
        "telefono_conductor": resolver(
            "CPA_CTELEFONO_CONDUCTOR", "ING_TELEFONO_CONDUCTOR",
            getattr(conductor, "CON_CTELEFONO", ""), "CONDUCTOR.CON_CTELEFONO",
        ),
        "codigo_pais_telefono": resolver(
            "CPA_CCODIGO_PAIS_TELEFONO", "ING_CODIGO_PAIS_TELEFONO",
            getattr(conductor, "CON_CCODIGO_PAIS_TELEFONO", ""),
            "CONDUCTOR.CON_CCODIGO_PAIS_TELEFONO",
        ),
    }
    candidatos_transporte = [
        (
            getattr(camion, "CPA_CTRANSPORTISTA_DECLARADO", ""),
            "CAMION_PATIO.CPA_CTRANSPORTISTA_DECLARADO",
        ),
        (
            _dato_valor(citacion, "ING_EMPRESA_TRANSPORTE"),
            "DATO_OPERACION.ING_EMPRESA_TRANSPORTE",
        ),
    ]
    if cargo != "CLIENTE":
        candidatos_transporte.append((
            getattr(transportista, "SN_CRAZONSOCIAL", ""),
            "CONDUCTOR.SN_NID.SN_CRAZONSOCIAL",
        ))
    nombre_transporte = next(
        (
            (_clean_text(valor), fuente)
            for valor, fuente in candidatos_transporte
            if _clean_text(valor)
            and not (
                cargo == "CLIENTE"
                and _clean_text(valor).upper() == "CLIENTE"
            )
        ),
        ("", ""),
    )
    campos["nombre_transporte"] = nombre_transporte
    campos["patente"] = resolver("CPA_CPATENTE", "ING_PATENTE", "", "")
    datos = {nombre: valor for nombre, (valor, _) in campos.items()}
    if datos["telefono_conductor"]:
        datos["telefono_conductor"] = split_legacy_phone(
            datos["codigo_pais_telefono"], datos["telefono_conductor"]
        )["full_number"]
    return {
        **datos,
        "transporte_a_cargo": cargo,
        "fuentes": {nombre: fuente for nombre, (_, fuente) in campos.items()},
        "camion_patio_id": getattr(camion, "id", None),
    }


def normalizar_fecha_documental_sap(value: Any) -> Optional[str]:
    texto = _clean_text(value)
    if not texto:
        return None
    formatos = (
        "%d%m%Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%Y-%m-%d",
        "%Y/%m/%d",
    )
    for formato in formatos:
        try:
            fecha = datetime.strptime(texto, formato).date()
            return f"{fecha.isoformat()}T00:00:00"
        except ValueError:
            continue
    try:
        fecha_iso = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    return f"{fecha_iso.date().isoformat()}T00:00:00"

def resolver_datos_ingreso_mercaderia_sbh(
    citacion: CITACION,
    detalle: Optional[CITACION_DETALLE_OPERACIONAL] = None,
) -> Dict[str, Any]:
    """Agrupa datos de recepcion; cada builder decide que campos SAP enviar."""
    detalle = detalle if detalle is not None else _latest_detail(citacion)
    documentos = resolver_datos_documentales_recepcion(citacion, detalle)
    contenedor_revision = _contenedor_explicito_revision(citacion, detalle)
    transporte = resolver_datos_transporte_recepcion(citacion)
    nombre_transporte = _clean_text(transporte.get("nombre_transporte"))
    if nombre_transporte.upper() in {"TERRAMAR", "CLIENTE"}:
        nombre_transporte = ""
    fechas_originales = {
        "fecha_produccion": _clean_text(documentos.get("fecha_produccion")),
        "fecha_vencimiento": _clean_text(documentos.get("fecha_vencimiento")),
    }
    fechas = {
        nombre: normalizar_fecha_documental_sap(valor) if valor else ""
        for nombre, valor in fechas_originales.items()
    }
    fechas_invalidas = {
        nombre: valor
        for nombre, valor in fechas_originales.items()
        if valor and not fechas[nombre]
    }
    return {
        "transporte": {
            "nombre_transporte": nombre_transporte,
            "rut_conductor": _clean_text(transporte.get("rut_conductor")),
            "nombre_conductor": _clean_text(transporte.get("nombre_conductor")),
            "telefono_conductor": _clean_text(transporte.get("telefono_conductor")),
            "patente": _clean_text(transporte.get("patente")),
        },
        "documentos": {
            "bl": _clean_text(documentos.get("bl_documental")),
            "cda": _clean_text(documentos.get("cda")),
            "di": _clean_text(documentos.get("di")),
            "nave_naviera": _clean_text(documentos.get("nave_naviera")),
            "booking": _clean_text(documentos.get("booking")),
            "sui": _clean_text(documentos.get("sui")),
        },
        "fechas": fechas,
        "fechas_invalidas": fechas_invalidas,
        "recepcion": {
            "tipo_documento": _clean_text(getattr(citacion, "CI_CTIPODOCUMENTO", "")),
            "numero_documento": _clean_text(getattr(citacion, "CI_CNUMERODOCUMENTO", "")),
            "contenedor": (contenedor_revision if contenedor_revision is not None
                           else _clean_text(getattr(detalle, "CDO_CBL_CONTENEDOR", ""))),
        },
    }


def get_plant_destination_from_citation(
    citacion: CITACION,
    detalle: Optional[CITACION_DETALLE_OPERACIONAL] = None,
) -> str:
    """Obtiene el estanque destino local usado como WarehouseCode."""
    detalle = detalle if detalle is not None else _latest_detail(citacion)
    return _clean_text(detalle.CDO_CESTANQUE_DESTINO if detalle else "")

def _dato_operacion(citacion: CITACION, codigo: str) -> Optional[DATO_OPERACION]:
    return (
        DATO_OPERACION.objects.filter(CI_NID=citacion, CAMP_NID__CA_CCODIGO=codigo)
        .select_related("CAMP_NID")
        .order_by("-id")
        .first()
    )


def _dato_valor(citacion: CITACION, codigo: str) -> str:
    dato = _dato_operacion(citacion, codigo)
    return _clean_text(dato.DO_CVALOR if dato else "")


def resolver_item_code_lote_prosesa_piso_1(citacion: CITACION) -> str:
    """Resuelve el ItemCode persistido en backend para el flujo Piso 1."""
    if not es_recepcion_prosesa_contenedor_piso_1(citacion):
        raise GoodsReceiptDraftError(
            "La citacion no corresponde a Recepcion PROSESA Contenedor a Piso 1."
        )
    detalle = _latest_detail(citacion)
    item_code = _clean_text(getattr(detalle, "CDO_CCODIGO_SAP", ""))
    if not item_code:
        raise GoodsReceiptDraftError(
            "No se puede generar el lote SAP: falta ItemCode en el detalle operacional."
        )
    return item_code


def numero_linea_lote_desde_line_num(line_num: int) -> int:
    """Convierte LineNum SAP (base cero) a posicion humana del lote."""
    numero = _as_decimal(line_num)
    if (
        numero is None or numero < 0
        or numero != numero.to_integral_value()
    ):
        raise GoodsReceiptDraftError("LineNum SAP invalido para generar lote.")
    return int(numero) + 1


def componer_lote_sap(
    item_code: str, correlativo: int, numero_linea: int,
) -> Dict[str, Any]:
    """Aplica la regla compartida del nombre; no consulta HANA."""
    item_code = _clean_text(item_code)
    correlativo_decimal = _as_decimal(correlativo)
    linea_decimal = _as_decimal(numero_linea)
    if not item_code:
        raise GoodsReceiptDraftError("Falta ItemCode para generar lote SAP.")
    if (
        correlativo_decimal is None or correlativo_decimal <= 0
        or correlativo_decimal != correlativo_decimal.to_integral_value()
    ):
        raise GoodsReceiptDraftError("Correlativo SAP invalido para generar lote.")
    if (
        linea_decimal is None or linea_decimal <= 0
        or linea_decimal != linea_decimal.to_integral_value()
    ):
        raise GoodsReceiptDraftError("Numero de linea invalido para generar lote.")
    correlativo = int(correlativo_decimal)
    numero_linea = int(linea_decimal)
    tipo_lote = "MP" if item_code[:2].upper() in {"PD", "EP", "TT"} else "PT"
    sufijo = f"{numero_linea:02d}"
    return {
        "item_code": item_code,
        "tipo_lote": tipo_lote,
        "correlativo": correlativo,
        "sufijo": sufijo,
        "batch_number": f"LOTE-{tipo_lote}-{item_code}-{correlativo}-{sufijo}",
    }


def generar_lote_sap_recepcion_prosesa_piso_1(
    item_code: str,
    numero_linea: int = 1,
) -> Dict[str, Any]:
    """Calcula el lote de Piso 1 con contador HANA y ordinal de linea."""
    item_code = _clean_text(item_code)
    if not item_code:
        raise GoodsReceiptDraftError(
            "No se puede generar el lote SAP: falta ItemCode."
        )
    numero_linea_decimal = _as_decimal(numero_linea)
    if (
        numero_linea_decimal is None
        or numero_linea_decimal <= 0
        or numero_linea_decimal != numero_linea_decimal.to_integral_value()
    ):
        raise GoodsReceiptDraftError(
            "No se puede generar el lote SAP: numero de linea invalido."
        )
    numero_linea = int(numero_linea_decimal)

    hana_config = load_hana_config(empresa_id=2)
    company_db = _clean_text(hana_config.get("CompanyDB"))
    if not company_db or not HANA_IDENTIFIER_RE.match(company_db):
        raise GoodsReceiptDraftError(
            "No se pudo resolver una CompanyDB HANA valida para generar el lote SAP."
        )

    sql = f'''
        SELECT COALESCE(MAX(CAST(J0."CUENTA" AS INTEGER)), 0) + 1 AS "CORRELATIVO"
        FROM "{company_db}"."Add conteo de entradas para lote" J0
        WHERE J0."ItemCode" = ?
    '''
    try:
        row = _first_row(sql, [item_code], empresa_id=2)
    except Exception as exc:
        raise GoodsReceiptDraftError(
            f"No fue posible consultar el correlativo SAP para el ItemCode {item_code}: {exc}"
        ) from exc

    correlativo_decimal = _as_decimal((row or {}).get("CORRELATIVO"))
    if (
        correlativo_decimal is None
        or correlativo_decimal <= 0
        or correlativo_decimal != correlativo_decimal.to_integral_value()
    ):
        raise GoodsReceiptDraftError(
            f"HANA devolvio un correlativo invalido para el ItemCode {item_code}."
        )
    correlativo = int(correlativo_decimal)
    return componer_lote_sap(item_code, correlativo, numero_linea)


def obtener_lote_sap_prosesa_piso_1(citacion: CITACION) -> Dict[str, Any]:
    raw = _dato_valor(citacion, CAMPO_LOTE_SAP_PROSESA_PISO_1)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def guardar_lote_sap_prosesa_piso_1(
    citacion: CITACION,
    user: Any,
    lote_data: Dict[str, Any],
    *,
    motivo: str,
) -> Dict[str, Any]:
    if not es_recepcion_prosesa_contenedor_piso_1(citacion):
        raise GoodsReceiptDraftError(
            "El lote SAP solo se puede guardar para Contenedor a Piso 1."
        )
    batch_number = _clean_text(lote_data.get("batch_number"))
    item_code = _clean_text(lote_data.get("item_code"))
    correlativo = _clean_int(lote_data.get("correlativo"))
    if not batch_number or not item_code or not correlativo:
        raise GoodsReceiptDraftError("Los datos del lote SAP son incompletos.")

    campo = CAMPO.objects.filter(
        EP_NID=citacion.EP_NID,
        CA_CCODIGO=CAMPO_LOTE_SAP_PROSESA_PISO_1,
        CA_BHABILITADO=True,
    ).first()
    if not campo:
        campo = CAMPO.objects.create(
            EP_NID=citacion.EP_NID,
            US_NID=user,
            CA_CTIPO="TEXTO",
            CA_CCODIGO=CAMPO_LOTE_SAP_PROSESA_PISO_1,
            CA_CETIQUETA="Lote SAP ingreso PROSESA Piso 1",
            CA_CPLACEMARK="Lote SAP ingreso PROSESA Piso 1",
            CA_BOBLIGATORIO=False,
            CA_BHABILITADO=True,
            CA_BASIGNARVALOR=False,
        )

    ahora = timezone.now()
    audit_data = {
        "item_code": item_code,
        "tipo_lote": _clean_text(lote_data.get("tipo_lote")),
        "correlativo": correlativo,
        "sufijo": _clean_text(lote_data.get("sufijo")),
        "batch_number": batch_number,
        "fecha_hora": timezone.localtime(ahora).isoformat(),
        "usuario": getattr(user, "username", ""),
        "motivo": _clean_text(motivo),
    }
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion,
        SC_NID=citacion.SC_NID,
        CAMP_NID=campo,
        defaults={
            "EP_NID": citacion.EP_NID,
            "ET_NID": citacion.ETAPA_ACTUAL,
            "US_NID": user,
            "DO_CVALOR": json.dumps(audit_data, ensure_ascii=False),
            "DO_FFECHAREGISTRO": ahora,
        },
    )
    return audit_data


def _registrar_cambio_lote_sap_prosesa_piso_1(
    citacion: CITACION,
    user: Any,
    lote_anterior: Dict[str, Any],
    lote_vigente: Dict[str, Any],
) -> None:
    data = {
        "accion": LOG_LOTE_SAP_PROSESA_PISO_1_CAMBIO,
        "citacion": citacion.id,
        "item_code": lote_vigente.get("item_code"),
        "batch_number_anterior": lote_anterior.get("batch_number"),
        "correlativo_anterior": lote_anterior.get("correlativo"),
        "batch_number_vigente": lote_vigente.get("batch_number"),
        "correlativo_vigente": lote_vigente.get("correlativo"),
        "usuario": getattr(user, "username", ""),
        "fecha_hora": timezone.localtime(timezone.now()).isoformat(),
    }
    OPERACION_PLANTA_LOG.objects.create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=LOG_LOTE_SAP_PROSESA_PISO_1_CAMBIO,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        OPL_COBSERVACION=json.dumps(data, ensure_ascii=False),
    )


def _ticket_salida_metadata(citacion: CITACION) -> Tuple[Optional[Dict[str, Any]], Optional[DATO_OPERACION]]:
    dato = _dato_operacion(citacion, CAMPO_TICKET_PESAJE_SAL)
    if not dato:
        return None, None
    try:
        metadata = json.loads(dato.DO_CVALOR or "{}")
    except (TypeError, ValueError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    if dato.DO_NPESO and not metadata.get("peso_neto"):
        metadata["peso_neto"] = dato.DO_NPESO
    return metadata, dato


def validar_folio_sal(folio):
    '''DRF1 y PDN1 en SBH QA: NVARCHAR(20). No convertir a entero ni recortar.'''
    if not isinstance(folio, (str, int)) or isinstance(folio, bool):
        raise ValueError('Falta el folio del ticket SAL confirmado.')
    texto = str(folio).strip()
    if not texto.strip('0') or len(texto) > 20:
        raise ValueError('Revise el folio del ticket SAL confirmado (máximo 20 caracteres).')
    return texto


def incluir_ticket_sal(linea, folio):
    linea['U_NXTicket'] = validar_folio_sal(folio)


def agregar_sal_disponible(citacion, linea):
    '''Los ingresos por guía pueden contabilizarse antes de Pesaje Salida.'''
    if not isinstance(citacion, CITACION) or citacion.EP_NID_id != 2:
        return
    from apps.integrations.sap_b1.recepcion_borrador_sbh import sal_confirmado
    sal = sal_confirmado(citacion, opcional=True)
    if sal:
        incluir_ticket_sal(linea, sal['folio'])


def verificar_ticket(documento, payload):
    esperadas = payload.get('DocumentLines') or []
    actuales = documento.get('DocumentLines') or []
    for i, linea in enumerate(esperadas):
        if 'U_NXTicket' in linea and (i >= len(actuales) or actuales[i].get('U_NXTicket') != linea['U_NXTicket']):
            raise ValueError(f'SAP no conservó el folio SAL en la línea {i + 1} (U_NXTicket). Concilie antes de continuar.')


def get_exit_weight_from_citation(citacion: CITACION) -> Optional[Decimal]:
    metadata, dato = _ticket_salida_metadata(citacion)
    if metadata:
        peso = _as_decimal(metadata.get("peso_neto"))
        if peso and peso > 0:
            return peso
    if dato:
        peso = _as_decimal(dato.DO_NPESO)
        if peso and peso > 0:
            return peso
    return None


def get_folio_from_citation(citacion: CITACION) -> Tuple[str, Optional[int], List[str]]:
    """Valida los campos locales que SAP recibe como folio de documento."""
    errors: List[str] = []
    folio_prefix = _clean_text(getattr(citacion, "CI_CTIPODOCUMENTO", "")).upper()
    numero_documento = _clean_text(getattr(citacion, "CI_CNUMERODOCUMENTO", ""))
    if not folio_prefix:
        errors.append("La citación no tiene tipo de documento para FolioPrefixString.")
    elif folio_prefix not in {"GD", "FE"}:
        errors.append("El tipo de documento de la citación no es válido para FolioPrefixString.")
    if not numero_documento:
        errors.append("La citación no tiene número de documento para FolioNumber.")
    elif not numero_documento.isdigit():
        errors.append("El número de documento de la citación no es válido para FolioNumber.")
    return folio_prefix, (int(numero_documento) if numero_documento.isdigit() else None), errors


def _log_recepcion_folio(citacion: CITACION, folio_prefix: str, folio_number: Optional[int], estanque: str) -> None:
    print(
        f"[SAP Recepción] citacion={citacion.id} FolioPrefixString={folio_prefix or '-'} "
        f"FolioNumber={folio_number if folio_number is not None else '-'} estanque={estanque or '-'}"
    )

def get_num_at_card_from_citation(citacion: CITACION) -> Tuple[str, Optional[str]]:
    candidates = [
        _dato_valor(citacion, "CI_CNUMERODOCUMENTO"),
        _dato_valor(citacion, "ING_NUMERO_GUIA"),
        _dato_valor(citacion, "ING_GUIA"),
        _clean_text(getattr(citacion, "CI_CNUMERODOCUMENTO", "")),
    ]
    for candidate in candidates:
        if candidate:
            return candidate, None
    return "", "NumAtCard no encontrado; se enviara null."


def get_batch_number_from_citation(citacion: CITACION) -> Optional[str]:
    explicito = _contenedor_explicito_revision(citacion, None)
    if explicito is not None:
        return explicito

    for codigo in ("AR_LOTE_CONTENEDOR", "ING_LOTE_CONTENEDOR"):
        value = _dato_valor(citacion, codigo)
        if value:
            return value
    return None


def _resolve_doc_entry(citacion: CITACION, detalle: Optional[CITACION_DETALLE_OPERACIONAL]) -> Optional[int]:
    if detalle:
        for value in (detalle.CDO_CDOCENTRY, detalle.CDO_CSAP_OPOR_ID):
            candidate = _clean_int(value)
            if candidate:
                return candidate
    for codigo in ("CDO_CDOCENTRY", "CDO_CSAP_OPOR_ID", "SAP_OPOR_ID", "DOCENTRY"):
        candidate = _clean_int(_dato_valor(citacion, codigo))
        if candidate:
            return candidate
    return None


def _line_container(line: Dict[str, Any]) -> str:
    return _clean_text(line.get("U_NXContenedor"))


def _line_item_code(line: Dict[str, Any]) -> str:
    return _clean_text(line.get("ItemCode"))


def _line_open_quantity(line: Dict[str, Any]) -> Optional[Decimal]:
    for campo in ("RemainingOpenQuantity", "OpenQuantity", "OpenQty"):
        if line.get(campo) not in (None, ''):
            return _as_decimal(line[campo])
    return None


def _line_num(line: Dict[str, Any]) -> Optional[int]:
    return _clean_int(line.get("LineNum"))


def find_matching_purchase_order_line(
    purchase_order: Dict[str, Any],
    citation_data: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], str]:
    lines = purchase_order.get("DocumentLines") or []
    if not isinstance(lines, list):
        return None, "PurchaseOrder sin DocumentLines validas"

    if citation_data.get('line_num') is not None:
        candidates = [line for line in lines
                      if _line_num(line) == citation_data['line_num']
                      and _line_item_code(line) == _clean_text(citation_data.get('item_code'))]
        if len(candidates) != 1:
            return None, 'La línea del pedido SAP vinculada a la citación ya no coincide.'
        return candidates[0], 'Línea SAP encontrada por identidad de planificación'

    containers = [
        citation_data.get("detalle_bl"),
        citation_data.get("ar_bl_validado"),
        citation_data.get("ing_bl"),
    ]
    if "contenedor_revision" in citation_data:
        containers = [citation_data["contenedor_revision"]]
    containers = [_clean_text(value).upper() for value in containers if _clean_text(value)]

    for container in containers:
        for index, line in enumerate(lines):
            if _line_container(line).upper() == container:
                line["_ResolvedBaseLine"] = _line_num(line) if _line_num(line) is not None else index
                return line, f"Linea SAP encontrada por contenedor {container}"

    item_code = _clean_text(citation_data.get("item_code"))
    if item_code:
        candidates = []
        for index, line in enumerate(lines):
            if _line_item_code(line) == item_code:
                line["_ResolvedBaseLine"] = _line_num(line) if _line_num(line) is not None else index
                candidates.append(line)
        target_quantity = _as_decimal(citation_data.get("cantidad_disponible"))
        if candidates and target_quantity is not None:
            candidates.sort(
                key=lambda line: abs((_line_open_quantity(line) or Decimal("0")) - target_quantity)
            )
        if candidates:
            return candidates[0], f"Linea SAP encontrada por ItemCode {item_code} y cantidad cercana"

    return None, "No se encontro linea SAP por contenedor ni ItemCode"


@citation_destination
def build_purchase_delivery_note_prosesa_contenedor_piso_1(
    citacion: CITACION,
) -> Dict[str, Any]:
    """Construye el ingreso real de Piso 1 a la bodega virtual SAP."""
    validations: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []
    client: Optional[SapServiceLayerClient] = None
    fecha_sistema_sap = ""
    lote_sap: Dict[str, Any] = {}
    batches = []
    from apps.home.services import apertura_lote_prosesa as apertura_prosesa

    if not es_recepcion_prosesa_contenedor_piso_1(citacion):
        return {
            "ready_for_post": False,
            "document_type": "PurchaseDeliveryNotes",
            "endpoint": "/PurchaseDeliveryNotes",
            "flow": "RECEPCION_PROSESA_CONTENEDOR_PISO_1",
            "payload": {},
            "source_data": {},
            "purchase_order": {},
            "selected_line": {},
            "validations": [],
            "warnings": [],
            "errors": [
                "La citacion no corresponde a Empresa 2, Recepcion PROSESA, "
                "Contenedor a Piso 1."
            ],
            "document_boundary": {
                "status": "NOT_APPLICABLE",
                "post_allowed": False,
            },
        }

    detalle = _latest_detail(citacion)
    doc_entry = _resolve_doc_entry(citacion, detalle)
    datos_documentales = resolver_datos_documentales_recepcion(citacion, detalle)
    secuencia = getattr(citacion, "SC_NID", None)
    warehouse_code = _clean_text(resolver_bodega_virtual_prosesa())
    peso_informado_kg = _as_decimal(_dato_valor(citacion, CAMPO_PESO_INFORMADO_GUIA))
    quantity = convertir_peso_salida_kg_a_cantidad_sap_mt(peso_informado_kg)
    requiere_apertura = apertura_prosesa.requisito(citacion, detalle)
    if requiere_apertura is None:
        errors.append("No se pudo confirmar si el pedido requiere apertura de lote.")
    elif requiere_apertura:
        try:
            apertura_prosesa.validar(citacion, quantity)
        except (ValidationError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
            errors.append(" ".join(exc.messages) if isinstance(exc, ValidationError) else "La apertura contiene datos inválidos.")

    folio_prefix, folio_number, folio_errors = get_folio_from_citation(citacion)
    fechas_documentales: Dict[str, str] = {}
    for campo, etiqueta in (
        ("fecha_produccion", "Fecha de produccion"),
        ("fecha_vencimiento", "Fecha de vencimiento"),
    ):
        valor_fecha = _clean_text(datos_documentales.get(campo))
        if not valor_fecha:
            if campo == "fecha_vencimiento" and requiere_apertura is False:
                errors.append("Falta fecha de vencimiento del producto registrada al ingreso del camión.")
            continue
        fecha_normalizada = normalizar_fecha_documental_sap(valor_fecha)
        if fecha_normalizada:
            fechas_documentales[campo] = fecha_normalizada
            validations.append(f"{etiqueta} valida para SAP: {fecha_normalizada}")
        else:
            errors.append(
                f"{etiqueta} invalida para SAP: {valor_fecha}. "
                "Use DDMMAAAA, DD/MM/AAAA, DD-MM-AAAA o AAAA-MM-DD."
            )

    source_data: Dict[str, Any] = {
        "citacion": getattr(citacion, "id", None),
        "empresa": getattr(citacion, "EP_NID_id", None),
        "tipo_citacion": _clean_text(getattr(citacion, "CI_CTIPO", "")).upper(),
        "secuencia_codigo": _clean_text(getattr(secuencia, "SE_CCODIGO", "")).upper(),
        "modalidad": "CONTENEDOR A PISO 1",
        "doc_entry": doc_entry,
        "base_entry": doc_entry,
        "pedido_sap": _clean_text(getattr(detalle, "CDO_CPEDIDO_SAP", "")),
        "item_code": _clean_text(getattr(detalle, "CDO_CCODIGO_SAP", "")),
        "insumo": _clean_text(getattr(detalle, "CDO_CINSUMO", "")),
        "card_code": _clean_text(getattr(detalle, "CDO_CPROVEEDOR_CODIGO", "")),
        "card_name": _clean_text(getattr(detalle, "CDO_CPRODUCTOR", "")),
        "detalle_bl": _clean_text(getattr(detalle, "CDO_CBL_CONTENEDOR", "")),
        "ar_bl_validado": _dato_valor(citacion, "AR_BL_VALIDADO"),
        "ing_bl": _dato_valor(citacion, "ING_BL"),
        "cantidad_disponible_planificada": _json_safe(
            getattr(detalle, "CDO_NCANTIDAD_DISPONIBLE", None)
        ),
        "peso_informado_guia_kg": _json_safe(peso_informado_kg),
        "quantity": _json_safe(quantity),
        "quantity_source": f"DATO_OPERACION.{CAMPO_PESO_INFORMADO_GUIA} / 1000",
        "quantity_unit": UNIDAD_SAP_TONELADA_METRICA,
        "almacen_destino_planificado": _clean_text(
            getattr(detalle, "CDO_CALMACEN_DESTINO", "")
        ),
        "estanque_destino_planificado": _clean_text(
            getattr(detalle, "CDO_CESTANQUE_DESTINO", "")
        ),
        "warehouse_code": warehouse_code,
        "destino_sap_inicial": warehouse_code,
        "folio_prefix": folio_prefix,
        "folio_number": folio_number,
        "series": _draft_series(citacion.EP_NID_id),
        "endpoint": "/PurchaseDeliveryNotes",
        "datos_documentales": _json_safe(datos_documentales),
        "fechas_documentales_sap": fechas_documentales,
    }

    if detalle:
        validations.append("Snapshot operacional de planificacion encontrado.")
    else:
        errors.append("La citacion no tiene detalle operacional persistido.")

    if doc_entry:
        validations.append(f"BaseEntry/DocEntry preparado: {doc_entry}")
    else:
        errors.append("Falta DocEntry del Purchase Order SAP.")

    if source_data["item_code"]:
        validations.append(f"ItemCode planificado: {source_data['item_code']}")
    else:
        errors.append("Falta ItemCode en el detalle operacional.")

    if source_data["card_code"]:
        validations.append(f"Proveedor SAP planificado: {source_data['card_code']}")
    else:
        errors.append("Falta CardCode del proveedor en el detalle operacional.")

    if quantity is None or quantity <= 0:
        errors.append(
            "No se puede crear el Ingreso SAP: falta un peso informado valido "
            f"en {CAMPO_PESO_INFORMADO_GUIA}."
        )
    else:
        validations.append(
            "Quantity convertida desde el peso informado: "
            f"{_decimal_text(peso_informado_kg)} kg / 1000 = "
            f"{_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}."
        )

    if warehouse_code:
        validations.append(f"WarehouseCode de bodega virtual: {warehouse_code}")
    else:
        errors.append(
            "No está configurada la bodega virtual SAP para Contenedor a Piso 1."
        )

    contenedor_revision = _contenedor_explicito_revision(citacion, detalle)
    if contenedor_revision is not None:
        source_data["contenedor_revision"] = contenedor_revision

    if folio_errors:
        errors.extend(folio_errors)
    else:
        validations.append(f"FolioPrefixString: {folio_prefix}")
        validations.append(f"FolioNumber: {folio_number}")

    documentos_faltantes = [
        nombre.upper()
        for nombre in ("cda", "di", "bl", "nave_naviera", "fecha_produccion", "fecha_vencimiento", "sui")
        if not _clean_text(datos_documentales.get(nombre))
    ]
    if documentos_faltantes:
        warnings.append(
            "Datos documentales aun no informados: " + ", ".join(documentos_faltantes) + "."
        )
    else:
        validations.append("Snapshot documental completo disponible.")

    purchase_order_summary: Dict[str, Any] = {}
    selected_line_summary: Dict[str, Any] = {}
    if doc_entry and warehouse_code and not errors:
        try:
            config = load_config(citacion.EP_NID_id)
            source_data["company_db"] = config.company_db
            source_data["sap_username"] = config.username
            fecha_sistema_sap = obtener_fecha_sistema_sap(config.company_db, empresa_id=citacion.EP_NID_id)
            source_data["sap_system_date"] = fecha_sistema_sap
            source_data["posting_date_source"] = "HANA CURRENT_DATE"
            validations.append(
                f"Fecha de sistema SAP/HANA: {fecha_sistema_sap}"
            )
            client = SapServiceLayerClient(config)
            client.login()
            purchase_order = client.get_json(
                f"PurchaseOrders({doc_entry})",
                f"PurchaseOrders({doc_entry})",
            )
            purchase_order_summary = {
                "DocEntry": purchase_order.get("DocEntry") or doc_entry,
                "DocNum": purchase_order.get("DocNum"),
                "CardCode": purchase_order.get("CardCode") or source_data["card_code"],
                "CardName": purchase_order.get("CardName") or source_data["card_name"],
                "DocStatus": purchase_order.get("DocumentStatus") or purchase_order.get("DocStatus"),
            }
            validations.append("Purchase Order consultada en SAP en modo lectura.")

            from apps.home.services.saldo_peso_guia import linea_guardada
            citation_data = {
                **source_data,
                "cantidad_disponible": source_data["cantidad_disponible_planificada"],
            }
            try:
                citation_data['line_num'] = linea_guardada(citacion, doc_entry, source_data['item_code'])
            except (ValueError, KeyError, TypeError) as exc:
                errors.append(str(exc))
                citation_data['line_num'] = -1
            selected_line, match_reason = find_matching_purchase_order_line(
                purchase_order,
                citation_data,
            )
            if not selected_line:
                errors.append(match_reason)
            else:
                numero_linea = next(
                    (
                        index + 1
                        for index, line in enumerate(
                            purchase_order.get("DocumentLines") or []
                        )
                        if line is selected_line
                    ),
                    None,
                )
                base_line = _line_num(selected_line)
                if base_line is None:
                    base_line = _clean_int(selected_line.get("_ResolvedBaseLine"))
                item_code = _line_item_code(selected_line) or source_data["item_code"]
                source_data.update({
                    "base_line": base_line,
                    "numero_linea_lote": numero_linea,
                    "item_code_sap": item_code,
                    "card_code_sap": purchase_order_summary["CardCode"],
                    "card_name_sap": purchase_order_summary["CardName"],
                })
                try:
                    if requiere_apertura:
                        batches = apertura_prosesa.preparar(citacion, quantity, doc_entry, item_code, base_line)
                        source_data["lotes_apertura"] = batches
                    else:
                        lote_sap = generar_lote_sap_recepcion_prosesa_piso_1(
                            item_code,
                            numero_linea=numero_linea,
                        )
                        source_data["lote_sap"] = _json_safe(lote_sap)
                        validations.append(
                            "Lote SAP calculado desde el correlativo HANA: "
                            f"{lote_sap['batch_number']}."
                        )
                except (GoodsReceiptDraftError, SapDiApiError, ValidationError, apertura_prosesa.apertura.CatalogoSernapescaNoDisponible) as exc:
                    errors.append(
                        f"No fue posible generar el lote SAP para el ItemCode "
                        f"{item_code}: {exc}"
                    )
                remaining = _line_open_quantity(selected_line)
                line_status = _clean_text(selected_line.get("LineStatus"))
                sap_quantity_unit = _clean_text(
                    selected_line.get("UoMCode") or selected_line.get("MeasureUnit")
                )
                source_data.update({
                    "remaining_open_quantity": _json_safe(remaining),
                    "sap_quantity_unit": sap_quantity_unit,
                })
                selected_line_summary = {
                    "BaseEntry": doc_entry,
                    "BaseLine": base_line,
                    "LineNum": base_line,
                    "NumeroLineaNegocio": numero_linea,
                    "ItemCode": item_code,
                    "ItemDescription": (
                        selected_line.get("ItemDescription")
                        or selected_line.get("Dscription")
                        or ""
                    ),
                    "Quantity": _json_safe(selected_line.get("Quantity")),
                    "RemainingOpenQuantity": _json_safe(
                        _line_open_quantity(selected_line)
                    ),
                    "UoMCode": selected_line.get("UoMCode") or "",
                    "MeasureUnit": selected_line.get("MeasureUnit") or "",
                    "LineStatus": selected_line.get("LineStatus") or "",
                    "U_NXContenedor": selected_line.get("U_NXContenedor") or "",
                }
                validations.append(match_reason)
                if base_line is None:
                    errors.append("No fue posible resolver BaseLine del Purchase Order.")
                else:
                    validations.append(f"BaseLine preparado: {base_line}")
                if line_status and line_status != "bost_Open":
                    errors.append(f"Linea SAP no esta abierta: {line_status}")
                else:
                    validations.append("Linea SAP esta abierta.")
                if not sap_quantity_unit:
                    warnings.append(
                        "La linea SAP no informa UoMCode/MeasureUnit; "
                        "Quantity se preparara en MT segun la regla del flujo."
                    )
                elif sap_quantity_unit.upper() != UNIDAD_SAP_TONELADA_METRICA:
                    errors.append(
                        "La cantidad informada esta expresada en MT, pero la linea SAP "
                        f"usa {sap_quantity_unit}."
                    )
                if remaining is None:
                    warnings.append(
                        "No fue posible determinar RemainingOpenQuantity; "
                        "el saldo se conserva solo como diagnostico."
                    )
                elif quantity is not None and quantity > remaining:
                    warnings.append(
                        "La cantidad informada "
                        f"({_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}) supera "
                        "la cantidad abierta disponible en SAP "
                        f"({_decimal_text(remaining)} {sap_quantity_unit or UNIDAD_SAP_TONELADA_METRICA}); "
                        "SAP validara el documento al enviarlo."
                    )
                elif quantity is not None and quantity < remaining:
                    warnings.append(
                        "La cantidad informada "
                        f"({_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}) es menor "
                        "que la cantidad abierta disponible en SAP "
                        f"({_decimal_text(remaining)} {sap_quantity_unit or UNIDAD_SAP_TONELADA_METRICA})."
                    )
                elif quantity is not None:
                    validations.append(
                        "Quantity coincide con RemainingOpenQuantity: "
                        f"{_decimal_text(quantity)} {sap_quantity_unit or UNIDAD_SAP_TONELADA_METRICA}."
                    )
        except HTTPError as exc:
            errors.append(f"Error HTTP al consultar Purchase Order: {exc}")
            source_data["sap_error"] = _extract_sap_error(exc)
        except SapServiceLayerProbeError as exc:
            errors.append(f"Error Service Layer: {exc}")
        except (GoodsReceiptDraftError, SapDiApiError) as exc:
            errors.append(f"No fue posible obtener la fecha SAP: {exc}")
        finally:
            if client:
                client.logout()

    payload: Dict[str, Any] = {}
    if (
        not errors
        and selected_line_summary
        and quantity is not None
        and fecha_sistema_sap
        and (batches if requiere_apertura else lote_sap)
    ):
        if requiere_apertura is False:
            lote_unico = {
                "BatchNumber": lote_sap["batch_number"],
                "Quantity": _json_safe(quantity),
                "ExpiryDate": fechas_documentales["fecha_vencimiento"].split("T", 1)[0],
            }
            if fechas_documentales.get("fecha_produccion"):
                lote_unico["ManufacturingDate"] = fechas_documentales["fecha_produccion"].split("T", 1)[0]
            batches = [lote_unico]
        document_line = {
            "LineNum": 0,
            "ItemCode": selected_line_summary["ItemCode"],
            "Quantity": _json_safe(quantity),
            "BaseType": 22,
            "BaseEntry": doc_entry,
            "BaseLine": selected_line_summary["BaseLine"],
            "WarehouseCode": warehouse_code,
            "BatchNumbers": batches,
        }
        udf_documentales_confirmados = {
            "U_HCO_FVEN": fechas_documentales.get("fecha_produccion"),
            "U_NXFlote": fechas_documentales.get("fecha_vencimiento"),
        }
        document_line.update({
            campo_sap: valor
            for campo_sap, valor in udf_documentales_confirmados.items()
            if _clean_text(valor)
        })
        try:
            agregar_sal_disponible(citacion, document_line)
        except ValueError as exc:
            errors.append(str(exc))
        fecha_accion = fecha_sistema_sap
        payload = {
            "DocType": "dDocument_Items",
            "DocDate": fecha_accion,
            "DocDueDate": fecha_accion,
            "CardCode": (
                _clean_text(purchase_order_summary.get("CardCode"))
                or source_data["card_code"]
            ),
            "FolioPrefixString": folio_prefix,
            "FolioNumber": folio_number,
            "Series": _draft_series(citacion.EP_NID_id),
            "Reference2": referencia_recepcion_sbh(citacion),
            "TaxDate": fecha_accion,
            "DocumentLines": [document_line],
        }
        if errors:
            payload = None

    document_boundary = {
        "status": "READY" if payload else "INVALID",
        "post_allowed": bool(payload),
    }
    return {
        "ready_for_post": bool(payload),
        "document_type": "PurchaseDeliveryNotes",
        "endpoint": "/PurchaseDeliveryNotes",
        "flow": "RECEPCION_PROSESA_CONTENEDOR_PISO_1",
        "payload": payload,
        "source_data": source_data,
        "purchase_order": purchase_order_summary,
        "selected_line": selected_line_summary,
        "validations": validations,
        "warnings": warnings,
        "errors": errors,
        "document_boundary": document_boundary,
    }


def build_goods_receipt_draft_preview_prosesa_contenedor_piso_1(
    citacion: CITACION,
) -> Dict[str, Any]:
    """Alias transitorio; Piso 1 ya construye un PurchaseDeliveryNote real."""
    return build_purchase_delivery_note_prosesa_contenedor_piso_1(citacion)


def preparar_recepcion_prosesa_contenedor_piso_1_para_draft(
    citacion: CITACION,
) -> Dict[str, Any]:
    """Alias compatible del builder ya definido para Piso 1."""
    return build_purchase_delivery_note_prosesa_contenedor_piso_1(citacion)


def _draft_series(empresa_id=None) -> int:
    default = getattr(settings, "SAP_GOODS_RECEIPT_DRAFT_SERIES", DEFAULT_DRAFT_SERIES)
    value = company_value(empresa_id, 'GOODS_RECEIPT_DRAFT_SERIES', default=default) if empresa_id is not None else default
    return int(value)


def _draft_object_code() -> str:
    return str(getattr(settings, "SAP_GOODS_RECEIPT_DRAFT_OBJECT_CODE", DEFAULT_DRAFT_OBJECT_CODE))


def _extract_sap_error(exc: Exception) -> Dict[str, Any]:
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    data: Any = None
    if response is not None:
        try:
            data = response.json()
        except ValueError:
            data = getattr(response, "text", "")
    return {
        "status_code": status_code,
        "error": str(exc),
        "data": data,
    }


def _existing_draft_log(citacion: CITACION) -> Optional[OPERACION_PLANTA_LOG]:
    return (
        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion,
            OPL_CPASO__in=[LOG_BORRADOR_SAP_ENVIADO],
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        .select_related("US_NID")
        .order_by("-OPL_FFECHAREGISTRO")
        .first()
    )


def _parse_log_json(log: Optional[OPERACION_PLANTA_LOG]) -> Dict[str, Any]:
    if not log:
        return {}
    try:
        data = json.loads(log.OPL_COBSERVACION or "{}")
    except (TypeError, ValueError):
        return {"raw": log.OPL_COBSERVACION or ""}
    return data if isinstance(data, dict) else {"raw": log.OPL_COBSERVACION or ""}


def get_goods_receipt_draft_status(citacion: CITACION) -> Dict[str, Any]:
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return transferencia_sbh.estado_borrador_transferencia(citacion)
    log = _existing_draft_log(citacion)
    if not log:
        return {
            "sent": False,
            "label": "Pendiente de generar",
        }
    data = _parse_log_json(log)
    response = data.get("response") if isinstance(data.get("response"), dict) else {}
    return {
        "sent": True,
        "label": "Borrador SAP creado",
        "usuario": log.US_NID.username if log.US_NID else "",
        "fecha_hora": timezone.localtime(log.OPL_FFECHAREGISTRO).strftime("%d/%m/%Y %H:%M"),
        "status_code": data.get("status_code"),
        "docentry": response.get("DocEntry") or response.get("DocEntry".lower()),
        "docnum": response.get("DocNum") or response.get("DocNum".lower()),
        "response": response,
    }


def _purchase_delivery_note_piso_1_log(
    citacion: CITACION,
    *,
    completed_only: bool = False,
) -> Optional[OPERACION_PLANTA_LOG]:
    queryset = OPERACION_PLANTA_LOG.objects.filter(
        CI_NID=citacion,
        OPL_CPASO=LOG_PURCHASE_DELIVERY_NOTE_PROSESA_PISO_1,
    )
    if completed_only:
        queryset = queryset.filter(
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
    return (
        queryset.select_related("US_NID")
        .order_by("-OPL_FFECHAREGISTRO", "-id")
        .first()
    )


def _lotes_para_conciliar(linea):
    lotes = linea.get('BatchNumbers') or []
    return sorted((b['BatchNumber'], Decimal(str(b['Quantity']))) for b in lotes)


def _verificar_recepcion_recuperada(documento, payload, docentry):
    if (int(documento['DocEntry']) != docentry
            or documento.get('Cancelled') != 'tNO'
            or any(documento.get(k) != payload[k] for k in
                   ('Reference2', 'CardCode', 'FolioPrefixString', 'FolioNumber'))):
        raise ValueError('Referencia, proveedor, guia o vigencia del documento SAP no coinciden.')
    esperadas = payload['DocumentLines']
    actuales = documento.get('DocumentLines') or []
    if not esperadas or len(actuales) != len(esperadas):
        raise ValueError('Las lineas del ingreso no coinciden.')
    for original, actual in zip(esperadas, actuales):
        if (any(actual.get(k) != original[k] for k in
                ('BaseType', 'BaseEntry', 'BaseLine', 'ItemCode', 'WarehouseCode'))
                or _as_decimal(actual.get('Quantity')) != Decimal(str(original['Quantity']))):
            raise ValueError('Pedido, linea, articulo, bodega o cantidad del ingreso distintos.')
        if _lotes_para_conciliar(actual) != _lotes_para_conciliar(original):
            raise ValueError('Los lotes del documento SAP no coinciden.')
    verificar_ticket(documento, payload)


def _conciliar_recepcion_por_referencia(citacion, user, estado, *, borrador=False):
    # Solo GET sobre la intencion persistida. No recalcular lote, SAL ni cantidad.
    pendiente = {'success': False, 'outcome_unknown': True, 'status': estado,
                 'message': 'Resultado incierto. Concilie antes de volver a enviar.'}
    payload = estado.get('request_json') or {}
    ref = referencia_recepcion_sbh(citacion)
    if payload.get('Reference2') != ref or not estado.get('company_db'):
        return pendiente
    entidad = 'Drafts' if borrador else 'PurchaseDeliveryNotes'
    client = None
    try:
        config = load_config(citacion.EP_NID_id)
        if config.company_db != estado['company_db']:
            raise ValueError('La sociedad SAP del intento cambio.')
        client = SapServiceLayerClient(config)
        client.login()
        pagina = client.get_json(f"{entidad}?$select=DocEntry&$filter=Reference2 eq '{ref}'",
                                 'Conciliar recepcion SBH por citacion')
        candidatos = pagina.get('value')
        if (not isinstance(candidatos, list) or len(candidatos) != 1
                or pagina.get('odata.nextLink') or pagina.get('@odata.nextLink')):
            raise ValueError('Se requiere un unico documento SAP para esta referencia.')
        entry = int(candidatos[0]['DocEntry'])
        if entry <= 0 or (estado.get('docentry') and int(estado['docentry']) != entry):
            raise ValueError('DocEntry SAP diferente al informado.')
        doc = client.get_json(f'{entidad}({entry})', 'Verificar documento recuperado SBH')
        if borrador and (doc.get('DocumentStatus') != 'bost_Open'
                         or str(doc.get('DocObjectCode')) not in ('20', 'oPurchaseDeliveryNotes')):
            raise ValueError('El borrador no es una entrada de mercancias abierta.')
        _verificar_recepcion_recuperada(doc, payload, entry)
        with transaction.atomic():
            CITACION.objects.select_for_update().get(pk=citacion.pk, EP_NID_id=2)
            consultar = get_goods_receipt_draft_guide_status if borrador else get_purchase_delivery_note_prosesa_piso_1_status
            vigente = consultar(citacion)
            if vigente.get('sent'):
                if _clean_int(vigente.get('docentry')) != entry:
                    raise ValueError('SAP y TerraView informan distintos DocEntry.')
            else:
                if (not vigente.get('outcome_unknown') or vigente.get('request_json') != payload
                        or vigente.get('company_db') != config.company_db):
                    raise ValueError('Cambio el intento local. Actualice la pantalla.')
                guardar = _save_guide_send_log if borrador else _save_purchase_delivery_note_piso_1_log
                respuesta = {k: doc[k] for k in ('DocEntry', 'DocNum', 'Reference2') if k in doc}
                guardar(citacion, user, success=True, payload=payload, response=respuesta,
                        company_db=config.company_db, sap_username=config.username)
        return {'success': True, 'reused': True, 'response': doc, 'status': consultar(citacion),
                'message': f'Documento SAP {entry} conciliado sin repetir el envio.'}
    except (ValueError, KeyError, TypeError, InvalidOperation, SapServiceLayerProbeError, RequestException, TimeoutError) as exc:
        return {**pendiente, 'message': f'Pendiente de conciliacion SAP. {exc}'}
    finally:
        if client:
            client.logout()


def _bloqueo_ingreso_directo(citacion):
    # Conservar la intención del primer envío, incluido su SAL si ya existía.
    intento = _purchase_delivery_note_piso_1_log(citacion)
    if intento and (_parse_log_json(intento).get('sap_error') or {}).get('outcome_unknown'):
        return {'success': False, 'outcome_unknown': True,
                'message': 'Resultado SAP incierto. Concilie la entrada, pedido y guía antes de otro POST.',
                'status': get_purchase_delivery_note_prosesa_piso_1_status(citacion)}
    return None


def get_purchase_delivery_note_prosesa_piso_1_status(
    citacion: CITACION,
) -> Dict[str, Any]:
    log = _purchase_delivery_note_piso_1_log(citacion)
    if not log:
        return {
            "sent": False,
            "created": False,
            "local_status": "Pendiente de crear",
            "sap_status": "No enviado",
            "label": "Pendiente de crear",
            "endpoint": "/PurchaseDeliveryNotes",
        }
    data = _parse_log_json(log)
    response = data.get("response") if isinstance(data.get("response"), dict) else {}
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    document_line = (payload.get("DocumentLines") or [{}])[0]
    batch = (document_line.get("BatchNumbers") or [{}])[0]
    success = bool(data.get("success")) and (
        log.OPL_CESTADO == OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
    )
    pendiente = bool((data.get('sap_error') or {}).get('outcome_unknown'))
    etiqueta = "Ingreso SAP creado" if success else "Error al crear Ingreso SAP"
    return {
        "sent": success,
        "created": success,
        "outcome_unknown": pendiente,
        "local_status": "Pendiente de conciliación" if pendiente else etiqueta,
        "sap_status": "Resultado incierto" if pendiente else ("Creado en SAP" if success else "Rechazado/no creado en SAP"),
        "label": "Pendiente de conciliación" if pendiente else etiqueta,
        "status_code": data.get("status_code"),
        "endpoint": data.get("endpoint") or "/PurchaseDeliveryNotes",
        "docentry": response.get("DocEntry") or response.get("docentry"),
        "docnum": response.get("DocNum") or response.get("docnum"),
        "response": response,
        "response_json": response or data.get("sap_error") or {},
        "request_json": payload,
        "item_code": data.get("item_code") or document_line.get("ItemCode"),
        "batch_number": data.get("batch_number") or batch.get("BatchNumber"),
        "correlativo": data.get("correlativo"),
        "quantity": data.get("quantity") or document_line.get("Quantity"),
        "sap_error": data.get("sap_error"),
        "sap_error_message": data.get("sap_error_message") or "",
        "company_db": data.get("company_db"),
        "sap_username": data.get("sap_username"),
        "usuario": log.US_NID.username if log.US_NID else "",
        "fecha_hora": timezone.localtime(log.OPL_FFECHAREGISTRO).strftime(
            "%d/%m/%Y %H:%M"
        ),
    }


def _save_purchase_delivery_note_piso_1_log(
    citacion: CITACION,
    user: Any,
    *,
    success: bool,
    payload: Dict[str, Any],
    status_code: Optional[int] = None,
    response: Optional[Dict[str, Any]] = None,
    sap_error: Optional[Dict[str, Any]] = None,
    company_db: str = "",
    sap_username: str = "",
) -> OPERACION_PLANTA_LOG:
    document_line = (payload.get("DocumentLines") or [{}])[0]
    batch = (document_line.get("BatchNumbers") or [{}])[0]
    batch_number = _clean_text(batch.get("BatchNumber"))
    correlativo = None
    if batch_number:
        partes_lote = batch_number.rsplit("-", 2)
        correlativo = _clean_int(partes_lote[-2]) if len(partes_lote) == 3 else None
    log_data = {
        "accion": LOG_PURCHASE_DELIVERY_NOTE_PROSESA_PISO_1,
        "document_type": "PurchaseDeliveryNotes",
        "endpoint": "/PurchaseDeliveryNotes",
        "success": success,
        "company_db": company_db,
        "sap_username": sap_username,
        "citacion": citacion.id,
        "status_code": status_code,
        "item_code": document_line.get("ItemCode"),
        "batch_number": batch_number,
        "correlativo": correlativo,
        "quantity": batch.get("Quantity") or document_line.get("Quantity"),
        "docentry": (response or {}).get("DocEntry") or (response or {}).get("docentry"),
        "docnum": (response or {}).get("DocNum") or (response or {}).get("docnum"),
        "payload": payload,
        "response": response or {},
        "sap_error": sap_error,
        "sap_error_message": _sap_error_message(sap_error),
        "usuario": getattr(user, "username", ""),
        "fecha_hora": timezone.localtime(timezone.now()).strftime(
            "%d/%m/%Y %H:%M:%S"
        ),
    }
    return OPERACION_PLANTA_LOG.objects.create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=LOG_PURCHASE_DELIVERY_NOTE_PROSESA_PISO_1,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=(
            OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
            if success
            else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
        ),
        OPL_COBSERVACION=json.dumps(log_data, ensure_ascii=False),
    )


def get_goods_receipt_draft_guide_status(citacion: CITACION) -> Dict[str, Any]:
    if es_recepcion_estanque_sbh(citacion):
        from apps.home.services.sbh_transporte import aviso_recorte
        from apps.home.models import INGRESO_SAP_SBH
        registro = INGRESO_SAP_SBH.objects.filter(CI_NID=citacion).first()
        prep = registro.preparacion if registro else {}
        if prep.get('borrador_docentry') or prep.get('borrador_error_longitud'):
            error = prep.get('borrador_error', '')
            solicitud = prep.get('borrador_payload')
            if 'recuperacion_sbh_importacion_v1' in prep:
                from apps.home.services.recuperacion_sbh import vigente
                solicitud = vigente(registro)
            return {'sent': prep.get('borrador_estado') == 'CONFIRMADO' and bool(prep.get('borrador_docentry')),
                    'docentry': prep.get('borrador_docentry'), 'docnum': prep.get('borrador_docnum'),
                    'aviso_transporte': aviso_recorte(prep),
                    'request_json': solicitud, 'response_json': prep.get('borrador_respuesta'),
                    'sap_error_message': error,
                    'diferencias_transporte': prep.get('borrador_diferencias_transporte', []),
                    'error_transporte': error if prep.get('borrador_error_longitud') or prep.get('borrador_diferencias_transporte') else ''}
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return transferencia_sbh.estado_borrador_transferencia(citacion)
    log = (
        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion,
            OPL_CPASO__in=[LOG_BORRADOR_SAP_GUIA_ENVIO, LOG_BORRADOR_SAP_GUIA_ENVIO_LEGACY],
        )
        .select_related("US_NID")
        .order_by("-OPL_FFECHAREGISTRO", "-id")
        .first()
    )
    if not log:
        estado = {
            "sent": False,
            "local_status": "Pendiente de generar",
            "sap_status": "No enviado",
        }
        if es_recepcion_estanque_sbh(citacion) and prep.get('borrador_error'):
            estado['sap_error_message'] = prep['borrador_error']
        return estado

    data = _parse_log_json(log)
    response = data.get("response") if isinstance(data.get("response"), dict) else {}
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    line = (payload.get("DocumentLines") or [{}])[0] if isinstance(payload.get("DocumentLines"), list) else {}
    batch = (line.get("BatchNumbers") or [{}])[0] if isinstance(line.get("BatchNumbers"), list) else {}
    success = bool(data.get("success")) and log.OPL_CESTADO == OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
    return {
        "sent": success,
        "local_status": "Borrador enviado" if success else "Borrador generado para revision",
        "sap_status": "Creado en SAP QA" if success else "Error al crear en SAP QA",
        "status_code": data.get("status_code"),
        "endpoint": data.get("endpoint") or "/Drafts",
        "docentry": response.get("DocEntry") or response.get("docentry"),
        "docnum": response.get("DocNum") or response.get("docnum"),
        "response": response,
        "response_json": response or data.get("sap_error") or {},
        "request_json": payload,
        "sap_error": data.get("sap_error"),
        "sap_error_message": data.get("sap_error_message") or "",
        "company_db": data.get("company_db"),
        "sap_username": data.get("sap_username"),
        "usuario": log.US_NID.username if log.US_NID else "",
        "fecha_hora": timezone.localtime(log.OPL_FFECHAREGISTRO).strftime("%d/%m/%Y %H:%M"),
        "card_code": payload.get("CardCode") or "",
        "item_code": line.get("ItemCode") or "",
        "quantity": line.get("Quantity") or "",
        "batch_number": batch.get("BatchNumber") or "",
        "base_entry": line.get("BaseEntry") or "",
        "base_line": line.get("BaseLine") if line.get("BaseLine") is not None else "",
        'aviso_transporte': data.get('aviso_transporte', ''),
        "outcome_unknown": bool((data.get('sap_error') or {}).get('outcome_unknown')),
    }



@citation_destination
def build_goods_receipt_draft_preview(
    citacion: CITACION,
    *,
    origen_cantidad: str = ORIGEN_CANTIDAD_PESAJE_SALIDA,
    cantidad_informada: Any = None,
    cantidad_apertura_qa: Any = None,
    lotes_locales: bool = False,
) -> Dict[str, Any]:
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return transferencia_sbh.build_stock_transfer_draft_preview(citacion)
    if es_recepcion_prosesa_contenedor_piso_1(citacion):
        return build_purchase_delivery_note_prosesa_contenedor_piso_1(citacion)

    validations: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []
    client: Optional[SapServiceLayerClient] = None

    detalle = _latest_detail(citacion)
    doc_entry = _resolve_doc_entry(citacion, detalle)
    aplica_documentos_prosesa = es_recepcion_prosesa_descarga_camion(citacion, detalle)
    aplica_documentos_estanque_sbh = es_recepcion_estanque_sbh(citacion)
    aplica_borrador_sbh = es_recepcion_borrador_sbh(citacion)
    normaliza_peso_guia_estanque_sbh = bool(
        origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
        and (aplica_documentos_estanque_sbh or aplica_borrador_sbh)
    )
    datos_documentales = (
        resolver_datos_documentales_estanque_sbh(citacion, detalle)
        if aplica_documentos_estanque_sbh
        else resolver_datos_documentales_recepcion(citacion, detalle)
        if aplica_documentos_prosesa else {}
    )
    datos_transporte = (
        resolver_datos_transporte_recepcion(citacion)
        if aplica_documentos_prosesa
        else {}
    )
    cabecera_transporte_sbh = {}
    aviso_transporte = ''
    if aplica_borrador_sbh:
        from apps.home.services.sbh_transporte import completar_cabecera, aviso_recorte
        try:
            recorte = completar_cabecera(citacion, cabecera_transporte_sbh)
            aviso_transporte = aviso_recorte({'borrador_recorte_transporte': recorte})
        except ValueError as exc:
            errors.append(str(exc))
    if aplica_documentos_estanque_sbh:
        from apps.home.services.sbh_transporte import cabecera
        try:
            cabecera_transporte_sbh = cabecera(citacion)
        except ValueError as exc:
            errors.append(str(exc))
    fechas_documentales: Dict[str, str] = {}
    if aplica_documentos_prosesa or aplica_documentos_estanque_sbh:
        for campo, etiqueta in (
            ("fecha_produccion", "Fecha de produccion"),
            ("fecha_vencimiento", "Fecha de vencimiento"),
        ):
            valor_fecha = _clean_text(datos_documentales.get(campo))
            if not valor_fecha:
                continue
            fecha_normalizada = normalizar_fecha_documental_sap(valor_fecha)
            if fecha_normalizada:
                fechas_documentales[campo] = fecha_normalizada
                validations.append(f"{etiqueta} valida para SAP: {fecha_normalizada}")
            else:
                errors.append(
                    f"{etiqueta} invalida para SAP: {valor_fecha}. "
                    "Use DDMMAAAA, DD/MM/AAAA, DD-MM-AAAA o AAAA-MM-DD."
                )
    if aplica_documentos_estanque_sbh and not lotes_locales:
        # Estanque SBH sin apertura confirmada: SUI opcional con Calidad en patio o planta.
        sui_opcional = getattr(detalle, "CDO_BREQUIERE_APERTURA_LOTE", None) is False
        if (
            _clean_text(datos_documentales.get("tipo_recepcion")).upper() != "NACIONAL"
            and not _clean_text(datos_documentales.get("sui"))
            and not sui_opcional
        ):
            errors.append("No se puede aprobar: falta SUI del ingreso de camion en patio.")
        if not _clean_text(datos_documentales.get("fecha_vencimiento")):
            errors.append("No se puede aprobar: falta fecha de vencimiento del producto.")

    if cantidad_apertura_qa is not None:
        from apps.integrations.sap_b1.sap_config import normalize_sap_environment
        if not aplica_documentos_estanque_sbh or normalize_sap_environment(empresa_id=citacion.EP_NID_id) != 'QA':
            raise GoodsReceiptDraftError('La cantidad de apertura solo prepara borradores de prueba SBH QA.')
        origen_cantidad = 'apertura_qa'
        normaliza_peso_guia_estanque_sbh = False
        quantity = _as_decimal(cantidad_apertura_qa)
    elif origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
        quantity = _as_decimal(
            cantidad_informada
            if cantidad_informada not in [None, ""]
            else _dato_valor(citacion, CAMPO_PESO_INFORMADO_GUIA)
        )
    else:
        origen_cantidad = ORIGEN_CANTIDAD_PESAJE_SALIDA
        quantity = get_exit_weight_from_citation(citacion)

    batch_number = _contenedor_explicito_revision(citacion, detalle)
    if batch_number is None:
        batch_number = get_batch_number_from_citation(citacion)
    folio_prefix, folio_number, folio_errors = get_folio_from_citation(citacion)
    estanque_destino = get_plant_destination_from_citation(citacion, detalle)
    if aplica_borrador_sbh:
        try:
            estanque_destino = _validar_destino_borrador_sbh(detalle)
        except ValueError as exc:
            errors.append(str(exc))

    _log_recepcion_folio(
        citacion,
        folio_prefix,
        folio_number,
        estanque_destino,
    )

    source_data = {
        "citacion": citacion.id,
        "empresa": citacion.EP_NID_id,
        "doc_entry": doc_entry,
        "pedido_sap": _clean_text(
            detalle.CDO_CPEDIDO_SAP if detalle else ""
        ),
        "item_code": _clean_text(
            detalle.CDO_CCODIGO_SAP if detalle else ""
        ),
        "insumo": _clean_text(
            detalle.CDO_CINSUMO if detalle else ""
        ),
        "card_code": _clean_text(
            detalle.CDO_CPROVEEDOR_CODIGO if detalle else ""
        ),
        "card_name": _clean_text(
            detalle.CDO_CPRODUCTOR if detalle else ""
        ),
        "detalle_bl": _clean_text(
            detalle.CDO_CBL_CONTENEDOR if detalle else ""
        ),
        "ar_bl_validado": _dato_valor(
            citacion,
            "AR_BL_VALIDADO",
        ),
        "ing_bl": _dato_valor(
            citacion,
            "ING_BL",
        ),
        "batch_number": batch_number,
        "estanque_destino": estanque_destino,
        "warehouse_code": estanque_destino,
        "origen_cantidad": origen_cantidad,
        **({
            "quantity_unit": UNIDAD_SAP_TONELADA_METRICA,
            "quantity_semantics": "cantidad_informada_guia_mt",
        } if aplica_documentos_prosesa and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA else {}),
        "quantity": _json_safe(quantity),
        "exit_weight": (
            _json_safe(quantity)
            if origen_cantidad == ORIGEN_CANTIDAD_PESAJE_SALIDA
            else None
        ),
        "peso_informado_guia": (
            _json_safe(quantity)
            if origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
            else None
        ),
        "cantidad_disponible": (
            _json_safe(quantity)
            if origen_cantidad == ORIGEN_CANTIDAD_DISPONIBLE
            else _json_safe(
                detalle.CDO_NCANTIDAD_DISPONIBLE
                if detalle
                else None
            )
        ),
        "folio_prefix": folio_prefix,
        "folio_number": folio_number,
        "series": _draft_series(citacion.EP_NID_id),
        "doc_object_code": 20,
        "recepcion_prosesa_descarga_camion": aplica_documentos_prosesa,
        "recepcion_estanque_sbh": aplica_documentos_estanque_sbh,
        "datos_documentales": _json_safe(datos_documentales),
        "datos_transporte": _json_safe(datos_transporte),
        "fechas_documentales_sap": fechas_documentales,
    }

    contenedor_revision = _contenedor_explicito_revision(citacion, detalle)
    if contenedor_revision is not None:
        source_data["contenedor_revision"] = contenedor_revision

    if folio_errors:
        errors.extend(folio_errors)
    else:
        validations.append(
            f"FolioPrefixString: {folio_prefix}"
        )
        validations.append(
            f"FolioNumber: {folio_number}"
        )

    if doc_entry:
        validations.append(
            f"DocEntry encontrado: {doc_entry}"
        )
    else:
        errors.append(
            "No se puede crear Borrador SAP: "
            "falta DocEntry del pedido SAP."
        )

    if source_data["card_code"]:
        validations.append(
            "CardCode proveedor encontrado: "
            f"{source_data['card_code']}"
        )
    else:
        errors.append(
            "No se puede crear Borrador SAP: "
            "falta codigo proveedor SAP."
        )

    if source_data["item_code"]:
        validations.append(
            "Codigo producto SAP encontrado: "
            f"{source_data['item_code']}"
        )
    else:
        errors.append(
            "No se puede crear Borrador SAP: "
            "falta codigo producto SAP."
        )

    if quantity and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
        if normaliza_peso_guia_estanque_sbh:
            validations.append(
                "Peso informado en guia encontrado: "
                f"{_decimal_text(quantity)} kg"
            )
        elif aplica_documentos_prosesa:
            validations.append(
                "Cantidad informada en guia encontrada: "
                f"{_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}"
            )
        else:
            validations.append(
                "Peso informado en guia encontrado: "
                f"{_json_safe(quantity)}"
            )
    elif quantity and origen_cantidad == 'apertura_qa':
        validations.append(f'Cantidad del detalle de apertura: {_decimal_text(quantity)} en la unidad del pedido SAP.')
    elif quantity and origen_cantidad == ORIGEN_CANTIDAD_DISPONIBLE:
        validations.append(
            "Cantidad disponible encontrada: "
            f"{_json_safe(quantity)}"
        )
    elif quantity:
        validations.append(
            "Peso salida encontrado: "
            f"{_json_safe(quantity)}"
        )
    elif origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
        errors.append(
            "No se puede crear Borrador SAP: "
            "falta peso informado."
        )
    else:
        errors.append(
            "No se puede crear Borrador SAP: "
            "falta cantidad/peso informado."
        )

    if batch_number:
        validations.append(
            f"Lote encontrado: {batch_number}"
        )
    else:
        warnings.append(
            "Lote no informado en esta etapa; "
            "se agregara posteriormente."
        )

    if estanque_destino:
        validations.append(
            f"WarehouseCode encontrado: {estanque_destino}"
        )
    else:
        errors.append(
            "La citación no tiene bodega/almacén destino "
            "asignado para WarehouseCode."
        )

    purchase_order: Dict[str, Any] = {}
    selected_line: Optional[Dict[str, Any]] = None

    if aplica_documentos_estanque_sbh:
        source_data["local_validation_error"] = bool(errors)

    if doc_entry and not (aplica_documentos_estanque_sbh and errors):
        try:
            config = load_config(citacion.EP_NID_id)

            source_data["company_db"] = config.company_db
            source_data["sap_username"] = config.username

            client = SapServiceLayerClient(config)
            client.login()

            purchase_order = client.get_json(
                f"PurchaseOrders({doc_entry})",
                f"PurchaseOrders({doc_entry})",
            )

            validations.append(
                "PurchaseOrder encontrada en SAP."
            )

            if aplica_borrador_sbh and purchase_order.get('DocEntry') is not None and _clean_int(purchase_order['DocEntry']) != doc_entry:
                errors.append('SAP devolvió otro pedido de compra.')
            from apps.home.services.saldo_peso_guia import linea_guardada
            try:
                source_data['line_num'] = linea_guardada(citacion, doc_entry, source_data['item_code'])
                if aplica_borrador_sbh and source_data['line_num'] is None:
                    candidatas = [linea for linea in purchase_order.get('DocumentLines', [])
                                  if _line_item_code(linea) == source_data['item_code']]
                    if len(candidatas) != 1 or _line_num(candidatas[0]) is None:
                        raise ValueError('Debe identificar la línea exacta del pedido SAP en planificación.')
                    source_data['line_num'] = _line_num(candidatas[0])
            except (ValueError, KeyError, TypeError) as exc:
                errors.append(str(exc))
                source_data['line_num'] = -1
            selected_line, match_reason = (
                find_matching_purchase_order_line(
                    purchase_order,
                    source_data,
                )
            )

            if selected_line:
                validations.append(match_reason)
            else:
                errors.append(match_reason)

        except HTTPError as exc:
            errors.append(
                "Error HTTP Service Layer al consultar "
                f"PurchaseOrder: {exc}"
            )
            source_data["sap_error"] = _extract_sap_error(exc)

        except SapServiceLayerProbeError as exc:
            errors.append(
                f"Error Service Layer: {exc}"
            )

        finally:
            if client:
                client.logout()

    payload: Dict[str, Any] = {}
    line_summary: Dict[str, Any] = {}

    if selected_line:
        base_line = _line_num(selected_line)

        if base_line is None:
            base_line = _clean_int(
                selected_line.get("_ResolvedBaseLine")
            )

        remaining = _line_open_quantity(selected_line)
        if aplica_borrador_sbh and (remaining is None or not remaining.is_finite() or remaining < 0):
            errors.append('No se pudo verificar el saldo abierto de la línea del pedido SAP.')
        line_status = _clean_text(
            selected_line.get("LineStatus")
        )
        line_item_code = (
            _line_item_code(selected_line)
            or source_data["item_code"]
        )
        card_code = (
            _clean_text(purchase_order.get("CardCode"))
            or source_data["card_code"]
        )
        fecha_accion = timezone.localdate().isoformat()
        line_total = selected_line.get("LineTotal")

        line_summary = {
            "LineNum": base_line,
            "ItemCode": line_item_code,
            "ItemDescription": (
                selected_line.get("ItemDescription")
                or selected_line.get("Dscription")
                or ""
            ),
            "Quantity": selected_line.get("Quantity"),
            "RemainingOpenQuantity": _json_safe(remaining),
            **({
                "UoMCode": selected_line.get("UoMCode") or "",
                "MeasureUnit": selected_line.get("MeasureUnit") or "",
            } if (
                origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
                and (aplica_documentos_prosesa or normaliza_peso_guia_estanque_sbh)
            ) else {}),
            "LineStatus": line_status,
            "U_NXContenedor": (
                selected_line.get("U_NXContenedor")
                or ""
            ),
            "LineTotal": _json_safe(line_total),
        }

        if base_line is not None:
            validations.append(
                f"BaseLine resuelto: {base_line}"
            )
            source_data["base_line"] = base_line
        else:
            errors.append(
                "No se puede crear Borrador SAP: "
                "falta linea del pedido SAP."
            )

        if line_status == "bost_Open" or not line_status:
            validations.append(
                "Linea SAP esta abierta."
            )
        else:
            errors.append(
                f"Linea SAP no esta abierta: {line_status}"
            )

        sap_quantity_unit = _clean_text(
            selected_line.get("UoMCode") or selected_line.get("MeasureUnit")
        )
        if origen_cantidad == 'apertura_qa':
            source_data.update(quantity_source='detalle_apertura', quantity_unit=sap_quantity_unit,
                               quantity_semantics='cantidad_filas_en_unidad_pedido')
        peso_guia_kg = None
        if normaliza_peso_guia_estanque_sbh:
            peso_guia_kg = quantity
            quantity, conversion_factor = convertir_peso_guia_kg_a_unidad_linea_sap(
                peso_guia_kg,
                sap_quantity_unit,
            )
            source_data.update({
                "peso_informado_guia_kg": _json_safe(peso_guia_kg),
                "quantity_source_unit": "kg",
                "sap_quantity_unit": sap_quantity_unit,
                "quantity_unit": sap_quantity_unit,
                "quantity_conversion_factor": _json_safe(conversion_factor),
                "quantity_semantics": "peso_guia_kg_convertido_a_unidad_sap",
                "quantity": _json_safe(quantity),
            })
            if quantity is None:
                errors.append(
                    "No se puede crear Borrador SAP: la linea del pedido no "
                    "informa una unidad KG o MT compatible con el peso de guia en kg."
                )
            elif aplica_borrador_sbh and (not quantity.is_finite() or quantity <= 0):
                errors.append('El peso de guía debe ser positivo.')
            else:
                validations.append(
                    "Peso de guia normalizado para SAP: "
                    f"{_decimal_text(peso_guia_kg)} kg -> "
                    f"{_decimal_text(quantity)} {sap_quantity_unit} "
                    f"(factor {_decimal_text(conversion_factor)})."
                )
        elif aplica_documentos_prosesa and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
            source_data["sap_quantity_unit"] = sap_quantity_unit
        if (
            aplica_documentos_prosesa
            and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
            and sap_quantity_unit
            and sap_quantity_unit.upper() != UNIDAD_SAP_TONELADA_METRICA
        ):
            errors.append(
                "La cantidad informada esta expresada en MT, pero la linea SAP "
                f"usa {sap_quantity_unit}. No se compararan unidades diferentes."
            )

        if quantity and remaining and quantity != remaining:
            quantity_label = (
                "peso informado en guia"
                if origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
                else "detalle de apertura"
                if origen_cantidad == 'apertura_qa'
                else (
                    "cantidad disponible"
                    if origen_cantidad == ORIGEN_CANTIDAD_DISPONIBLE
                    else "peso ticket salida"
                )
            )

            if normaliza_peso_guia_estanque_sbh:
                warnings.append(
                    "El peso informado "
                    f"({_decimal_text(peso_guia_kg)} kg = "
                    f"{_decimal_text(quantity)} {sap_quantity_unit}) "
                    "difiere de la cantidad abierta disponible en SAP "
                    f"({_decimal_text(remaining)} {sap_quantity_unit})."
                )
            elif aplica_documentos_prosesa and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
                warnings.append(
                    "La cantidad informada "
                    f"({_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}) "
                    "difiere de la cantidad abierta disponible en SAP "
                    f"({_decimal_text(remaining)} {sap_quantity_unit or UNIDAD_SAP_TONELADA_METRICA})."
                )
            else:
                warnings.append(
                    f"Quantity del borrador usa {quantity_label} "
                    f"{_json_safe(quantity)}; "
                    "la linea SAP tiene RemainingOpenQuantity "
                    f"{_json_safe(remaining)}. "
                    "Confirmar unidad con SAP antes de enviar."
                )

        quantity_exceeds_remaining = bool(
            quantity is not None
            and remaining is not None
            and quantity > remaining
        )

        quantity_exceeds_message = ""
        if quantity_exceeds_remaining:
            if normaliza_peso_guia_estanque_sbh:
                quantity_exceeds_message = (
                    "El peso informado "
                    f"({_decimal_text(peso_guia_kg)} kg = "
                    f"{_decimal_text(quantity)} {sap_quantity_unit}) "
                    "supera la cantidad abierta disponible en SAP "
                    f"({_decimal_text(remaining)} {sap_quantity_unit})."
                )
            elif aplica_documentos_prosesa and origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA:
                quantity_exceeds_message = (
                    "La cantidad informada "
                    f"({_decimal_text(quantity)} {UNIDAD_SAP_TONELADA_METRICA}) "
                    "supera la cantidad abierta disponible en SAP "
                    f"({_decimal_text(remaining)} {sap_quantity_unit or UNIDAD_SAP_TONELADA_METRICA}). "
                    "El borrador se creara para revision manual en SAP."
                )
            else:
                quantity_exceeds_message = (
                    "La cantidad informada supera la cantidad "
                    "abierta en SAP. Revisar unidad de medida."
                )
            warnings.append(quantity_exceeds_message)

        source_data["remaining_open_quantity"] = (
            _json_safe(remaining)
        )
        source_data["quantity_exceeds_remaining"] = (
            quantity_exceeds_remaining
        )
        if (
            origen_cantidad == ORIGEN_CANTIDAD_PESO_GUIA
            and (aplica_documentos_prosesa or normaliza_peso_guia_estanque_sbh)
        ):
            source_data["quantity_exceeds_message"] = quantity_exceeds_message

        if (
            not card_code
            and (
                "No se puede crear Borrador SAP: "
                "falta codigo proveedor SAP."
            )
            not in errors
        ):
            errors.append(
                "No se puede crear Borrador SAP: "
                "falta codigo proveedor SAP."
            )

        if (
            not line_item_code
            and (
                "No se puede crear Borrador SAP: "
                "falta codigo producto SAP."
            )
            not in errors
        ):
            errors.append(
                "No se puede crear Borrador SAP: "
                "falta codigo producto SAP."
            )

        valorizacion = None
        if not errors and quantity and base_line is not None and citacion.EP_NID_id == 2:
            from . import recepcion_valorizacion
            try:
                valorizacion = recepcion_valorizacion.condiciones(purchase_order, selected_line, quantity, citacion.EP_NID_id)
                source_data['valorizacion'] = valorizacion
            except ValueError as exc:
                errors.append(str(exc))
        if not errors and quantity and base_line is not None:
            document_line = {
                "LineNum": 0,
                "ItemCode": line_item_code,
                "Quantity": _json_safe(quantity),
                "BaseType": 22,
                "BaseEntry": doc_entry,
                "BaseLine": base_line,
                "WarehouseCode": estanque_destino,
            }

            if aplica_documentos_prosesa:
                udf_documentales = {
                    "U_CDA": datos_documentales.get("cda"),
                    "U_DI": datos_documentales.get("di"),
                    "U_BL": datos_documentales.get("bl"),
                    "U_HCO_NAVIERAS": datos_documentales.get("nave_naviera"),
                    "U_HCO_FVEN": fechas_documentales.get("fecha_produccion"),
                    "U_NXFlote": fechas_documentales.get("fecha_vencimiento"),
                    "U_SUI": datos_documentales.get("sui"),
                }
                document_line.update({
                    campo_sap: valor
                    for campo_sap, valor in udf_documentales.items()
                    if _clean_text(valor)
                })

            if aplica_documentos_estanque_sbh:
                udf_estanque_sbh = {
                    "U_CDA": datos_documentales.get("cda"),
                    "U_DI": datos_documentales.get("di"),
                    "U_HCO_NAVIERAS": datos_documentales.get("nave_naviera"),
                    "U_HCO_FVEN": fechas_documentales.get("fecha_produccion"),
                    "U_NXFlote": fechas_documentales.get("fecha_vencimiento"),
                    "U_SUI": datos_documentales.get("sui"),
                }
                document_line.update({
                    campo_sap: valor
                    for campo_sap, valor in udf_estanque_sbh.items()
                    if _clean_text(valor)
                })

            if valorizacion:
                document_line.update(recepcion_valorizacion.campos_linea(valorizacion))
            elif line_total not in [None, ""]:
                document_line["LineTotal"] = (
                    _json_safe(line_total)
                )

            payload = {
                "DocType": "dDocument_Items",
                "DocDate": fecha_accion,
                "DocDueDate": fecha_accion,
                "CardCode": card_code,
                "FolioPrefixString": folio_prefix,
                "FolioNumber": folio_number,
                "Series": _draft_series(citacion.EP_NID_id),
                "DocObjectCode": 20,
                "TaxDate": fecha_accion,
                "DocumentLines": [
                    document_line
                ],
            }
            if aplica_documentos_estanque_sbh or aplica_borrador_sbh or aplica_documentos_prosesa:
                payload['Reference2'] = referencia_recepcion_sbh(citacion)
            if valorizacion:
                payload['DocCurrency'] = valorizacion['moneda']
                payload['DiscountPercent'] = float(valorizacion['descuento_documento'])
            if aplica_documentos_prosesa:
                udf_transporte = {
                    "U_NXNombreTransporte": datos_transporte.get("nombre_transporte"),
                    "U_NXRutChofer": datos_transporte.get("rut_conductor"),
                    "U_NXNombreChofer": datos_transporte.get("nombre_conductor"),
                    "U_NXTelefonoChofer": datos_transporte.get("telefono_conductor"),
                }
                payload.update({
                    campo_sap: _clean_text(valor)
                    for campo_sap, valor in udf_transporte.items()
                    if _clean_text(valor)
                })
            if aplica_documentos_estanque_sbh and _clean_text(datos_documentales.get("bl")):
                payload["U_HCO_BL"] = datos_documentales["bl"]
            if aplica_documentos_estanque_sbh or aplica_borrador_sbh:
                payload.update(cabecera_transporte_sbh)
            if origen_cantidad == ORIGEN_CANTIDAD_PESAJE_SALIDA:
                try:
                    agregar_sal_disponible(citacion, document_line)
                except ValueError as exc:
                    errors.append(str(exc))
                    payload = None

    if aplica_documentos_estanque_sbh:
        if purchase_order and errors:
            source_data["local_validation_error"] = True
        logger.info(
            "[SAP Recepcion Estanque SBH] citacion_id=%s doc_entry=%s "
            "base_line=%s item_code=%s warehouse_code=%s campos=%s errores=%s",
            citacion.id, doc_entry, source_data.get("base_line"),
            line_summary.get("ItemCode") or source_data["item_code"], estanque_destino,
            {
                campo: {
                    "valor": datos_documentales.get(campo) or "",
                    "fuente": datos_documentales.get("fuentes", {}).get(campo) or "",
                }
                for campo in (
                    "cda", "di", "bl", "nave_naviera", "fecha_produccion",
                    "fecha_vencimiento", "sui",
                )
            },
            errors,
        )

    if aviso_transporte:
        warnings.append(aviso_transporte)
    return {
        'aviso_transporte': aviso_transporte,
        "payload": payload,
        "source_data": source_data,
        "validations": validations,
        "warnings": warnings,
        "errors": errors,
        "selected_line": line_summary,
        "status": get_goods_receipt_draft_status(citacion),
    }



def build_goods_receipt_draft_preview_from_peso_guia(
    citacion: CITACION,
    peso_guia: Any = None,
) -> Dict[str, Any]:
    return build_goods_receipt_draft_preview(
        citacion,
        origen_cantidad=ORIGEN_CANTIDAD_PESO_GUIA,
        cantidad_informada=peso_guia,
    )


def _save_guide_send_log(
    citacion: CITACION,
    user: Any,
    *,
    success: bool,
    company_db: str,
    sap_username: str,
    payload: Dict[str, Any],
    response: Optional[Dict[str, Any]] = None,
    status_code: Optional[int] = None,
    aviso_transporte: str = "",
    sap_error: Optional[Dict[str, Any]] = None,
) -> OPERACION_PLANTA_LOG:
    sap_error_message = _sap_error_message(sap_error) if sap_error else ""
    log_data = {
        "accion": LOG_BORRADOR_SAP_GUIA_ENVIO,
        "success": success,
        "company_db": company_db,
        "sap_username": sap_username,
        "endpoint": "/Drafts",
        "citacion": citacion.id,
        "status_code": status_code,
        "aviso_transporte": aviso_transporte,
        "payload": payload,
        "response": response or {},
        "sap_error": sap_error or {},
        "sap_error_message": sap_error_message,
        "usuario": getattr(user, "username", ""),
        "fecha_hora": timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M:%S"),
    }
    return OPERACION_PLANTA_LOG.objects.create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=LOG_BORRADOR_SAP_GUIA_ENVIO,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE C D",
        OPL_CESTADO=(
            OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
            if success
            else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
        ),
        OPL_COBSERVACION=json.dumps(log_data, ensure_ascii=False),
    )


def _sap_error_message(sap_error: Optional[Dict[str, Any]]) -> str:
    if not sap_error:
        return ""
    data = sap_error.get("data")
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, dict):
                return _clean_text(message.get("value") or message.get("lang"))
            if message:
                return _clean_text(message)
        if data.get("message"):
            return _clean_text(data.get("message"))
    if data:
        return _clean_text(data)
    return _clean_text(sap_error.get("error"))


def _draft_debug_response(
    *,
    preview: Dict[str, Any],
    user: Any,
    status_code: Optional[int] = None,
    response_payload: Any = None,
    sap_error: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    response_json = response_payload
    if response_json in [None, ""]:
        response_json = (sap_error or {}).get("data") if sap_error else {}
    if response_json in [None, ""]:
        response_json = sap_error or {}
    return {
        "request_json": preview.get("payload") or {},
        "response_json": response_json,
        "status_code": status_code,
        "sap_error_message": _sap_error_message(sap_error),
        "endpoint": "/Drafts",
        "fecha_hora": timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M:%S"),
        "usuario": getattr(user, "username", ""),
    }


def _json_pretty(value: Any) -> str:
    if value in [None, ""]:
        return ""
    try:
        return json.dumps(_json_safe(value), indent=2, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _sap_error_short_message(data: Any) -> str:
    if not data:
        return ""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, dict):
                return _clean_text(message.get("value") or message.get("lang"))
            if message:
                return _clean_text(message)
        for key in ("message", "error", "detail"):
            if data.get(key) and not isinstance(data.get(key), (dict, list)):
                return _clean_text(data.get(key))
        if data.get("data"):
            return _sap_error_short_message(data.get("data"))
    return _clean_text(data)


def _latest_update_recepcion_log(citacion: CITACION) -> Optional[OPERACION_PLANTA_LOG]:
    return (
        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion,
            OPL_CPASO__in=[LOG_UPDATE_SAP_RECEPCION_ENVIO, LOG_UPDATE_SAP_RECEPCION_ERROR],
        )
        .select_related("US_NID")
        .order_by("-OPL_FFECHAREGISTRO", "-id")
        .first()
    )


def get_goods_receipt_draft_update_status(citacion: CITACION) -> Dict[str, Any]:
    draft_status = get_goods_receipt_draft_guide_status(citacion)
    peso_salida = get_exit_weight_from_citation(citacion)
    sin_lote = es_recepcion_estanque_sbh(citacion)
    requiere_lote_persistido = False
    lote_persistido = ""
    enviar_lote = _enviar_lote_en_update_draft_recepcion(citacion)
    modo_lote_configurado = MODO_LOTE_NO_APLICA if sin_lote else (
        MODO_LOTE_AUTOMATICO_TERRAVIEW if enviar_lote else MODO_LOTE_MANUAL_SAP
    )
    unidad_pendiente = UNIDAD_SAP_TONELADA_METRICA
    cantidad_pendiente = convertir_peso_salida_kg_a_cantidad_sap_mt(peso_salida)
    if es_recepcion_borrador_sbh(citacion):
        linea = ((draft_status.get('request_json') or {}).get('DocumentLines') or [{}])[0]
        unidad_pendiente = linea.get('UoMCode') or ''
        cantidad_pendiente, _ = convertir_peso_guia_kg_a_unidad_linea_sap(peso_salida, unidad_pendiente)
    log = _latest_update_recepcion_log(citacion)
    if not log:
        return {
            "updated": False,
            "is_error": False,
            "estado": "PENDIENTE",
            "label": "Pendiente de actualizar",
            "result_label": "PENDIENTE",
            "resumen_mensaje": "Debe actualizar el Borrador SAP de recepcion antes de autorizar la salida.",
            "docentry": draft_status.get("docentry") or "",
            "docnum": draft_status.get("docnum") or "",
            "item_code": draft_status.get("item_code") or "",
            "lote": lote_persistido,
            "peso_salida": _json_safe(peso_salida),
            "peso_salida_kg": _json_safe(peso_salida),
            "cantidad_sap": _json_safe(cantidad_pendiente),
            "unidad_sap": unidad_pendiente,
            "lote_enviado": False,
            "modo_lote": modo_lote_configurado,
            "lote_manual": bool(not enviar_lote and not sin_lote),
            "request_json": {},
            "response_json": {},
            "request_json_pretty": "",
            "response_json_pretty": "",
            "status_code": "",
            "error_message": "",
            "endpoint": "",
            "usuario": "",
            "fecha_hora": "",
        }

    data = _parse_log_json(log)
    envio_sap_exitoso = bool(data.get("success")) and log.OPL_CPASO == LOG_UPDATE_SAP_RECEPCION_ENVIO
    lote_log = _clean_text(data.get("lote"))
    lote_final_enviado = bool(data.get("lote_enviado") and lote_log)
    if requiere_lote_persistido:
        lote_final_enviado = bool(
            lote_final_enviado
            and lote_persistido
            and lote_log == lote_persistido
        )
    success = bool(
        envio_sap_exitoso
        and (not requiere_lote_persistido or lote_final_enviado)
    )
    actualizacion_antigua_sin_lote = bool(
        envio_sap_exitoso and requiere_lote_persistido and not lote_final_enviado
    )
    request_json = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    response_json = data.get("response") if isinstance(data.get("response"), dict) else {}
    sap_error = data.get("sap_error") if isinstance(data.get("sap_error"), dict) else {}
    pendiente_verificacion = False
    if es_recepcion_borrador_sbh(citacion) and success and getattr(citacion, 'CI_CESTADO', '') != 'TERMINADO':
        from . import recepcion_borrador_sbh
        pendiente_verificacion = not recepcion_borrador_sbh.vigencia(citacion, draft_status, response_json)
        success = not pendiente_verificacion
    if not response_json and sap_error:
        response_json = sap_error
    error_message = data.get("mensaje_corto") or _sap_error_short_message(sap_error or response_json)
    modo_lote = data.get("modo_lote") or (
        MODO_LOTE_AUTOMATICO_TERRAVIEW if data.get("lote") else modo_lote_configurado
    )
    if sin_lote:
        modo_lote = MODO_LOTE_NO_APLICA
    lote_manual = modo_lote == MODO_LOTE_MANUAL_SAP
    return {
        "updated": success,
        "is_error": not envio_sap_exitoso,
        "estado": "OK" if success else ("PENDIENTE" if pendiente_verificacion else "PENDIENTE_LOTE" if actualizacion_antigua_sin_lote else "ERROR"),
        "label": (
            "Borrador SAP actualizado"
            if success
            else (
                "Debe verificar el borrador con el último SAL" if pendiente_verificacion else "Pendiente de actualizar con lote"
                if actualizacion_antigua_sin_lote
                else "Error al actualizar SAP"
            )
        ),
        "result_label": "OK" if success else ("PENDIENTE" if pendiente_verificacion or actualizacion_antigua_sin_lote else "ERROR"),
        "resumen_mensaje": (
            (
                "Borrador SAP abierto y verificado con el último SAL confirmado."
                if es_recepcion_borrador_sbh(citacion) and response_json.get('sal_confirmado') else
                "Borrador SAP actualizado correctamente con el peso real de salida."
                if sin_lote
                else (
                    "Borrador SAP actualizado con el pesaje de salida. "
                    "Lote pendiente de ingreso manual en SAP."
                    if lote_manual
                    else "Borrador SAP actualizado correctamente con lote y peso de salida."
                )
            )
            if success
            else (
                "Debe actualizar y verificar el mismo borrador con el último SAL confirmado." if pendiente_verificacion else "Genere el Lote SAP y vuelva a actualizar el mismo Borrador SAP."
                if actualizacion_antigua_sin_lote
                else "No se puede autorizar la salida porque la actualizacion SAP fallo."
            )
        ),
        "docentry": data.get("docentry") or draft_status.get("docentry") or "",
        "docnum": data.get("docnum") or draft_status.get("docnum") or "",
        "item_code": data.get("item_code") or draft_status.get("item_code") or "",
        "lote": "" if sin_lote else (lote_persistido or lote_log),
        "peso_salida": data.get("peso_salida") or _json_safe(peso_salida),
        "peso_salida_kg": _json_safe(peso_salida) if pendiente_verificacion else data.get("peso_salida_kg") or data.get("peso_salida") or _json_safe(peso_salida),
        "aviso_saldo": '' if pendiente_verificacion else response_json.get('aviso_saldo', '') or sap_error.get('aviso_saldo', ''),
        "folio_sal": (response_json.get('sal_confirmado') or {}).get('folio', '') if success else '',
        "cantidad_sap": _json_safe(cantidad_pendiente) if pendiente_verificacion else data.get("cantidad_sap") or _json_safe(cantidad_pendiente),
        "unidad_sap": unidad_pendiente if pendiente_verificacion else data.get("unidad_sap") or unidad_pendiente,
        "lote_enviado": bool(data.get("lote_enviado")) if not sin_lote else False,
        "modo_lote": modo_lote,
        "lote_manual": lote_manual,
        "request_json": request_json,
        "response_json": response_json,
        "request_json_pretty": _json_pretty(request_json),
        "response_json_pretty": _json_pretty(response_json),
        "status_code": data.get("status_code") or "",
        "error_message": error_message,
        "endpoint": data.get("endpoint") or "",
        "usuario": log.US_NID.username if log.US_NID else data.get("usuario") or "",
        "fecha_hora": timezone.localtime(log.OPL_FFECHAREGISTRO).strftime("%d/%m/%Y %H:%M"),
    }


def generar_lote_recepcion_sap(item_code: str, *, empresa_id=None) -> str:
    item_code = _clean_text(item_code)
    if not item_code:
        raise GoodsReceiptDraftError("No se puede obtener lote SAP: falta codigo producto SAP.")
    hana_config = load_hana_config(empresa_id=empresa_id)
    company_db = _clean_text(hana_config.get("CompanyDB"))
    if not company_db or not HANA_IDENTIFIER_RE.match(company_db):
        raise SapDiApiError("CompanyDB HANA tiene un formato no valido.")
    sql = f'''
        SELECT 'LOTE-MP-' || "ItemCode" || '-' || ("CUENTA") + 1 || '-001' AS "LOTE"
        FROM "{company_db}"."Add conteo de entradas para lote"
        WHERE "ItemCode" = ?
    '''
    row = _first_row(sql, [item_code], empresa_id=empresa_id)
    lote = _clean_text((row or {}).get("LOTE"))
    if not lote:
        raise GoodsReceiptDraftError("No se pudo obtener lote SAP para el producto.")
    return lote


def obtener_lote_recepcion_sap(citacion: CITACION) -> str:
    dato = (
        DATO_OPERACION.objects.filter(
            CI_NID=citacion,
            SC_NID=citacion.SC_NID,
            CAMP_NID__CA_CCODIGO=CAMPO_LOTE_RECEPCION_SAP,
        )
        .order_by("-id")
        .first()
    )
    return _clean_text(getattr(dato, "DO_CVALOR", ""))


def _guardar_lote_recepcion(citacion: CITACION, user: Any, lote: str) -> None:
    campo = CAMPO.objects.filter(
        EP_NID=citacion.EP_NID,
        CA_CCODIGO=CAMPO_LOTE_RECEPCION_SAP,
        CA_BHABILITADO=True,
    ).first()
    if not campo:
        campo = CAMPO.objects.create(
            EP_NID=citacion.EP_NID,
            US_NID=user,
            CA_CTIPO="TEXTO",
            CA_CCODIGO=CAMPO_LOTE_RECEPCION_SAP,
            CA_CETIQUETA="Lote SAP recepcion",
            CA_CPLACEMARK="Lote SAP recepcion",
            CA_BOBLIGATORIO=False,
            CA_BHABILITADO=True,
            CA_BASIGNARVALOR=False,
        )
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion,
        SC_NID=citacion.SC_NID,
        CAMP_NID=campo,
        defaults={
            "EP_NID": citacion.EP_NID,
            "ET_NID": citacion.ETAPA_ACTUAL,
            "US_NID": user,
            "DO_CVALOR": lote,
            "DO_FFECHAREGISTRO": timezone.now(),
        },
    )


def build_goods_receipt_draft_update_with_salida_lote(
    citacion: CITACION,
    peso_salida: Any = None,
    lote: str = "",
    *,
    enviar_lote: Optional[bool] = None,
) -> Dict[str, Any]:
    errors: List[str] = []
    validations: List[str] = []
    warnings: List[str] = []
    draft_status = get_goods_receipt_draft_guide_status(citacion)
    docentry = _clean_int(draft_status.get("docentry"))
    docnum = draft_status.get("docnum") or ""
    request_json = draft_status.get("request_json") or {}
    line = (request_json.get("DocumentLines") or [{}])[0] if isinstance(request_json.get("DocumentLines"), list) else {}
    item_code = _clean_text(line.get("ItemCode") or draft_status.get("item_code"))
    peso_salida_kg = _as_decimal(
        peso_salida if peso_salida not in [None, ""] else get_exit_weight_from_citation(citacion)
    )
    cantidad_sap = convertir_peso_salida_kg_a_cantidad_sap_mt(peso_salida_kg)
    unidad_sap = UNIDAD_SAP_TONELADA_METRICA
    lote = _clean_text(lote)
    enviar_lote = _enviar_lote_en_update_draft_recepcion(citacion) if enviar_lote is None else bool(enviar_lote)
    if es_recepcion_estanque_sbh(citacion):
        enviar_lote = False
        lote = ""
    lote_enviado = bool(enviar_lote and lote)
    modo_lote = MODO_LOTE_NO_APLICA if es_recepcion_estanque_sbh(citacion) else (
        MODO_LOTE_AUTOMATICO_TERRAVIEW if enviar_lote else MODO_LOTE_MANUAL_SAP
    )

    if not draft_status.get("sent") or not docentry:
        errors.append("No se puede actualizar SAP: falta DocEntry del Borrador SAP de recepcion.")
    else:
        validations.append(f"Draft DocEntry recepcion: {docentry}")
    if not item_code:
        errors.append("No se puede obtener lote SAP: falta codigo producto SAP.")
    else:
        validations.append(f"ItemCode: {item_code}")
    if peso_salida_kg is None or peso_salida_kg <= 0:
        errors.append("No se puede actualizar SAP: falta pesaje de salida.")
    else:
        validations.append(f"Peso salida real: {_json_safe(peso_salida_kg)} kg")
        if not es_recepcion_estanque_sbh(citacion):
            validations.append(f"Cantidad SAP: {_json_safe(cantidad_sap)} MT")
    if enviar_lote and not lote:
        errors.append("No se pudo obtener lote SAP para el producto.")
    elif enviar_lote:
        validations.append(f"Lote SAP generado: {lote}")
    elif not es_recepcion_estanque_sbh(citacion):
        validations.append("Lote manual en SAP: no se enviaran BatchNumbers.")

    payload: Dict[str, Any] = {}
    comercial_actualizado = None
    if not errors and es_recepcion_estanque_sbh(citacion):
        comercial_actualizado = build_goods_receipt_draft_preview(
            citacion, origen_cantidad=ORIGEN_CANTIDAD_PESO_GUIA,
            cantidad_informada=peso_salida_kg, lotes_locales=True,
        )
        errors.extend(comercial_actualizado.get('errors') or [])
    if not errors:
        document_line = {
            "LineNum": 0,
            "ItemCode": item_code,
            "Quantity": _json_safe(cantidad_sap),
        }
        if comercial_actualizado:
            actual = comercial_actualizado['payload']['DocumentLines'][0]
            for campo in ('BaseType', 'BaseEntry', 'BaseLine', 'UnitPrice', 'DiscountPercent',
                          'Currency', 'UoMEntry', 'UoMCode', 'UnitsOfMeasurment', 'Quantity'):
                if campo in actual:
                    document_line[campo] = actual[campo]
            cantidad_sap = _as_decimal(document_line['Quantity'])
            unidad_sap = document_line['UoMCode']
            validations.append(f"Cantidad SAP: {_json_safe(cantidad_sap)} {unidad_sap}")
        if es_recepcion_estanque_sbh(citacion) and _clean_text(line.get("WarehouseCode")):
            document_line["WarehouseCode"] = _clean_text(line.get("WarehouseCode"))
        if enviar_lote:
            document_line["BatchNumbers"] = [
                {
                    "BatchNumber": lote,
                    "Quantity": _json_safe(cantidad_sap),
                    "BaseLineNumber": 0,
                    "ItemCode": item_code,
                }
            ]
        payload = {"DocumentLines": [document_line]}
        if comercial_actualizado:
            for campo in ('DocCurrency', 'DiscountPercent'):
                payload[campo] = comercial_actualizado['payload'][campo]
        if es_recepcion_estanque_sbh(citacion):
            # El PATCH conserva los datos funcionales ya usados para crear el
            # Draft. Preview y envio real consumen este mismo payload.
            for campo in (
                "DocType", "CardCode", "FolioPrefixString", "FolioNumber",
                "U_HCO_BL",
            ):
                if request_json.get(campo) not in [None, ""]:
                    payload[campo] = request_json[campo]
            for campo in (
                "U_CDA", "U_DI", "U_HCO_NAVIERAS", "U_HCO_FVEN",
                "U_NXFlote", "U_SUI",
            ):
                if line.get(campo) not in [None, ""]:
                    document_line[campo] = line[campo]
        if getattr(citacion, 'EP_NID_id', None) == 2:
            try:
                agregar_sal_disponible(citacion, document_line)
            except ValueError as exc:
                errors.append(str(exc))
                payload = None
    return {
        "payload": payload,
        "source_data": {
            "citacion": citacion.id,
            "empresa": citacion.EP_NID_id,
            "draft_docentry": docentry,
            "draft_docnum": docnum,
            "item_code": item_code,
            "warehouse_code": _clean_text(line.get("WarehouseCode")),
            "lote": lote,
            "peso_salida": _json_safe(peso_salida_kg),
            "peso_salida_kg": _json_safe(peso_salida_kg),
            "cantidad_sap": _json_safe(cantidad_sap),
            "unidad_sap": unidad_sap,
            "lote_enviado": lote_enviado,
            "modo_lote": modo_lote,
            "endpoint": f"/Drafts({docentry})" if docentry else "",
        },
        "validations": validations,
        "warnings": warnings,
        "errors": errors,
        "status": get_goods_receipt_draft_update_status(citacion),
        "draft_status": draft_status,
    }


@citation_destination
def build_goods_receipt_draft_update_preview(
    citacion: CITACION,
) -> Dict[str, Any]:
    """Construye el mismo PATCH del update real sin persistir ni enviar datos."""
    if es_recepcion_borrador_sbh(citacion):
        from apps.home.services import ingreso_sap_sbh
        if ingreso_sap_sbh.aplica_trasvasije(citacion):
            return {'payload': {}, 'errors': ['El cierre de Trasvasije sin apertura se prepara al Autorizar Salida con lote automático.']}
        from . import recepcion_borrador_sbh
        return recepcion_borrador_sbh.preview(citacion)
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return {'payload': {}, 'errors': ['Un traslado de stock no se actualiza mediante Drafts de recepción contra pedido.']}
    draft_status = get_goods_receipt_draft_guide_status(citacion)
    item_code = draft_status.get("item_code") or ""
    peso_salida = get_exit_weight_from_citation(citacion)
    enviar_lote = _enviar_lote_en_update_draft_recepcion(citacion)
    apertura_requerida = None
    if getattr(citacion, 'EP_NID_id', None) == 2:
        from apps.home.services import apertura_lote
        if apertura_lote.aplica(citacion):
            apertura_requerida = apertura_lote.requisito(citacion)
            if apertura_requerida is True:
                # La captura local SBH no asigna lotes al borrador.
                enviar_lote = False
    if es_recepcion_estanque_sbh(citacion):
        lote = ""
    else:
        lote = generar_lote_recepcion_sap(item_code, empresa_id=citacion.EP_NID_id) if enviar_lote else ""
    preview = build_goods_receipt_draft_update_with_salida_lote(
        citacion,
        peso_salida,
        lote,
        enviar_lote=enviar_lote,
    )
    return preview


def _registrar_log_update_sap_recepcion(
    citacion: CITACION,
    user: Any,
    *,
    success: bool,
    payload: Dict[str, Any],
    response: Optional[Dict[str, Any]] = None,
    status_code: Optional[int] = None,
    sap_error: Optional[Dict[str, Any]] = None,
    docentry: Any = "",
    docnum: Any = "",
    item_code: str = "",
    lote: str = "",
    peso_salida_kg: Any = None,
    cantidad_sap: Any = None,
    unidad_sap: str = UNIDAD_SAP_TONELADA_METRICA,
    lote_enviado: bool = False,
    modo_lote: str = MODO_LOTE_MANUAL_SAP,
) -> OPERACION_PLANTA_LOG:
    accion = LOG_UPDATE_SAP_RECEPCION_ENVIO if success else LOG_UPDATE_SAP_RECEPCION_ERROR
    response_data = response or {}
    sap_error_data = sap_error or {}
    log_data = {
        "accion": accion,
        "success": success,
        "citacion": citacion.id,
        "tipo": citacion.CI_CTIPO,
        "endpoint": f"/Drafts({docentry})" if docentry else "",
        "status_code": status_code,
        "docentry": docentry,
        "docnum": docnum,
        "item_code": item_code,
        "peso_salida": _json_safe(peso_salida_kg),
        "peso_salida_kg": _json_safe(peso_salida_kg),
        "cantidad_sap": _json_safe(cantidad_sap),
        "unidad_sap": unidad_sap,
        "lote_enviado": bool(lote_enviado),
        "modo_lote": modo_lote,
        "payload": _json_safe(payload),
        "response": _json_safe(response_data),
        "sap_error": sap_error_data,
        "mensaje_corto": _sap_error_short_message(sap_error_data or response_data),
        "usuario": getattr(user, "username", ""),
        "fecha_hora": timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M:%S"),
    }
    if lote_enviado and lote:
        log_data["lote"] = lote
    return OPERACION_PLANTA_LOG.objects.create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=accion,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=(
            OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
            if success
            else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
        ),
        OPL_COBSERVACION=json.dumps(log_data, ensure_ascii=False),
    )


@citation_destination
def send_goods_receipt_draft_update_to_sap(
    citacion: CITACION,
    user: Any,
    *,
    allow_retry: bool = False,
) -> Dict[str, Any]:
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return {'success': False, 'message': 'Un traslado de stock no se actualiza mediante Drafts de recepción contra pedido.'}
    with transaction.atomic():
        citacion_bloqueada = CITACION.objects.select_for_update().get(pk=citacion.pk)
        return _send_goods_receipt_draft_update_to_sap_locked(
            citacion_bloqueada,
            user,
            allow_retry=allow_retry,
        )


def _send_goods_receipt_draft_update_to_sap_locked(
    citacion: CITACION,
    user: Any,
    *,
    allow_retry: bool = False,
) -> Dict[str, Any]:
    if es_recepcion_borrador_sbh(citacion):
        from apps.home.services import ingreso_sap_sbh
        if ingreso_sap_sbh.aplica_trasvasije(citacion):
            return {'success': False, 'message': 'El borrador de Trasvasije se completa y contabiliza al Autorizar Salida.'}
        from . import recepcion_borrador_sbh
        return recepcion_borrador_sbh.actualizar(citacion, user)
    existing = get_goods_receipt_draft_update_status(citacion)
    if existing.get("updated") and not allow_retry:
        return {
            "success": True,
            "message": existing.get("resumen_mensaje") or "Borrador SAP actualizado.",
            "status": existing,
        }

    try:
        preview = build_goods_receipt_draft_update_preview(citacion)
    except Exception as exc:
        draft_status = get_goods_receipt_draft_guide_status(citacion)
        item_code = draft_status.get("item_code") or ""
        peso_salida = get_exit_weight_from_citation(citacion)
        preview = build_goods_receipt_draft_update_with_salida_lote(
            citacion,
            peso_salida,
            lote="",
            enviar_lote=_enviar_lote_en_update_draft_recepcion(citacion),
        )
        source = preview.get("source_data") or {}
        _registrar_log_update_sap_recepcion(
            citacion,
            user,
            success=False,
            payload=preview.get("payload") or {},
            sap_error={"error": str(exc)},
            docentry=source.get("draft_docentry") or draft_status.get("docentry") or "",
            docnum=source.get("draft_docnum") or draft_status.get("docnum") or "",
            item_code=item_code,
            lote="",
            peso_salida_kg=source.get("peso_salida_kg"),
            cantidad_sap=source.get("cantidad_sap"),
            unidad_sap=source.get("unidad_sap") or UNIDAD_SAP_TONELADA_METRICA,
            lote_enviado=False,
            modo_lote=source.get("modo_lote") or MODO_LOTE_AUTOMATICO_TERRAVIEW,
        )
        return {
            "success": False,
            "message": str(exc),
            "preview": preview,
            "sap_error": {"error": str(exc)},
            "status": get_goods_receipt_draft_update_status(citacion),
        }

    source = preview.get("source_data") or {}
    item_code = source.get("item_code") or ""
    lote = source.get("lote") or ""
    enviar_lote = source.get("modo_lote") == MODO_LOTE_AUTOMATICO_TERRAVIEW
    if source.get("lote_enviado") and lote:
        _guardar_lote_recepcion(citacion, user, lote)
    docentry = source.get("draft_docentry")
    if preview.get("errors") or not preview.get("payload"):
        message = preview["errors"][0] if preview.get("errors") else "Faltan datos obligatorios para actualizar SAP."
        _registrar_log_update_sap_recepcion(
            citacion,
            user,
            success=False,
            payload=preview.get("payload") or {},
            sap_error={"error": message},
            docentry=docentry or "",
            docnum=source.get("draft_docnum") or "",
            item_code=source.get("item_code") or item_code,
            lote=lote,
            peso_salida_kg=source.get("peso_salida_kg"),
            cantidad_sap=source.get("cantidad_sap"),
            unidad_sap=source.get("unidad_sap") or UNIDAD_SAP_TONELADA_METRICA,
            lote_enviado=source.get("lote_enviado", False),
            modo_lote=source.get("modo_lote") or MODO_LOTE_MANUAL_SAP,
        )
        return {
            "success": False,
            "message": message,
            "preview": preview,
            "sap_error": {"error": message},
            "status": get_goods_receipt_draft_update_status(citacion),
        }

    apertura_con_lotes = bool(preview.get('ajuste_pesaje'))
    documento_antes = None
    config = load_config(citacion.EP_NID_id, for_write=True)
    client = SapServiceLayerClient(config)
    status_code: Optional[int] = None
    response_payload: Dict[str, Any] = {}
    try:
        print(
            f"\n[Update SAP][Recepcion] citacion={citacion.id} empresa={citacion.EP_NID_id} "
            f"CompanyDB={config.company_db} endpoint=/Drafts({docentry})"
        )
        print(json.dumps(preview["payload"], indent=2, ensure_ascii=False))
        client.login()
        if apertura_con_lotes:
            from apps.home.services import apertura_lote_sap
            documento_antes = client.get_json(f'Drafts({int(docentry)})', 'Lectura antes de ajustar lotes SBH')
            preview['payload'] = apertura_lote_sap.preservar_folios_actualizacion(preview['payload'], documento_antes)
        sap_response = client.patch_draft(docentry, preview["payload"], replace_collections=apertura_con_lotes)
        status_code = sap_response.get("status_code")
        response_payload = sap_response.get("data") or {}
        if apertura_con_lotes or 'U_NXTicket' in preview['payload']['DocumentLines'][0]:
            documento_despues = client.get_json(f'Drafts({int(docentry)})', 'Verificación de pesaje y lotes SBH')
            try:
                verificar_ticket(documento_despues, preview['payload'])
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
        if apertura_con_lotes:
            diferencias = apertura_lote_sap.diferencias_lectura(documento_despues, preview['payload'], documento_antes)
            if diferencias:
                raise ValidationError('SAP no conservó el ajuste: ' + '; '.join(diferencias))
    except HTTPError as exc:
        error_data = _extract_sap_error(exc)
        _registrar_log_update_sap_recepcion(
            citacion,
            user,
            success=False,
            payload=preview["payload"],
            status_code=error_data.get("status_code"),
            sap_error=error_data,
            docentry=docentry,
            docnum=source.get("draft_docnum") or "",
            item_code=source.get("item_code") or "",
            lote=lote,
            peso_salida_kg=source.get("peso_salida_kg"),
            cantidad_sap=source.get("cantidad_sap"),
            unidad_sap=source.get("unidad_sap") or UNIDAD_SAP_TONELADA_METRICA,
            lote_enviado=source.get("lote_enviado", False),
            modo_lote=source.get("modo_lote") or MODO_LOTE_MANUAL_SAP,
        )
        return {
            "success": False,
            "message": "SAP rechazo la actualizacion del Borrador SAP de recepcion.",
            "status_code": error_data.get("status_code"),
            "sap_error": error_data,
            "preview": preview,
            "status": get_goods_receipt_draft_update_status(citacion),
        }
    except SapServiceLayerProbeError as exc:
        error_data = {"error": str(exc)}
        _registrar_log_update_sap_recepcion(
            citacion,
            user,
            success=False,
            payload=preview["payload"],
            sap_error=error_data,
            docentry=docentry,
            docnum=source.get("draft_docnum") or "",
            item_code=source.get("item_code") or "",
            lote=lote,
            peso_salida_kg=source.get("peso_salida_kg"),
            cantidad_sap=source.get("cantidad_sap"),
            unidad_sap=source.get("unidad_sap") or UNIDAD_SAP_TONELADA_METRICA,
            lote_enviado=source.get("lote_enviado", False),
            modo_lote=source.get("modo_lote") or MODO_LOTE_MANUAL_SAP,
        )
        return {
            "success": False,
            "message": str(exc),
            "sap_error": error_data,
            "preview": preview,
            "status": get_goods_receipt_draft_update_status(citacion),
        }
    except ValidationError as exc:
        mensaje = ' '.join(exc.messages)
        _registrar_log_update_sap_recepcion(
            citacion, user, success=False, payload=preview['payload'], status_code=status_code,
            sap_error={'error': mensaje}, docentry=docentry,
            docnum=source.get('draft_docnum') or '', item_code=item_code,
            lote=lote, peso_salida_kg=source.get('peso_salida_kg'),
            cantidad_sap=source.get('cantidad_sap'),
            unidad_sap=source.get('unidad_sap') or UNIDAD_SAP_TONELADA_METRICA,
            lote_enviado=False, modo_lote=source.get('modo_lote') or MODO_LOTE_MANUAL_SAP,
        )
        return {'success': False, 'message': mensaje, 'preview': preview,
                'status': get_goods_receipt_draft_update_status(citacion)}
    finally:
        client.logout()

    _registrar_log_update_sap_recepcion(
        citacion,
        user,
        success=True,
        payload=preview["payload"],
        response=response_payload,
        status_code=status_code,
        docentry=docentry,
        docnum=source.get("draft_docnum") or "",
        item_code=source.get("item_code") or "",
        lote=lote,
        peso_salida_kg=source.get("peso_salida_kg"),
        cantidad_sap=source.get("cantidad_sap"),
        unidad_sap=source.get("unidad_sap") or UNIDAD_SAP_TONELADA_METRICA,
        lote_enviado=source.get("lote_enviado", False),
        modo_lote=source.get("modo_lote") or MODO_LOTE_MANUAL_SAP,
    )
    return {
        "success": True,
        "message": (
            "Borrador SAP actualizado correctamente con el peso real de salida."
            if es_recepcion_estanque_sbh(citacion)
            else (
                "Borrador SAP actualizado."
                if enviar_lote
                else "Borrador SAP actualizado con el pesaje de salida. "
                     "Lote pendiente de ingreso manual en SAP."
            )
        ),
        "status_code": status_code,
        "request_json": preview["payload"],
        "response": response_payload,
        "preview": preview,
        "status": get_goods_receipt_draft_update_status(citacion),
    }


@citation_destination
def send_goods_receipt_draft_from_peso_guia_to_sap(
    citacion: CITACION,
    user: Any,
    *,
    confirm_quantity_exceeds: bool = False,
    allow_duplicate: bool = False,
) -> Dict[str, Any]:
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return transferencia_sbh.send_stock_transfer_draft_to_sap(citacion, user)
    if es_recepcion_prosesa_contenedor_piso_1(citacion):
        return send_goods_receipt_draft_to_sap(
            citacion,
            user,
            allow_duplicate=allow_duplicate,
        )

    existing_status = get_goods_receipt_draft_guide_status(citacion)
    if existing_status.get('outcome_unknown') and (
            es_recepcion_borrador_sbh(citacion) or es_recepcion_prosesa_descarga_camion(citacion)):
        return _conciliar_recepcion_por_referencia(citacion, user, existing_status, borrador=True)
    # allow_duplicate se conserva solo por compatibilidad de firma: nunca habilita reenvios.
    if existing_status.get("sent"):
        docentry = existing_status.get("docentry") or "sin DocEntry informado"
        return {
            "success": False,
            "message": (
                "Ya existe un borrador SAP creado para esta citacion: "
                f"DocEntry {docentry}. El reenvio esta bloqueado por defecto."
            ),
            "status": existing_status,
        }

    preview = build_goods_receipt_draft_preview_from_peso_guia(citacion)
    if preview.get("errors") or not preview.get("payload"):
        errors = preview.get("errors") or []
        return {
            "success": False,
            "message": errors[0] if errors else "El borrador no es valido. No se envio a SAP.",
            "validation_error": bool((preview.get("source_data") or {}).get("local_validation_error")),
            "preview": preview,
            "status": existing_status,
            **_draft_debug_response(preview=preview, user=user),
        }

    source_data = preview.get("source_data") or {}
    es_prosesa_camion = bool(
        source_data.get("recepcion_prosesa_descarga_camion")
    )
    if (
        source_data.get("quantity_exceeds_remaining")
        and not es_prosesa_camion
        and not es_recepcion_estanque_sbh(citacion)
        and not es_recepcion_borrador_sbh(citacion)
        and not confirm_quantity_exceeds
    ):
        return {
            "success": False,
            "confirmation_required": True,
            "message": source_data.get("quantity_exceeds_message") or (
                "La cantidad informada supera la cantidad abierta en SAP. Revisar unidad de medida."
            ),
            "preview": preview,
            "status": existing_status,
            **_draft_debug_response(preview=preview, user=user),
        }

    config = load_config(citacion.EP_NID_id, for_write=True)
    expected_company_db = get_sap_company_db(citacion.EP_NID_id)
    if (
        normalize_sap_environment(empresa_id=citacion.EP_NID_id) == SAP_ENV_QA
        and config.company_db != expected_company_db
    ):
        return {
            "success": False,
            "message": (
                f"Envio bloqueado: CompanyDB configurada {config.company_db} "
                f"no coincide con SAP QA esperado {expected_company_db}."
            ),
            "preview": preview,
            "status": existing_status,
            **_draft_debug_response(
                preview=preview,
                user=user,
                sap_error={"error": "CompanyDB no coincide con SAP QA esperado."},
            ),
        }

    client = SapServiceLayerClient(config)
    borrador_sbh = es_recepcion_borrador_sbh(citacion)
    registrar_intento = borrador_sbh or (es_prosesa_camion and 'Reference2' in preview['payload'])
    if registrar_intento:
        # Registrar el intento antes del POST. Un resultado perdido nunca habilita
        # otra creación para la misma citación.
        with transaction.atomic():
            bloqueada = CITACION.objects.select_for_update().get(pk=citacion.pk)
            estado = get_goods_receipt_draft_guide_status(citacion)
            if estado.get('sent') or estado.get('outcome_unknown'):
                return {'success': False, 'status': estado,
                        'message': 'Ya existe un borrador o un intento pendiente de conciliación SAP.'}
            if borrador_sbh:
                detalle = _latest_detail(bloqueada)
                linea = preview['payload']['DocumentLines'][0]
                peso, _ = convertir_peso_guia_kg_a_unidad_linea_sap(
                    _dato_valor(bloqueada, CAMPO_PESO_INFORMADO_GUIA), linea['UoMCode'])
                from apps.home.services.saldo_peso_guia import linea_guardada
                try:
                    base = linea_guardada(bloqueada, linea['BaseEntry'], linea['ItemCode'])
                    if (_validar_destino_borrador_sbh(detalle) != linea['WarehouseCode']
                            or _resolve_doc_entry(bloqueada, detalle) != linea['BaseEntry']
                            or detalle.CDO_CCODIGO_SAP != linea['ItemCode']
                            or (base is not None and base != linea['BaseLine'])
                            or peso != _as_decimal(linea['Quantity'])):
                        raise ValueError('La planificación o la guía cambió durante la preparación del borrador.')
                except (ValueError, KeyError, TypeError) as exc:
                    return {'success': False, 'message': str(exc), 'status': estado}
            _save_guide_send_log(citacion, user, success=False, company_db=config.company_db,
                                 sap_username=config.username, payload=preview['payload'],
                                 sap_error={'error': 'Creación pendiente de confirmar en SAP.', 'outcome_unknown': True})
    print(
        f"\n[Borrador SAP][Peso guia][Enviar QA] citacion={citacion.id} "
        f"empresa={citacion.EP_NID_id} origen_cantidad=peso_guia "
        f"CompanyDB={config.company_db} endpoint=/Drafts"
    )
    print(json.dumps(preview["payload"], indent=2, ensure_ascii=False))
    folio_source = preview.get("source_data") or {}
    _log_recepcion_folio(
        citacion,
        str(folio_source.get("folio_prefix") or ""),
        folio_source.get("folio_number"),
        str(folio_source.get("estanque_destino") or ""),
    )

    post_iniciado = False
    try:
        client.login()
        post_iniciado = True
        sap_response = client.post_draft(preview["payload"])
        status_code = sap_response.get("status_code")
        response_payload = sap_response.get("data") or {}
        if registrar_intento and not _clean_int(response_payload.get('DocEntry')):
            raise SapServiceLayerProbeError('SAP no informó DocEntry. Conciliar la creación antes de reintentar.')
        aviso = preview.get('aviso_transporte', '')
        if borrador_sbh:
            from apps.home.services.sbh_transporte import verificar_borrador
            try:
                documento = client.get_json(f"Drafts({int(response_payload['DocEntry'])})", 'Verificar transporte del borrador')
                if _clean_int(documento.get('DocEntry')) != int(response_payload['DocEntry']):
                    raise ValueError('SAP devolvió otro borrador al verificar el transporte.')
                verificar_borrador(documento, preview['payload'])
            except (ValueError, HTTPError, SapServiceLayerProbeError):
                # El POST devolvió un identificador. Conservarlo aunque falle la relectura.
                aviso = f'{aviso} Revise el transporte del borrador creado antes de cerrar.'.strip()
        print("[Borrador SAP][Peso guia][Enviar QA] Respuesta SAP:")
        print(json.dumps(response_payload, indent=2, ensure_ascii=False))
    except HTTPError as exc:
        error_data = _extract_sap_error(exc)
        codigo = _clean_int(error_data.get('status_code'))
        if registrar_intento and post_iniciado and (not codigo or codigo == 408 or codigo >= 500):
            error_data['outcome_unknown'] = True
        print("[Borrador SAP][Peso guia][Enviar QA] Error SAP:")
        print(json.dumps(error_data, indent=2, ensure_ascii=False))
        _save_guide_send_log(
            citacion,
            user,
            success=False,
            company_db=config.company_db,
            sap_username=config.username,
            payload=preview["payload"],
            status_code=error_data.get("status_code"),
            sap_error=error_data,
        )
        return {
            "success": False,
            "message": "SAP rechazo la creacion del borrador.",
            "status_code": error_data.get("status_code"),
            "sap_error": error_data,
            "preview": preview,
            "status": get_goods_receipt_draft_guide_status(citacion),
            **_draft_debug_response(
                preview=preview,
                user=user,
                status_code=error_data.get("status_code"),
                sap_error=error_data,
            ),
        }
    except (SapServiceLayerProbeError, RequestException, TimeoutError) as exc:
        error_data = {"error": str(exc)}
        if registrar_intento and post_iniciado:
            error_data['outcome_unknown'] = True
        print(json.dumps(error_data, indent=2, ensure_ascii=False))
        _save_guide_send_log(
            citacion,
            user,
            success=False,
            company_db=config.company_db,
            sap_username=config.username,
            payload=preview["payload"],
            sap_error=error_data,
        )
        return {
            "success": False,
            "message": str(exc),
            "sap_error": error_data,
            "preview": preview,
            "status": get_goods_receipt_draft_guide_status(citacion),
            **_draft_debug_response(
                preview=preview,
                user=user,
                sap_error=error_data,
            ),
        }
    finally:
        client.logout()

    _save_guide_send_log(
        citacion,
        user,
        success=True,
        company_db=config.company_db,
        sap_username=config.username,
        payload=preview["payload"],
        response=response_payload,
        aviso_transporte=aviso,
        status_code=status_code,
    )
    return {
        'aviso_transporte': aviso,
        "success": True,
        "message": " ".join(filter(None, ["Borrador creado en SAP QA.", aviso])),
        "status_code": status_code,
        "response": response_payload,
        "preview": preview,
        "company_db": config.company_db,
        "sap_username": config.username,
        "status": get_goods_receipt_draft_guide_status(citacion),
        "docentry": response_payload.get("DocEntry") or response_payload.get("docentry"),
        "docnum": response_payload.get("DocNum") or response_payload.get("docnum"),
        **_draft_debug_response(
            preview=preview,
            user=user,
            status_code=status_code,
            response_payload=response_payload,
        ),
    }


@citation_destination
def send_purchase_delivery_note_prosesa_contenedor_piso_1_to_sap(
    citacion: CITACION,
    user: Any,
    *,
    allow_duplicate: bool = False,
) -> Dict[str, Any]:
    if not es_recepcion_prosesa_contenedor_piso_1(citacion):
        return {
            "success": False,
            "message": "La citacion no corresponde a Contenedor a Piso 1.",
        }

    existing = _purchase_delivery_note_piso_1_log(
        citacion,
        completed_only=True,
    )
    if existing:
        status = get_purchase_delivery_note_prosesa_piso_1_status(citacion)
        return {
            "success": False,
            "message": (
                "Ya existe un Ingreso SAP para esta citacion: DocEntry %s. "
                "El reenvio esta bloqueado."
            ) % (status.get("docentry") or "sin DocEntry informado"),
            "existing": status,
        }

    pendiente = _bloqueo_ingreso_directo(citacion)
    if pendiente:
        return _conciliar_recepcion_por_referencia(citacion, user, pendiente['status'])

    preview = build_purchase_delivery_note_prosesa_contenedor_piso_1(citacion)
    if preview.get("errors") or not preview.get("payload"):
        return {
            "success": False,
            "message": (preview.get("errors") or ["Previsualizacion invalida. No se envio a SAP."])[0],
            "preview": preview,
        }

    lote_vigente = (preview.get("source_data") or {}).get("lote_sap") or {}
    if not (preview.get("source_data") or {}).get("lotes_apertura"):
        lote_previo = obtener_lote_sap_prosesa_piso_1(citacion)
        lote_vigente = (preview.get("source_data") or {}).get("lote_sap") or {}
        if not lote_vigente.get("batch_number"):
            return {
                "success": False,
                "message": "No fue posible generar el lote SAP. No se envio a SAP.",
                "preview": preview,
            }
        try:
            lote_auditado = guardar_lote_sap_prosesa_piso_1(
                citacion,
                user,
                lote_vigente,
                motivo="RECALCULO_PRE_POST",
            )
            if (
                lote_previo.get("batch_number")
                and lote_previo.get("batch_number") != lote_vigente.get("batch_number")
            ):
                _registrar_cambio_lote_sap_prosesa_piso_1(
                    citacion,
                    user,
                    lote_previo,
                    lote_auditado,
                )
        except Exception as exc:
            return {
                "success": False,
                "message": f"No fue posible auditar el lote SAP vigente: {exc}",
                "preview": preview,
            }

    config = load_config(citacion.EP_NID_id, for_write=True)
    client = SapServiceLayerClient(config)
    response_payload: Dict[str, Any] = {}
    status_code: Optional[int] = None
    post_iniciado = False
    try:
        print(
            f"\n[Ingreso SAP][PurchaseDeliveryNotes][Citacion {citacion.id}] "
            f"CompanyDB={config.company_db}, endpoint=PurchaseDeliveryNotes, "
            f"ItemCode={lote_vigente.get('item_code')}, "
            f"BatchNumber={lote_vigente.get('batch_number')}, "
            f"correlativo={lote_vigente.get('correlativo')}, "
            f"Quantity={preview['payload']['DocumentLines'][0].get('Quantity')}"
        )
        print(json.dumps(preview["payload"], indent=2, ensure_ascii=False))
        folio_source = preview.get("source_data") or {}
        _log_recepcion_folio(
            citacion,
            str(folio_source.get("folio_prefix") or ""),
            folio_source.get("folio_number"),
            str(folio_source.get("destino_sap_inicial") or ""),
        )
        client.login()
        with transaction.atomic(durable=True):
            CITACION.objects.select_for_update().get(pk=citacion.pk, EP_NID_id=2)
            if _purchase_delivery_note_piso_1_log(citacion, completed_only=True):
                return {'success': False, 'message': 'El ingreso ya fue creado. Actualice la citación.'}
            pendiente = _bloqueo_ingreso_directo(citacion)
            if pendiente:
                return pendiente
            _save_purchase_delivery_note_piso_1_log(
                citacion, user, success=False, payload=preview['payload'],
                sap_error={'outcome_unknown': True, 'message': 'Ingreso enviado o pendiente de conciliación.'},
                company_db=config.company_db, sap_username=config.username)
        post_iniciado = True
        response = client.post_purchase_delivery_note(preview["payload"])
        status_code = response.get("status_code")
        response_payload = response.get("data") or {}
        aviso_ticket = ''
        if not _clean_int(response_payload.get('DocEntry')):
            raise SapServiceLayerProbeError('SAP no informo DocEntry. Concilie antes de reintentar.')
        if 'U_NXTicket' in preview['payload']['DocumentLines'][0]:
            # Tras un POST aceptado se debe conservar el DocEntry incluso si falla su lectura.
            try:
                docentry = int(response_payload['DocEntry'])
                documento = client.get_json(f'PurchaseDeliveryNotes({docentry})', 'Verificar SAL del ingreso directo')
                if _clean_int(documento.get('DocEntry')) != docentry:
                    raise ValueError('DocEntry inesperado al verificar el SAL.')
                verificar_ticket(documento, preview['payload'])
            except (KeyError, ValueError, TypeError, HTTPError, SapServiceLayerProbeError, TimeoutError):
                aviso_ticket = 'Concilie el ticket SAL del ingreso creado en SAP antes de avanzar.'
        print(
            f"[Ingreso SAP][PurchaseDeliveryNotes][Citacion {citacion.id}] "
            f"status_code={status_code}, "
            f"DocEntry={response_payload.get('DocEntry')}, "
            f"DocNum={response_payload.get('DocNum')}, "
            f"response={json.dumps(response_payload, ensure_ascii=False)}"
        )
    except HTTPError as exc:
        error_data = _extract_sap_error(exc)
        codigo = _clean_int(error_data.get('status_code'))
        if post_iniciado and (not codigo or codigo >= 500 or codigo == 408):
            error_data['outcome_unknown'] = True
        _save_purchase_delivery_note_piso_1_log(
            citacion,
            user,
            success=False,
            payload=preview["payload"],
            status_code=error_data.get("status_code"),
            sap_error=error_data,
            company_db=config.company_db,
            sap_username=config.username,
        )
        return {
            "success": False,
            "message": (
                _sap_error_message(error_data)
                or "SAP rechazo la creacion del Ingreso SAP."
            ),
            "status_code": error_data.get("status_code"),
            "sap_error": error_data,
            "preview": preview,
            "endpoint": "/PurchaseDeliveryNotes",
        }
    except (SapServiceLayerProbeError, RequestException, TimeoutError) as exc:
        error_data = {"message": str(exc), "outcome_unknown": post_iniciado}
        _save_purchase_delivery_note_piso_1_log(
            citacion,
            user,
            success=False,
            payload=preview["payload"],
            sap_error=error_data,
            company_db=config.company_db,
            sap_username=config.username,
        )
        return {
            "success": False,
            "message": str(exc),
            "sap_error": error_data,
            "preview": preview,
            "endpoint": "/PurchaseDeliveryNotes",
        }
    finally:
        client.logout()

    _save_purchase_delivery_note_piso_1_log(
        citacion,
        user,
        success=True,
        payload=preview["payload"],
        status_code=status_code,
        response=response_payload,
        company_db=config.company_db,
        sap_username=config.username,
    )
    return {
        "success": True,
        "message": aviso_ticket or "Ingreso SAP creado.",
        "status_code": status_code,
        "aviso_ticket": aviso_ticket,
        "response": response_payload,
        "preview": preview,
        "endpoint": "/PurchaseDeliveryNotes",
        "status": get_purchase_delivery_note_prosesa_piso_1_status(citacion),
    }


@citation_destination
def send_goods_receipt_draft_to_sap(citacion: CITACION, user: Any, allow_duplicate: bool = False) -> Dict[str, Any]:
    if transferencia_sbh.es_transferencia_sbh(citacion):
        return transferencia_sbh.send_stock_transfer_draft_to_sap(citacion, user)
    if es_recepcion_prosesa_contenedor_piso_1(citacion):
        return send_purchase_delivery_note_prosesa_contenedor_piso_1_to_sap(
            citacion,
            user,
            allow_duplicate=allow_duplicate,
        )
    existing = _existing_draft_log(citacion)
    legacy_status = get_goods_receipt_draft_status(citacion)
    guide_status = get_goods_receipt_draft_guide_status(citacion)
    # allow_duplicate se conserva solo por compatibilidad de firma: nunca habilita reenvios.
    if existing or guide_status.get("sent"):
        status = guide_status if guide_status.get("sent") else legacy_status
        return {
            "success": False,
            "message": "Ya existe un borrador SAP creado para esta citacion: DocEntry %s. El reenvio esta bloqueado." % (status.get("docentry") or "sin DocEntry informado"),
            "existing": status,
        }

    preview = build_goods_receipt_draft_preview(citacion)
    if preview.get("errors") or not preview.get("payload"):
        return {
            "success": False,
            "message": "Preview invalido. No se envio a SAP.",
            "preview": preview,
        }

    config = load_config(citacion.EP_NID_id, for_write=True)
    client = SapServiceLayerClient(config)
    response_payload: Dict[str, Any] = {}
    status_code: Optional[int] = None
    try:
        print(
            f"\n[Borrador SAP][Enviar][Citacion {citacion.id}] "
            f"Destino Service Layer: CompanyDB={config.company_db}, endpoint=Drafts"
        )
        print("[Borrador SAP][Enviar] JSON SAP reconstruido que se enviara:")
        print(json.dumps(preview["payload"], indent=2, ensure_ascii=False))
        folio_source = preview.get("source_data") or {}
        _log_recepcion_folio(
            citacion,
            str(folio_source.get("folio_prefix") or ""),
            folio_source.get("folio_number"),
            str(folio_source.get("estanque_destino") or ""),
        )
        client.login()
        response = client.post_draft(preview["payload"])
        status_code = response.get("status_code")
        response_payload = response.get("data") or {}
    except HTTPError as exc:
        error_data = _extract_sap_error(exc)
        return {
            "success": False,
            "message": "SAP rechazo la creacion del borrador.",
            "status_code": error_data.get("status_code"),
            "sap_error": error_data,
            "preview": preview,
        }
    except SapServiceLayerProbeError as exc:
        return {
            "success": False,
            "message": str(exc),
            "preview": preview,
        }
    finally:
        client.logout()

    log_data = {
        "accion": LOG_BORRADOR_SAP_ENVIADO,
        "company_db": config.company_db,
        "sap_username": config.username,
        "citacion": citacion.id,
        "status_code": status_code,
        "payload": preview["payload"],
        "response": response_payload,
        "usuario": getattr(user, "username", ""),
        "fecha_hora": timezone.localtime(timezone.now()).strftime("%d/%m/%Y %H:%M:%S"),
    }
    OPERACION_PLANTA_LOG.objects.create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=LOG_BORRADOR_SAP_ENVIADO,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        OPL_COBSERVACION=json.dumps(log_data, ensure_ascii=False),
    )
    OPERACION_PLANTA_LOG.objects.get_or_create(
        US_NID=user,
        EP_NID=citacion.EP_NID,
        PL_NID=citacion.PL_NID,
        CI_NID=citacion,
        OPL_CPASO=PASO_BORRADOR_SAP,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        defaults={
            "OPL_COBSERVACION": (
                f"Borrador SAP enviado. Draft DocEntry: {response_payload.get('DocEntry', '')} "
                f"DocNum: {response_payload.get('DocNum', '')}"
            )
        },
    )

    return {
        "success": True,
        "message": "Borrador SAP creado.",
        "status_code": status_code,
        "response": response_payload,
        "preview": preview,
        "company_db": config.company_db,
        "sap_username": config.username,
        "fecha_hora": log_data["fecha_hora"],
        "usuario": getattr(user, "username", ""),
    }
