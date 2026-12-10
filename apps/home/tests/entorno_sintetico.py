"""Entorno exclusivo de ejecutores de prueba; nunca importa configuración privada."""
import os


def configurar():
    import decouple

    # Las pruebas no deben depender del .env ni de conexiones heredadas del servidor.
    decouple.config = decouple.Config(decouple.RepositoryEmpty())
    for nombre in list(os.environ):
        if nombre.startswith(('SAP_', 'QA_PESAJE', 'TERRAMAR_RECEPCION_SAP_')):
            del os.environ[nombre]
    for empresa, ambiente, sociedad in (
        ('TERRAMAR', 'PROD', 'SBOTERRACHILE'), ('SBH', 'QA', 'SBO_TST_SBH_USD'),
    ):
        prefijo = 'SAP_' + empresa + '_'
        valores = {
            'ENVIRONMENT': ambiente, 'COMPANY_DB': sociedad,
            'SL_BASE_URL': 'https://' + empresa.lower() + '.example.invalid/b1s/v1',
            'SL_USERNAME': 'synthetic-user', 'SL_PASSWORD': 'synthetic-password',
            'HANA_SERVER_ADDRESS': empresa.lower() + '.example.invalid',
            'HANA_SERVER_PORT': '30015', 'HANA_DB_USERNAME': 'synthetic-user',
            'HANA_DB_PASSWORD': 'synthetic-password',
            'SERVER': empresa.lower() + '.example.invalid', 'DB_SERVER_TYPE': '9',
            'USER': 'synthetic-user', 'PASSWORD': 'synthetic-password',
            'LICENSE_SERVER': empresa.lower() + '.example.invalid',
            'PROFORMA_SERIES': '79' if empresa == 'TERRAMAR' else '1',
            'GOODS_RECEIPT_DRAFT_SERIES': '17',
        }
        os.environ.update({prefijo + clave: valor for clave, valor in valores.items()})
