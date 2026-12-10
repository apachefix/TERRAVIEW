"""Ingreso SAP real de New Jersey Proceso 1, aislado de PROSESA."""
from __future__ import annotations

from apps.integrations.sap_b1.document_destination import citation_destination

import json
import os
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from requests import HTTPError

from apps.home.models import CAMPO, CITACION, DATO_OPERACION, EMPRESA, OPERACION_PLANTA_LOG
from apps.home.services import apertura_lote_new_jersey as apertura_nj
from apps.integrations.sap_b1 import sap_recepcion as technical
from apps.integrations.sap_b1.service_layer_probe import (
    SapServiceLayerClient,
    SapServiceLayerProbeError,
    load_config,
)

LOG_PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1 = "PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1_ENVIO"
CAMPO_LOTE_SAP_NEW_JERSEY_P1 = "SAP_LOTE_INGRESO_NEW_JERSEY_P1"
SECUENCIAS_NEW_JERSEY_P1 = {
    "RECEPCION_NEW_JERSEY_P1_CON_CALIDAD",
    "RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD",
}


def generar_lote_sap_new_jersey_p1(
    item_code: str, numero_linea: int,
) -> dict[str, Any]:
    """Usa el contador HANA y el formato compartido con PROSESA."""
    lote = technical.generar_lote_sap_recepcion_prosesa_piso_1(
        item_code, numero_linea=numero_linea,
    )
    return {**lote, "numero_linea": numero_linea}


def obtener_lote_sap_new_jersey_p1(citacion: CITACION) -> dict[str, Any]:
    asignacion = DATO_OPERACION.objects.filter(
        CI_NID=citacion, EP_NID_id=2,
        CAMP_NID__CA_CCODIGO=apertura_nj.CAMPO_ASIGNACIONES).order_by('-pk').first()
    if asignacion:
        try:
            datos = json.loads(asignacion.DO_CVALOR)
            batches = datos.get('batches') or []
            return {'item_code': datos.get('item_code'), 'batches': batches,
                    'batch_number': ', '.join(b['BatchNumber'] for b in batches)}
        except (TypeError, ValueError, KeyError):
            return {}
    raw = technical._dato_valor(citacion, CAMPO_LOTE_SAP_NEW_JERSEY_P1)
    if not raw:
        return {}
    try:
        lote = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return lote if isinstance(lote, dict) else {}


def guardar_lote_sap_new_jersey_p1(
    citacion: CITACION, user: Any, lote: dict[str, Any],
) -> dict[str, Any]:
    if not es_recepcion_new_jersey_p1_sap(citacion):
        raise technical.GoodsReceiptDraftError("El lote SAP solo aplica a New Jersey P1.")
    item_code = str(lote.get("item_code") or "").strip()
    numero_linea = lote.get("numero_linea", 1)
    esperado = technical.componer_lote_sap(
        item_code, lote.get("correlativo"), numero_linea,
    )
    if (
        lote.get("batch_number") != esperado["batch_number"]
        or lote.get("sufijo") != esperado["sufijo"]
    ):
        raise technical.GoodsReceiptDraftError("El lote New Jersey no cumple la regla SAP.")
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID=citacion.EP_NID, CA_CCODIGO=CAMPO_LOTE_SAP_NEW_JERSEY_P1,
        defaults={
            "US_NID": user, "CA_CTIPO": "TEXTO",
            "CA_CETIQUETA": "Lote SAP ingreso New Jersey P1",
            "CA_CPLACEMARK": "Lote SAP ingreso New Jersey P1",
            "CA_BOBLIGATORIO": False, "CA_BHABILITADO": True,
            "CA_BASIGNARVALOR": False,
        },
    )
    ahora = timezone.now()
    auditado = {
        "citacion": citacion.pk, "item_code": item_code,
        "tipo_lote": esperado["tipo_lote"],
        "correlativo": esperado["correlativo"],
        "numero_linea": int(numero_linea),
        "sufijo": esperado["sufijo"],
        "batch_number": esperado["batch_number"],
        "usuario": getattr(user, "username", ""),
        "usuario_id": getattr(user, "pk", None),
        "fecha_hora": timezone.localtime(ahora).isoformat(),
    }
    if lote.get("lote_anterior"):
        auditado["lote_anterior"] = lote["lote_anterior"]
        auditado["fecha_hora_lote_anterior"] = lote.get("fecha_hora_lote_anterior")
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, SC_NID=citacion.SC_NID, CAMP_NID=campo,
        defaults={
            "EP_NID": citacion.EP_NID, "ET_NID": citacion.ETAPA_ACTUAL,
            "US_NID": user, "DO_CVALOR": json.dumps(auditado, ensure_ascii=False),
            "DO_FFECHAREGISTRO": ahora,
        },
    )
    return auditado


