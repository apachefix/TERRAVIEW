"""Evita reutilizar identificadores SAP locales contra otra sociedad.

No guarda credenciales ni cambia la base Django. Reutiliza los metadatos de
destino de las bitácoras y los documentos operacionales existentes.
"""
import json
from functools import wraps

from .sap_config import SapConfigError, get_sap_company_db, validate_sap_destination


def _check_metadata(data, empresa_id):
    if not isinstance(data, dict):
        return
    destino = data.get('destino_sap') or data.get('_destino_sap')
    if destino:
        validate_sap_destination(destino, empresa_id)
    company_db = data.get('company_db')
    if company_db and company_db != get_sap_company_db(empresa_id):
        raise SapConfigError('El documento pertenece a otra sociedad SAP. Concilie el destino original antes de continuar.')
    for key in ('source', 'source_data', 'creacion'):
        _check_metadata(data.get(key), empresa_id)


def validate_citation_destination(citacion):
    from apps.home.models import CITACION, OPERACION_PLANTA_LOG, CITACION_DESPACHO_DRAFT_SAP
    empresa_id = citacion.EP_NID_id
    get_sap_company_db(empresa_id)
    # Los builders también aceptan proyecciones locales sin persistencia.
    # Sólo un modelo persistido puede tener referencias SAP en las bitácoras.
    if not isinstance(citacion, CITACION) or not citacion.pk:
        return
    for raw in OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).values_list('OPL_COBSERVACION', flat=True):
        try:
            data = json.loads(raw or '{}')
        except (ValueError, TypeError):
            continue
        _check_metadata(data, empresa_id)
    for data in CITACION_DESPACHO_DRAFT_SAP.objects.filter(
            acuerdo__carga__CI_NID=citacion).values_list('respuesta', flat=True):
        _check_metadata(data, empresa_id)


def citation_destination(function):
    @wraps(function)
    def checked(citacion, *args, **kwargs):
        validate_citation_destination(citacion)
        return function(citacion, *args, **kwargs)
    return checked
