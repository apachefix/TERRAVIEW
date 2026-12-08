"""Descubrimiento y validación común de tickets COM_ENT / COM_SAL.

Este módulo no persiste ni copia archivos. La separación es deliberada: primero se
descubre y muestra un candidato al operador; solo una confirmación posterior puede
congelarlo en la citación.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import os
import re

from pypdf import PdfReader


logger = logging.getLogger(__name__)

VENTANA_OPERACIONAL = timedelta(hours=8)
ANTIGUEDAD_ADVERTENCIA = timedelta(hours=2)


PATRON_TICKET = re.compile(
    r'^COM_(?P<tipo>ENT|SAL)_'
    r'(?P<patente>[^_]+)_'
    r'(?P<anio>\d{2}|\d{4})_'
    r'(?P<mes>\d{2})_'
    r'(?P<dia>\d{2})_'
    r'(?P<hora>\d{2})_'
    r'(?P<minuto>\d{2})'
    r'(?:_(?P<segundo>\d{2}))?'
    r'(?:_(?P<fecha_extra>\d{8})_(?P<hora_extra>\d{6}))?'
    r'(?:_conflicto_[^.]+)?'
    r'\.pdf$',
    re.IGNORECASE,
)


PATRON_PESADA = re.compile(
    r'(?<!\d)(\d{2})-(\d{2})-(\d{4})\s*(\d{2}):(\d{2})(?::(\d{2}))?'
    r'\s+[0-9]+(?:[.,][0-9]+)*'
)


@dataclass(frozen=True)
class TicketCandidato:
    ruta: str
    nombre: str
    tipo: str
    patente: str
    timestamp: datetime
    timestamp_nombre: datetime
    timestamp_origen: str
    mtime: float


@dataclass(frozen=True)
class TicketDescarte:
    candidato: TicketCandidato
    motivo: str
    citacion_asociada: int | None = None


@dataclass(frozen=True)
class ResultadoSeleccion:
    candidato: TicketCandidato | None
    descartes: tuple[TicketDescarte, ...]
    ultimo_disponible: TicketCandidato | None
    diagnostico: dict | None = None


def normalizar_patente(valor):
    return re.sub(r'[^A-Z0-9]', '', str(valor or '').upper())


def timestamp_desde_nombre(nombre):
    match = PATRON_TICKET.match(os.path.basename(str(nombre or '')))
    if not match:
        return None

    try:
        fecha_extra = match.group('fecha_extra')
        hora_extra = match.group('hora_extra')

        if fecha_extra and hora_extra:
            return datetime.strptime(
                fecha_extra + hora_extra,
                '%Y%m%d%H%M%S',
            )

        anio = int(match.group('anio'))

        if anio < 100:
            anio += 2000

        return datetime(
            anio,
            int(match.group('mes')),
            int(match.group('dia')),
            int(match.group('hora')),
            int(match.group('minuto')),
            int(match.group('segundo') or 0),
        )

    except (TypeError, ValueError):
        return None


def _timestamps_pdf(ruta):
    encontrados = []

    try:
        with open(ruta, 'rb') as archivo:
            reader = PdfReader(archivo)

            for pagina in reader.pages:
                for match in PATRON_PESADA.finditer(
                    pagina.extract_text() or ''
                ):
                    dia, mes, anio, hora, minuto, segundo = match.groups()

                    if (dia, mes, anio) == ('01', '01', '1900'):
                        continue

                    try:
                        encontrados.append(
                            datetime(
                                int(anio),
                                int(mes),
                                int(dia),
                                int(hora),
                                int(minuto),
                                int(segundo or 0),
                            )
                        )
                    except ValueError:
                        continue

    except Exception as exc:
        # El nombre contractual sigue siendo un respaldo verificable.
        # El parser completo del endpoint informará un PDF ilegible
        # antes de confirmar.
        logger.debug(
            'No fue posible extraer timestamps internos de %s: %s',
            ruta,
            exc,
        )

    return encontrados


def timestamp_real_ticket(ruta, tipo, timestamp_nombre=None):
    timestamps = _timestamps_pdf(ruta)

    if timestamps:
        return (
            timestamps[0] if tipo == 'ENT' else timestamps[-1]
        ), 'PDF'

    return timestamp_nombre, 'NOMBRE_ARCHIVO'


def descubrir_candidatos(
    carpetas,
    patente,
    tipo,
    excluir_nombres=None,
    diagnostico=None,
):
    """Lista físicamente todas las fuentes y ordena por timestamp descendente."""

    patente = normalizar_patente(patente)
    tipo = str(tipo or '').strip().upper()

    excluidos = {
        str(nombre).strip().casefold()
        for nombre in (excluir_nombres or ())
        if nombre
    }

    if not patente or tipo not in {'ENT', 'SAL'}:
        return []

    por_nombre = {}
    if diagnostico is not None:
        diagnostico.update(carpetas_accesibles=[], carpetas_inaccesibles=[],
                           errores_carpetas=[], coincidencias=0, archivos_invalidos=0)

    for carpeta in carpetas:
        if not carpeta:
            continue

        try:
            nombres = os.listdir(carpeta)
        except OSError as exc:
            if diagnostico is not None:
                diagnostico['carpetas_inaccesibles'].append(carpeta)
                codigo = getattr(exc, 'winerror', None)
                if isinstance(exc, PermissionError) or codigo in {5, 86, 1219, 1326, 1385}:
                    causa = 'SIN_ACCESO'
                elif isinstance(exc, FileNotFoundError) or codigo in {3, 53, 67}:
                    causa = 'RUTA_NO_ENCONTRADA'
                else:
                    causa = 'CARPETA_INACCESIBLE'
                diagnostico['errores_carpetas'].append({
                    'causa': causa, 'error_tipo': type(exc).__name__, 'winerror': codigo,
                })
            logger.warning(
                'TICKET_BUSQUEDA carpeta=%s error=%s',
                carpeta,
                exc,
            )
            continue

        if diagnostico is not None:
            diagnostico['carpetas_accesibles'].append(carpeta)

        for nombre in nombres:
            clave = nombre.casefold()

            if clave in excluidos or clave in por_nombre:
                continue

            match = PATRON_TICKET.match(nombre)

            if not match:
                continue

            if (
                match.group('tipo').upper() != tipo
                or normalizar_patente(match.group('patente')) != patente
            ):
                continue

            timestamp_nombre = timestamp_desde_nombre(nombre)

            if diagnostico is not None:
                diagnostico['coincidencias'] += 1

            if not timestamp_nombre:
                if diagnostico is not None:
                    diagnostico['archivos_invalidos'] += 1
                continue

            ruta = os.path.join(carpeta, nombre)

            try:
                if not os.path.isfile(ruta):
                    if diagnostico is not None:
                        diagnostico['archivos_invalidos'] += 1
                    continue

                mtime = os.path.getmtime(ruta)

            except OSError:
                if diagnostico is not None:
                    diagnostico['archivos_invalidos'] += 1
                continue

            try:
                if os.path.getsize(ruta) <= 0:
                    if diagnostico is not None:
                        diagnostico['archivos_invalidos'] += 1
                    continue

            except OSError:
                # Algunos shares permiten listar/abrir pero no consultar tamaño.
                # El parser del candidato seleccionado verifica su lectura.
                pass

            timestamp, origen = timestamp_real_ticket(
                ruta,
                tipo,
                timestamp_nombre,
            )

            if not timestamp:
                continue

            por_nombre[clave] = TicketCandidato(
                ruta=ruta,
                nombre=nombre,
                tipo=tipo,
                patente=patente,
                timestamp=timestamp,
                timestamp_nombre=timestamp_nombre,
                timestamp_origen=origen,
                mtime=mtime,
            )

    return sorted(
        por_nombre.values(),
        key=lambda item: (
            item.timestamp,
            item.timestamp_nombre,
            '_conflicto_' not in item.nombre.casefold(),
            item.mtime,
            item.nombre,
        ),
        reverse=True,
    )


def seleccionar_candidato(
    candidatos,
    tipo,
    referencia_entrada=None,
    timestamp_entrada=None,
    buscar_uso=None,
    ventana=VENTANA_OPERACIONAL,
    permitir_historicos=False,
    validar_pdf=None,
):
    """Aplica las reglas comunes ENT/SAL sin depender del flujo operacional."""

    tipo = str(tipo or '').strip().upper()
    descartes = []

    ultimo = candidatos[0] if candidatos else None

    for candidato in candidatos:
        motivo = ''

        if tipo not in {'ENT', 'SAL'} or candidato.tipo != tipo:
            motivo = 'TIPO_INVALIDO'

        elif permitir_historicos:
            # QA omite solamente los límites temporales, nunca tipo ni lectura.
            pass

        elif tipo == 'ENT':
            if not referencia_entrada:
                motivo = 'SIN_REFERENCIA_OPERACIONAL'

            elif abs(
                candidato.timestamp - referencia_entrada
            ) > ventana:
                motivo = 'FUERA_VENTANA_8H'

        elif tipo == 'SAL':
            if not timestamp_entrada:
                motivo = 'SIN_TICKET_ENTRADA'

            elif candidato.timestamp <= timestamp_entrada:
                motivo = 'ANTERIOR_AL_ENT'

            elif candidato.timestamp - timestamp_entrada > ventana:
                motivo = 'FUERA_VENTANA_8H'

        else:
            motivo = 'TIPO_INVALIDO'

        citacion_asociada = None

        if not motivo and buscar_uso:
            citacion_asociada = buscar_uso(candidato)

            if citacion_asociada:
                motivo = 'YA_ASOCIADO_OTRA_CITACION'

        if not motivo and validar_pdf:
            try:
                validar_pdf(candidato)
            except Exception as exc:
                motivo = 'PDF_NO_VALIDO'
                logger.warning('TICKET_PDF_INVALIDO archivo=%s error_tipo=%s',
                               candidato.nombre, type(exc).__name__)

        if motivo:
            descartes.append(
                TicketDescarte(
                    candidato,
                    motivo,
                    citacion_asociada,
                )
            )
            continue

        return ResultadoSeleccion(
            candidato,
            tuple(descartes),
            ultimo,
        )

    return ResultadoSeleccion(
        None,
        tuple(descartes),
        ultimo,
    )


def antiguedad(timestamp, ahora):
    return max(
        ahora - timestamp,
        timedelta(0),
    )


def formatear_antiguedad(delta):
    minutos = max(
        int(delta.total_seconds() // 60),
        0,
    )

    horas, minutos = divmod(minutos, 60)

    return (
        f'{horas} h {minutos:02d} min'
        if horas
        else f'{minutos} min'
    )