def validar_lote_sap_new_jersey_p1(lote: dict[str, Any], item_code: str) -> str:
    if not lote:
        return "Debe generar el lote SAP antes de previsualizar el ingreso."
    if str(lote.get("item_code") or "").strip() != item_code:
        return "El lote SAP guardado corresponde a otro ItemCode."
    try:
        esperado = technical.componer_lote_sap(
            item_code, lote.get("correlativo"), lote.get("numero_linea", 1),
        )
    except technical.GoodsReceiptDraftError:
        return "El lote SAP guardado no cumple el formato vigente de New Jersey."
    if (
        lote.get("batch_number") != esperado["batch_number"]
        or lote.get("sufijo") != esperado["sufijo"]
    ):
        return "El lote SAP guardado no cumple el formato vigente de New Jersey."
    return ""


def _es_candidato_legacy_itemcode(lote: dict[str, Any], item_code: str) -> bool:
    """Reconoce solo el candidato -XX creado por la interpretaci?n anterior."""
    try:
        esperado = technical.componer_lote_sap(
            item_code, lote.get("correlativo"), lote.get("numero_linea", 1),
        )
    except technical.GoodsReceiptDraftError:
        return False
    sufijo_anterior = ("000" + item_code)[-2:]
    anterior = (
        f"LOTE-{esperado['tipo_lote']}-{item_code}-"
        f"{esperado['correlativo']}-{sufijo_anterior}"
    )
    return bool(
        sufijo_anterior != esperado["sufijo"]
        and lote.get("item_code") == item_code
        and lote.get("sufijo") == sufijo_anterior
        and lote.get("batch_number") == anterior
    )


def _lote_existe_en_sap(item_code: str, batch_number: str) -> bool:
    """Consulta solo OBTN; ante error, el candidato no se modifica."""
    hana = technical.load_hana_config(empresa_id=2)
    schema = str(hana.get("CompanyDB") or "").strip()
    if not technical.HANA_IDENTIFIER_RE.match(schema):
        raise technical.GoodsReceiptDraftError("CompanyDB HANA invalida al revisar lote.")
    sql = (
        f'SELECT COUNT(*) AS "N" FROM "{schema}"."OBTN" '
        'WHERE "ItemCode" = ? AND "DistNumber" = ?'
    )
    row = technical._first_row(sql, [item_code, batch_number], empresa_id=2)
    return bool(technical._clean_int((row or {}).get("N")))


def get_new_jersey_virtual_warehouse() -> str:
    # core/settings.py es local/ignorado en este repositorio; el fallback conserva
    # la configuracion de .env en otros despliegues sin tomar BODEGA_VIRTUAL.
    configured = getattr(settings, "BODEGA_VIRTUAL_NEW_JERSEY", None)
    if configured is None:
        configured = os.getenv("BODEGA_VIRTUAL_NEW_JERSEY", "")
    return str(configured or "").strip()


def es_recepcion_new_jersey_p1_sap(citacion: CITACION) -> bool:
    return bool(
        citacion
        and citacion.EP_NID_id == 2
        and str(citacion.CI_CTIPO or "").strip().upper() == "RECEPCION"
        and str(getattr(citacion.SC_NID, "SE_CCODIGO", "") or "").strip().upper()
        in SECUENCIAS_NEW_JERSEY_P1
    )


def _operacion(citacion: CITACION):
    proceso = getattr(citacion, "proceso_new_jersey", None)
    if proceso and proceso.ONJP_CTIPO == "PROCESO_1":
        return proceso.ONJ_NID
    return None


