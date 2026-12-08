"""Controles de diagnóstico: nunca seleccionan conexiones SAP."""
import os

from django.conf import settings

from .sap_config import SapConfigError, get_sap_company_db, normalize_sap_environment


def flag_enabled(name):
    value = getattr(settings, name, None)
    if value is None:
        value = os.environ.get(name, 'False')
    if isinstance(value, str):
        return value.strip().lower() in {'1', 'true', 'yes', 'on'}
    return value is True


def qa_feature_enabled(empresa_id, flag):
    if not flag_enabled(flag):
        return False
    try:
        get_sap_company_db(empresa_id)
        return normalize_sap_environment(empresa_id=empresa_id) == 'QA'
    except SapConfigError:
        return False
