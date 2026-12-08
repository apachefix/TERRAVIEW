# -*- encoding: utf-8 -*-
"""
Copyright (c) 2019 - present AppSeed.us
"""

import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

# WeasyPrint / GTK en Windows
_WEASYPRINT_DLL_DIR = None

if os.name == 'nt':
    GTK_BIN_PATH = r'C:\msys64\ucrt64\bin'

    if os.path.isdir(GTK_BIN_PATH):
        _WEASYPRINT_DLL_DIR = os.add_dll_directory(GTK_BIN_PATH)

        os.environ.setdefault(
            'WEASYPRINT_DLL_DIRECTORIES',
            GTK_BIN_PATH
        )

        # Importar WeasyPrint antes de inicializar Django.
        # Esto evita el crash nativo 0xC0000005 detectado con Python 3.12.
        from weasyprint import HTML, CSS

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()