def resolver_item_code_new_jersey_p1(citacion: CITACION) -> str:
    if not es_recepcion_new_jersey_p1_sap(citacion):
        raise technical.GoodsReceiptDraftError("La citacion no corresponde a New Jersey P1.")
    operacion = _operacion(citacion)
    detalle = technical._latest_detail(citacion)
    item_code = str(
        getattr(operacion, "ONJ_CITEM_CODE", "")
        or getattr(detalle, "CDO_CCODIGO_SAP", "")
        or ""
    ).strip()
    if not item_code:
        raise technical.GoodsReceiptDraftError("Falta ItemCode persistido para New Jersey P1.")
    return item_code


def generar_y_guardar_lote_sap_new_jersey_p1(
    citacion: CITACION, user: Any,
) -> dict[str, Any]:
    if not es_recepcion_new_jersey_p1_sap(citacion):
        raise technical.GoodsReceiptDraftError("La citacion no corresponde a New Jersey P1.")
    with transaction.atomic():
        CITACION.objects.select_for_update().get(pk=citacion.pk, CI_BARCHIVADO=False)
        status = get_purchase_delivery_note_new_jersey_p1_status(citacion)
        if status["sent"] or status.get("outcome_unknown"):
            raise technical.GoodsReceiptDraftError(
                "El Ingreso SAP ya fue creado o tiene resultado incierto; no se generara otro lote."
            )
        item_code = resolver_item_code_new_jersey_p1(citacion)
        vigente = obtener_lote_sap_new_jersey_p1(citacion)
        if vigente:
            error = validar_lote_sap_new_jersey_p1(vigente, item_code)
            if not error:
                return vigente
            if not _es_candidato_legacy_itemcode(vigente, item_code):
                raise technical.GoodsReceiptDraftError(error)
            if _lote_existe_en_sap(item_code, vigente["batch_number"]):
                raise technical.GoodsReceiptDraftError(
                    "El lote anterior ya existe en SAP; no se modifico el candidato local."
                )
            numero_linea = vigente.get("numero_linea", 1)
            corregido = technical.componer_lote_sap(
                item_code, vigente["correlativo"], numero_linea,
            )
            return guardar_lote_sap_new_jersey_p1(citacion, user, {
                **corregido, "numero_linea": numero_linea,
                "lote_anterior": vigente["batch_number"],
                "fecha_hora_lote_anterior": vigente.get("fecha_hora"),
            })

        config = load_config(citacion.EP_NID_id)
        client = SapServiceLayerClient(config)
        try:
            client.login()
            item = client.get_json(
                "Items('" + item_code.replace("'", "''") + "')",
                "Item New Jersey P1 para lote",
            )
        finally:
            client.logout()
        if str(item.get("ManageBatchNumbers") or "").strip().lower() != "tyes":
            raise technical.GoodsReceiptDraftError(
                "El ItemCode SAP no esta administrado por lote; no corresponde generar uno."
            )
        numero_linea = technical.numero_linea_lote_desde_line_num(0)
        lote = generar_lote_sap_new_jersey_p1(item_code, numero_linea)
        return guardar_lote_sap_new_jersey_p1(citacion, user, lote)


def get_purchase_delivery_note_new_jersey_p1_status(citacion: CITACION) -> dict[str, Any]:
    log = (
        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=LOG_PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1
        )
        .select_related("US_NID")
        .order_by("-OPL_FFECHAREGISTRO", "-id")
        .first()
    )
    if not log:
        return {
            "sent": False, "created": False, "local_status": "Pendiente de crear",
            "sap_status": "No enviado", "endpoint": "/PurchaseDeliveryNotes",
        }
    data = technical._parse_log_json(log)
    response = data.get("response") or {}
    sent = bool(data.get("success")) and bool(technical._clean_int(response.get("DocEntry") or response.get("docentry"))) and log.OPL_CESTADO == OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
    return {
        "sent": sent,
        "created": sent,
        "outcome_unknown": bool(data.get("outcome_unknown")),
        'company_db': data.get('company_db'),
        "local_status": "Ingreso SAP creado" if sent else "Ingreso SAP no confirmado",
        "sap_status": "Creado en SAP" if sent else "No confirmado en SAP",
        "endpoint": "/PurchaseDeliveryNotes",
        "status_code": data.get("status_code"),
        "docentry": response.get("DocEntry") or response.get("docentry"),
        "docnum": response.get("DocNum") or response.get("docnum"),
        "request_json": data.get("payload") or {},
        "response_json": response or data.get("sap_error") or {},
        "sap_error": data.get("sap_error"),
        "usuario": log.US_NID.username if log.US_NID else "",
        "fecha_hora": timezone.localtime(log.OPL_FFECHAREGISTRO).strftime("%d/%m/%Y %H:%M"),
    }


