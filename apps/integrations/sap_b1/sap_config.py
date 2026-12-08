"""Destino SAP/HANA por empresa, independiente del despliegue Django.

Las sociedades existentes permiten inferir QA/PROD; un ambiente explicito
por empresa debe coincidir con la sociedad, para lecturas y escrituras.
"""

import re

from decouple import config


SAP_EMPRESA_TERRAMAR = 1
SAP_EMPRESA_SBH = 2
SAP_ENV_QA = "QA"
SAP_ENV_PROD = "PROD"

# Sociedades conocidas para validar lecturas y escrituras por empresa/ambiente.
_WRITE_COMPANY_DB_GUARD = {
    SAP_EMPRESA_TERRAMAR: {
        SAP_ENV_QA: "TESTTERRACHILE",
        SAP_ENV_PROD: "SBOTERRACHILE",
    },
    SAP_EMPRESA_SBH: {
        SAP_ENV_QA: "SBO_TST_SBH_USD",
        SAP_ENV_PROD: "SBO_SBH_USD",
    },
}

_COMPANY_DB_VARIABLE = {
    SAP_EMPRESA_TERRAMAR: "SAP_TERRAMAR_COMPANY_DB",
    SAP_EMPRESA_SBH: "SAP_SBH_COMPANY_DB",
}

_PROFORMA_SERIES_VARIABLE = {
    SAP_EMPRESA_TERRAMAR: "SAP_TERRAMAR_PROFORMA_SERIES",
    SAP_EMPRESA_SBH: "SAP_SBH_PROFORMA_SERIES",
}


class SapConfigError(Exception):
    """Error controlado de configuracion central SAP."""


def _value(name, default=""):
    return str(config(name, default=default)).strip()


def empresa_sap_id(empresa_id):
    if isinstance(empresa_id, bool) or str(empresa_id) not in {'1', '2'}:
        raise SapConfigError(f"Empresa SAP no valida: {empresa_id}.")
    return int(empresa_id)


def sap_prefix(empresa_id):
    return {1: 'SAP_TERRAMAR', 2: 'SAP_SBH'}[empresa_sap_id(empresa_id)]


def company_value(empresa_id, suffix, *, default='', legacy=None):
    """SBH nunca hereda credenciales o servidores globales de Terramar."""
    prefix = sap_prefix(empresa_id)
    value = _value(f'{prefix}_{suffix}')
    if not value and legacy and empresa_sap_id(empresa_id) == 1:
        value = _value(legacy)
    return value or default


def _expected_company_db(empresa_id, environment):
    expected = _value(f'{sap_prefix(empresa_id)}_{environment}_COMPANY_DB',
                      _WRITE_COMPANY_DB_GUARD[empresa_id][environment])
    if not re.fullmatch(r'[A-Za-z0-9_]+', expected):
        raise SapConfigError('La sociedad SAP configurada tiene un formato no valido.')
    # No permite etiquetar una sociedad conocida de otra empresa/ambiente.
    for company, environments in _WRITE_COMPANY_DB_GUARD.items():
        for env, name in environments.items():
            if expected == name and (company, env) != (empresa_id, environment):
                raise SapConfigError('La sociedad SAP pertenece a otra empresa o ambiente.')
    return expected


def normalize_sap_environment(value=None, *, empresa_id=None):
    if empresa_id is not None:
        empresa_id = empresa_sap_id(empresa_id)
        value = _value(f'{sap_prefix(empresa_id)}_ENVIRONMENT')
        if not value:
            # Compatibilidad con las sociedades ya configuradas, sin usar el
            # ambiente del servidor. Un destino desconocido exige configuración.
            company = _value(_COMPANY_DB_VARIABLE[empresa_id])
            value = next((env for env in (SAP_ENV_QA, SAP_ENV_PROD)
                          if company == _expected_company_db(empresa_id, env)), '')
    elif value is None:
        raise SapConfigError('Se requiere empresa SAP validada para resolver el ambiente.')
    environment = str(value).strip().upper()
    if environment == "PRODUCTION":  # Compatibilidad con configuracion anterior.
        environment = SAP_ENV_PROD
    if environment not in {SAP_ENV_QA, SAP_ENV_PROD}:
        raise SapConfigError("El ambiente SAP de la empresa debe ser exactamente QA o PROD.")
    return environment


def get_sap_company_db(empresa_id, *, for_write=False):
    """Obtiene y valida la misma sociedad para lecturas y escrituras."""
    empresa_id = empresa_sap_id(empresa_id)

    variable = _COMPANY_DB_VARIABLE.get(empresa_id)
    if variable is None:
        raise SapConfigError(f"Empresa {empresa_id} no tiene configuracion SAP central.")

    company_db = _value(variable)
    if not company_db:
        raise SapConfigError(f"Falta variable SAP requerida: {variable}.")

    # Lecturas y escrituras comparten la misma guardia de destino.
    environment = normalize_sap_environment(empresa_id=empresa_id)
    expected = _expected_company_db(empresa_id, environment)
    if company_db != expected:
        raise SapConfigError(
            f"Destino SAP bloqueado para empresa {empresa_id}: "
            f"{sap_prefix(empresa_id)}_ENVIRONMENT={environment} exige CompanyDB={expected}, "
            f"pero se configuro CompanyDB={company_db}."
        )

    return company_db


def get_sap_proforma_series(empresa_id):
    """Obtiene desde el entorno la serie OPOR de Proformas por empresa."""
    try:
        empresa_id = int(empresa_id)
    except (TypeError, ValueError) as exc:
        raise SapConfigError(f"Empresa SAP no valida: {empresa_id}.") from exc

    variable = _PROFORMA_SERIES_VARIABLE.get(empresa_id)
    if variable is None:
        raise SapConfigError(f"Empresa {empresa_id} no tiene serie de Proforma SAP.")

    value = _value(variable)
    try:
        series = int(value)
    except (TypeError, ValueError) as exc:
        raise SapConfigError(f"{variable} debe ser un numero entero.") from exc
    if series <= 0:
        raise SapConfigError(f"{variable} debe ser mayor que cero.")
    return series


def sap_destination(empresa_id):
    """Identidad sin secretos para anclar tokens, conciliaciones y reintentos."""
    return {
        'empresa_id': empresa_sap_id(empresa_id),
        'environment': normalize_sap_environment(empresa_id=empresa_id),
        'company_db': get_sap_company_db(empresa_id),
        'service_layer': company_value(empresa_id, 'SL_BASE_URL', legacy='SAP_SL_BASE_URL').rstrip('/'),
        'hana_host': company_value(empresa_id, 'HANA_SERVER_ADDRESS', legacy='SAP_HANA_SERVER_ADDRESS'),
        'hana_port': company_value(empresa_id, 'HANA_SERVER_PORT', legacy='SAP_HANA_SERVER_PORT'),
    }


def validate_sap_destination(saved, empresa_id):
    current = sap_destination(empresa_id)
    if saved and saved != current:
        raise SapConfigError('El destino SAP del documento cambió. Concilie en la sociedad original antes de reintentar.')
    return current
