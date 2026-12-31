"""Opciones de IIS sobre la configuracion privada del servidor."""
import os

from .settings import *  # noqa: F403

TICKET_MANUAL = os.getenv("TICKET_MANUAL", "").strip().lower() == "true"