@citation_destination
def build_purchase_delivery_note_new_jersey_p1(citacion: CITACION) -> dict[str, Any]:
    """Consulta SAP, valida la orden y prepara exactamente el JSON que enviara el sender."""
    errors: list[str] = []
    validations: list[str] = []
    warnings: list[str] = []
    source: dict[str, Any] = {"citacion": citacion.pk, "peso_fuente": technical.CAMPO_PESO_INFORMADO_GUIA}
    result: dict[str, Any] = {
        "ready_for_post": False, "document_type": "PurchaseDeliveryNotes",
        "endpoint": "/PurchaseDeliveryNotes", "flow": "RECEPCION_NEW_JERSEY_P1",
        "payload": {}, "source_data": source, "purchase_order": {},
        "selected_line": {}, "validations": validations, "warnings": warnings,
        "errors": errors,
    }
    if not es_recepcion_new_jersey_p1_sap(citacion):
        errors.append("La citacion no corresponde a New Jersey Proceso 1 de Empresa 2 Recepcion.")
        return result

    detalle = technical._latest_detail(citacion)
    operacion = _operacion(citacion)
    datos_ingreso = technical.resolver_datos_ingreso_mercaderia_sbh(citacion, detalle)
    tipo_recepcion = str(getattr(detalle, "CDO_CTIPO_RECEPCION", "") or "").strip().upper()
    di = str(datos_ingreso["documentos"].get("di") or "").strip()
    if di.casefold() in {"-", "none", "null", "sin información", "sin informacion"}:
        di = ""
    datos_ingreso["documentos"]["di"] = di
    warehouse = get_new_jersey_virtual_warehouse()
    doc_entry = technical._clean_int(
        getattr(operacion, "ONJ_CBASE_ENTRY", "") or technical._resolve_doc_entry(citacion, detalle)
    )
    item_code = str(
        getattr(operacion, "ONJ_CITEM_CODE", "")
        or getattr(detalle, "CDO_CCODIGO_SAP", "")
        or ""
    ).strip()
    base_line_guardada = str(getattr(operacion, "ONJ_CBASE_LINE", "") or "").strip()
    peso_kg = technical._as_decimal(
        technical._dato_valor(citacion, technical.CAMPO_PESO_INFORMADO_GUIA)
    )
    quantity_mt = technical.convertir_peso_salida_kg_a_cantidad_sap_mt(peso_kg)
    folio_prefix, folio_number, folio_errors = technical.get_folio_from_citation(citacion)
    source.update({
        "base_entry": doc_entry, "item_code": item_code,
        "base_line_guardada": base_line_guardada,
        "tipo_recepcion": tipo_recepcion,
        "warehouse_code": warehouse,
        "destino_fisico": str(getattr(detalle, "CDO_CESTANQUE_DESTINO", "") or "").strip(),
        "peso_informado_guia_kg": technical._json_safe(peso_kg),
        "quantity_mt": technical._json_safe(quantity_mt),
        "folio_prefix": folio_prefix, "folio_number": folio_number,
        "datos_ingreso_mercaderia": technical._json_safe(datos_ingreso),
    })
    for campo, valor in datos_ingreso["fechas_invalidas"].items():
        errors.append(f"{campo} invalida para SAP: {valor}.")
    if not warehouse:
        errors.append("Debe configurar BODEGA_VIRTUAL_NEW_JERSEY antes de crear el Ingreso SAP.")
    if not doc_entry:
        errors.append("Falta BaseEntry/DocEntry del Purchase Order SAP.")
    if not item_code:
        errors.append("Falta ItemCode de New Jersey Proceso 1.")
    if peso_kg is None or peso_kg <= 0:
        errors.append("Falta SAP_PESO_INFORMADO_GUIA valido y positivo, capturado por Asistente Recepcion.")
    if (str(citacion.SC_NID.SE_CCODIGO).endswith('_CON_CALIDAD')
            and not str(datos_ingreso['recepcion'].get('contenedor') or '').strip()):
        errors.append('Falta el contenedor obligatorio de New Jersey. Complete Ingreso de camión antes de contabilizar.')
    if quantity_mt is not None:
        try:
            apertura_nj.validar_para_contabilizar(citacion, quantity_mt)
        except (ValidationError, technical.GoodsReceiptDraftError, apertura_nj.CatalogoSernapescaNoDisponible) as exc:
            errors.extend(exc.messages if isinstance(exc, ValidationError) else [str(exc)])
    errors.extend(folio_errors)
    if errors:
        return result

    client = None
    try:
        config = load_config(citacion.EP_NID_id)
        fecha_sap = technical.obtener_fecha_sistema_sap(config.company_db, empresa_id=2)
        source["sap_system_date"] = fecha_sap
        source["posting_date_source"] = "HANA CURRENT_DATE"
        client = SapServiceLayerClient(config)
        client.login()
        order = client.get_json(f"PurchaseOrders({doc_entry})", "Purchase Order New Jersey P1")
        lines = order.get("DocumentLines") or []
        if not isinstance(lines, list):
            errors.append("Purchase Order sin DocumentLines validas.")
            return result
        candidates = [
            line for line in lines
            if str(line.get("ItemCode") or "").strip() == item_code
        ]
        if base_line_guardada:
            base_line = technical._clean_int(base_line_guardada)
            candidates = [
                line for line in candidates
                if technical._line_num(line) == base_line
            ]
        if len(candidates) != 1:
            errors.append(
                "No fue posible resolver una linea SAP unica para ItemCode y BaseLine de New Jersey."
            )
            return result
        line = candidates[0]
        base_line = technical._line_num(line)
        if base_line is None:
            errors.append("La linea SAP no informa LineNum/BaseLine.")
            return result
        if str(line.get("LineStatus") or "") != "bost_Open":
            errors.append("La linea del Purchase Order SAP no esta abierta.")
        sap_uom = str(line.get("UoMCode") or "").strip()
        if sap_uom.upper() != technical.UNIDAD_SAP_TONELADA_METRICA:
            errors.append(
                f"La linea SAP usa UoMCode {sap_uom or 'sin informar'}; no se puede convertir kg a MT."
            )
        item = client.get_json(
            "Items('" + item_code.replace("'", "''") + "')", "Item New Jersey P1"
        )
        managed = str(item.get("ManageBatchNumbers") or "").strip().lower()
        if managed not in {"tyes", "tno"}:
            errors.append("SAP no confirma si el ItemCode requiere lote.")
        remaining = technical._line_open_quantity(line)
        if remaining is not None and quantity_mt is not None and quantity_mt > remaining:
            warnings.append("Quantity supera RemainingOpenQuantity; SAP validara el saldo al enviar.")
        result["purchase_order"] = {
            "DocEntry": order.get("DocEntry"), "DocNum": order.get("DocNum"),
            "CardCode": order.get("CardCode"),
        }
        result["selected_line"] = {
            "BaseType": 22, "BaseEntry": doc_entry, "BaseLine": base_line,
            "ItemCode": item_code, "UoMCode": sap_uom,
            "ManageBatchNumbers": item.get("ManageBatchNumbers"),
            "RemainingOpenQuantity": technical._json_safe(remaining),
        }
        source.update({
            "base_line": base_line, "sap_quantity_unit": sap_uom,
            "manage_batch_numbers": item.get("ManageBatchNumbers"),
        })
        if not order.get("CardCode"):
            errors.append("Purchase Order SAP no informa CardCode.")
        if errors:
            return result
        document_line = {
            "LineNum": 0, "ItemCode": item_code,
            "Quantity": technical._json_safe(quantity_mt),
            "BaseType": 22, "BaseEntry": doc_entry, "BaseLine": base_line,
            "WarehouseCode": warehouse,
        }
        documentos = datos_ingreso["documentos"]
        fechas = datos_ingreso["fechas"]
        udf_linea = {
            "U_CDA": documentos["cda"],
            "U_DI": documentos["di"],
            "U_BL": documentos["bl"],
            "U_HCO_NAVIERAS": documentos["nave_naviera"],
            "U_HCO_FVEN": fechas["fecha_produccion"],
            "U_NXFlote": fechas["fecha_vencimiento"],
            "U_SUI": documentos["sui"],
            "U_HCO_BOOKING": documentos["booking"],
            "U_NXContenedor": datos_ingreso['recepcion'].get('contenedor', ''),
        }
        document_line.update({
            campo: valor for campo, valor in udf_linea.items()
            if technical._clean_text(valor)
        })
        if managed == "tyes":
            try:
                batches = apertura_nj.preparar_lotes(citacion, citacion.US_NID, quantity_mt)
            except (ValidationError, ValueError, apertura_nj.CatalogoSernapescaNoDisponible) as exc:
                errors.extend(exc.messages if isinstance(exc, ValidationError) else [str(exc)])
                return result
            document_line['BatchNumbers'] = batches
            source['lotes_sap'] = batches
            validations.append('Apertura New Jersey validada; todos los lotes conservan cantidades, fechas y Sernapesca.')
        else:
            errors.append('El artículo de la apertura New Jersey no está administrado por lotes. Regularice el artículo y la apertura con SAP antes de contabilizar.')
            return result
        result["payload"] = {
            "DocType": "dDocument_Items",
            "DocDate": fecha_sap, "DocDueDate": fecha_sap, "TaxDate": fecha_sap,
            "CardCode": order["CardCode"],
            "FolioPrefixString": folio_prefix, "FolioNumber": folio_number,
            "Series": technical._draft_series(citacion.EP_NID_id),
            'Reference1': 'TV_NJ_P1', 'Reference2': str(citacion.pk),
            "DocumentLines": [document_line],
        }
        transporte = datos_ingreso["transporte"]
        udf_cabecera = {
            "U_NXNombreTransporte": transporte["nombre_transporte"],
            "U_NXRutChofer": transporte["rut_conductor"],
            "U_NXNombreChofer": transporte["nombre_conductor"],
            "U_NXTelefonoChofer": transporte["telefono_conductor"],
        }
        result["payload"].update({
            campo: valor for campo, valor in udf_cabecera.items()
            if technical._clean_text(valor)
        })
        validations.extend([
            "Purchase Order consultada en SAP en modo lectura.",
            f"BaseType 22, BaseEntry {doc_entry}, BaseLine {base_line}, ItemCode {item_code}.",
            f"Quantity = {technical._decimal_text(peso_kg)} kg / 1000 = {technical._decimal_text(quantity_mt)} MT.",
            f"WarehouseCode New Jersey: {warehouse}.",
            f"Fecha SAP/HANA: {fecha_sap}.",
        ])
    except (HTTPError, SapServiceLayerProbeError, technical.GoodsReceiptDraftError, technical.SapDiApiError) as exc:
        errors.append(f"No fue posible preparar el Ingreso SAP de New Jersey: {exc}")
    finally:
        if client:
            client.logout()
    result["ready_for_post"] = bool(result["payload"]) and not errors
    return result


