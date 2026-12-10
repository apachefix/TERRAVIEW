"""Regresión de apertura New Jersey en SQLite desechable, sin red ni SAP real.

venv/Scripts/python.exe -m apps.home.tests.run_apertura_new_jersey
"""
import sys

from apps.home.tests.run_sap_empresa_aislamiento import main


if __name__ == '__main__':
    if len(sys.argv) == 1:
        sys.argv.extend([
            'apps.home.tests.test_apertura_new_jersey',
            'apps.home.tests.test_sap_recepcion_new_jersey_p1',
            'apps.home.tests.test_sap_transferencia_new_jersey_p3',
            'apps.home.tests.test_apertura_lote_registro.AperturaLoteRegistroTests',
            'apps.home.tests.test_apertura_estanque_mt',
        ])
    raise SystemExit(main())
