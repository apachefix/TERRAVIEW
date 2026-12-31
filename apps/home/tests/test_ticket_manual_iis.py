"""Verifica el arranque de IIS sin leer la configuracion privada del servidor."""
import os
import runpy
import sys
from pathlib import Path
from types import ModuleType
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree


class TicketManualIISTests(TestCase):
    def test_ticket_manual_requiere_true_explicito_en_iis(self):
        web = ElementTree.parse(Path(__file__).resolve().parents[3] / "web.config")
        module = web.find("./appSettings/add[@key='DJANGO_SETTINGS_MODULE']").get("value")
        base = ModuleType("core.settings")
        base.DEBUG = False
        with patch.dict(sys.modules, {"core.settings": base}):
            for value in (None, "false", "1", "true", " True "):
                with self.subTest(value=value), patch.dict(os.environ):
                    if value is None:
                        os.environ.pop("TICKET_MANUAL", None)
                    else:
                        os.environ["TICKET_MANUAL"] = value
                    config = runpy.run_module(module)
                    self.assertIs(config["DEBUG"], False)
                    self.assertIs(config["TICKET_MANUAL"], value in ("true", " True "))