def _guardar_log(citacion, user, payload, *, success, response=None, status_code=None,
                 sap_error=None, outcome_unknown=False, company_db=None):
    data = {
        "success": success, "outcome_unknown": outcome_unknown,
        "payload": payload, "response": response or {},
        "status_code": status_code, "sap_error": sap_error or {},
        'company_db': company_db,
    }
    return OPERACION_PLANTA_LOG.objects.create(
        US_NID=user, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID,
        CI_NID=citacion, OPL_CPASO=LOG_PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1,
        OPL_CPERFIL_RESPONSABLE="ASISTENTE DE RECEPCION",
        OPL_CESTADO=(
            OPERACION_PLANTA_LOG.ESTADO_COMPLETADO if success
            else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
        ),
        OPL_COBSERVACION=json.dumps(data, ensure_ascii=False),
    )


def _permiso_contabilizar(citacion, user):
    from apps.home import views
    if not (apertura_nj.aplica(citacion) and user.is_active
            and views._usuario_tiene_acceso_empresa(user, 2)
            and (views.usuario_es_asistente_recepcion(user)
                 or views.usuario_es_asistente_cd(user) or user.is_superuser)
            and citacion.CI_BHABILITADO and not citacion.CI_BARCHIVADO):
        return 'No tiene permiso para contabilizar esta recepción New Jersey de SBH.'
    return views._validar_borrador_sap_peso_guia_disponible(citacion, user)


def _documento_coincide(documento, payload):
    """Comprueba el documento definitivo, incluidas todas sus filas de lote."""
    from decimal import Decimal, InvalidOperation
    if not technical._clean_int(documento.get('DocEntry')) or documento.get('Cancelled') == 'tYES':
        return False
    def igual(valor, esperado, campo):
        if campo in {'Quantity', 'BaseEntry', 'BaseLine', 'BaseType', 'FolioNumber', 'BaseLineNumber'}:
            try:
                return Decimal(str(valor)) == Decimal(str(esperado))
            except InvalidOperation:
                return False
        if campo.endswith('Date'):
            return str(valor or '')[:10] == str(esperado or '')[:10]
        return str(valor or '') == str(esperado or '')
    for campo in ('CardCode', 'Reference1', 'Reference2', 'FolioPrefixString', 'FolioNumber'):
        if campo in payload and not igual(documento.get(campo), payload[campo], campo):
            return False
    esperadas, actuales = payload.get('DocumentLines') or [], documento.get('DocumentLines') or []
    if len(esperadas) != len(actuales):
        return False
    for esperada, actual in zip(esperadas, actuales):
        for campo, valor in esperada.items():
            if campo not in {'BatchNumbers', 'LineNum'} and not igual(actual.get(campo), valor, campo):
                return False
        recibidos = {b.get('BatchNumber'): b for b in actual.get('BatchNumbers') or []}
        batches = esperada.get('BatchNumbers') or []
        if len(recibidos) != len(batches):
            return False
        for batch in batches:
            recibido = recibidos.get(batch['BatchNumber'], {})
            if any(not igual(recibido.get(campo), valor, campo) for campo, valor in batch.items()):
                return False
    return True


def _finalizar_intento(log, *, success, response=None, error=None, uncertain=False, status_code=None):
    datos = technical._parse_log_json(log)
    datos.update(success=success, response=response or {}, sap_error=error or {},
                 outcome_unknown=uncertain, status_code=status_code)
    log.OPL_COBSERVACION = json.dumps(datos, ensure_ascii=False)
    log.OPL_CESTADO = (OPERACION_PLANTA_LOG.ESTADO_COMPLETADO if success
                      else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE)
    log.save(update_fields=['OPL_COBSERVACION', 'OPL_CESTADO'])


def _conciliar_ingreso(citacion, user, status):
    """Solo GET: un resultado incierto nunca habilita otro POST automáticamente."""
    payload = status.get('request_json') or {}
    if payload.get('Reference1') != 'TV_NJ_P1' or payload.get('Reference2') != str(citacion.pk):
        return {'success': False, 'message': 'Intento histórico incierto sin referencia inequívoca. Solicite conciliación SAP manual; no se reenviará.'}
    client = None
    try:
        config = load_config(citacion.EP_NID_id)
        if status.get('company_db') and status['company_db'] != config.company_db:
            raise ValueError('La sociedad SAP cambió respecto del intento original. Restaure el destino antes de conciliar.')
        client = SapServiceLayerClient(config)
        client.login()
        pagina = client.get_json(
            "PurchaseDeliveryNotes?$select=DocEntry&$top=2&$filter=Reference1 eq 'TV_NJ_P1' and Reference2 eq '" + str(citacion.pk) + "'",
            'Conciliar ingreso New Jersey P1')
        encontrados = pagina.get('value') or []
        if len(encontrados) != 1:
            raise ValueError('SAP no devuelve un único documento definitivo. Mantenga el bloqueo y solicite conciliación.')
        documento = client.get_json(f"PurchaseDeliveryNotes({int(encontrados[0]['DocEntry'])})", 'Verificar ingreso New Jersey P1')
        if not _documento_coincide(documento, payload):
            raise ValueError('El documento SAP difiere del ingreso solicitado. Solicite conciliación; no se reenviará.')
        _guardar_log(citacion, user, payload, success=True, response=documento, company_db=config.company_db)
        return {'success': True, 'reused': True, 'message': 'Ingreso existente verificado en SAP. No se volvió a contabilizar.',
                'status': get_purchase_delivery_note_new_jersey_p1_status(citacion)}
    except Exception as exc:
        return {'success': False, 'message': f'No se pudo conciliar el ingreso SAP: {exc}'}
    finally:
        if client:
            client.logout()


@citation_destination
def send_purchase_delivery_note_new_jersey_p1_to_sap(citacion: CITACION, user) -> dict[str, Any]:
    if not es_recepcion_new_jersey_p1_sap(citacion):
        return {'success': False, 'message': 'La citación no corresponde a New Jersey P1.'}
    # La intención se confirma en BD ANTES del POST. Otro clic ve ENVIANDO y
    # solo puede conciliar. durable impide perder la intención en un rollback externo.
    with transaction.atomic(durable=True):
        EMPRESA.objects.select_for_update().get(pk=2)
        citacion = CITACION.objects.select_for_update(of=('self',)).select_related('PL_NID', 'SC_NID').get(
            pk=citacion.pk, EP_NID_id=2, CI_BARCHIVADO=False)
        permiso = _permiso_contabilizar(citacion, user)
        if permiso:
            return {'success': False, 'message': permiso}
        status = get_purchase_delivery_note_new_jersey_p1_status(citacion)
        if status['sent']:
            return {'success': True, 'reused': True, 'message': 'El ingreso SAP ya está confirmado; no se reenviará.', 'status': status}
        if not status.get('outcome_unknown'):
            preview = build_purchase_delivery_note_new_jersey_p1(citacion)
            if not preview['ready_for_post']:
                return {'success': False, 'message': (preview.get('errors') or ['Ingreso inválido.'])[0], 'preview': preview}
            payload = preview['payload']
            config = load_config(citacion.EP_NID_id, for_write=True)
            log = _guardar_log(citacion, user, payload, success=False, outcome_unknown=True,
                               company_db=config.company_db)
    if status.get('outcome_unknown'):
        return _conciliar_ingreso(citacion, user, status)
    client = SapServiceLayerClient(config)
    post_iniciado = False
    try:
        client.login()
        post_iniciado = True
        posted = client.post_purchase_delivery_note(payload)
        respuesta = posted.get('data') or {}
        docentry = technical._clean_int(respuesta.get('DocEntry'))
        if not docentry:
            raise ValueError('SAP respondió sin DocEntry definitivo.')
        documento = client.get_json(f'PurchaseDeliveryNotes({docentry})', 'Verificar documento definitivo New Jersey')
        if not _documento_coincide(documento, payload):
            raise ValueError('El documento definitivo SAP no coincide con el ingreso y sus lotes.')
        _finalizar_intento(log, success=True, response=documento, status_code=posted.get('status_code'))
        return {'success': True, 'message': 'Ingreso SAP verificado.', 'preview': preview,
                'response': documento, 'endpoint': '/PurchaseDeliveryNotes',
                'status': get_purchase_delivery_note_new_jersey_p1_status(citacion)}
    except Exception as exc:
        code = getattr(getattr(exc, 'response', None), 'status_code', None)
        rechazado = not post_iniciado or isinstance(exc, HTTPError) and code and 400 <= code < 500
        _finalizar_intento(log, success=False, error={'message': str(exc)},
                           uncertain=not rechazado, status_code=code)
        return {'success': False, 'preview': preview,
                'message': ('SAP rechazó el ingreso. La apertura se conserva para corregir y reintentar. '
                            if rechazado else 'Resultado SAP incierto. El próximo intento verificará si existe el documento antes de cualquier reenvío. ') + str(exc)}
    finally:
        client.logout()
