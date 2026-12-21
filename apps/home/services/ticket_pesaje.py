"""Descubrimiento y validación común de tickets COM_ENT / COM_SAL.

Este módulo no persiste ni copia archivos. La separación es deliberada: primero se
descubre y muestra un candidato al operador; solo una confirmación posterior puede
congelarlo en la citación.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as datetime_timezone
from io import BytesIO
import logging
import os
import re

from django.conf import settings
from django.utils import timezone
from pypdf import PdfReader


logger = logging.getLogger(__name__)

RUTA_COMPARTIDA_PREDETERMINADA = r'\\10.98.100.26\tickets'


def ruta_compartida_tickets():
    # Usa la configuracion local si existe y mantiene la UNC productiva.
    return (
        str(getattr(settings, 'TICKET_PESAJE_SHARED_PATH', '') or '').strip()
        or os.getenv('TICKET_PESAJE_SHARED_PATH', '').strip()
        or RUTA_COMPARTIDA_PREDETERMINADA
    )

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

# Pie del comprobante: fecha de impresión/emisión, separada de las filas de
# pesaje. La romana puede partir los segundos en una línea aparte.
PATRON_EMISION = re.compile(
    r'(?m)^\s*(\d{2})-(\d{2})-(\d{4})\s+(\d{1,2}):(\d{2})\s*:\s*(\d{2})\s*$'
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
    folio: str = ''
    patente_pdf: str = ''
    fecha_emision: datetime | None = None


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
    candidatos_validos: tuple[TicketCandidato, ...] = ()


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

        if len(match.group('anio')) == 2:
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


def extraer_folio(lineas):
    texto_completo = '\n'.join(lineas)
    match = re.search(r'Folio\s*Nro\.?\s*:?\s*(\d{3,})', texto_completo, re.IGNORECASE)
    if match:
        return match.group(1)
    for indice, linea in enumerate(lineas):
        if re.search(r'Folio\s+Nro', linea, re.IGNORECASE):
            for candidata in lineas[indice + 1:indice + 10]:
                if re.fullmatch(r'\d{3,}', candidata.strip()):
                    return candidata.strip()
    return ''


def extraer_patente(lineas):
    # Admite tambien patentes alfanumericas como RHN8E49; exige letras y digitos.
    patron = (r'(?:[A-Z]{2,4}[- ]?\d{2,4}|[A-Z]{2}\d{3}[A-Z]{2}'
              r'|(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{5,8})')
    for indice, linea in enumerate(lineas):
        match = re.search(
            rf'Patente(?:\s+Cami[oó]n)?\s*:?\s+({patron})\b',
            linea, re.IGNORECASE,
        )
        if match:
            return normalizar_patente(match.group(1))
        # El formato de romana imprime las etiquetas antes de sus valores.
        if re.fullmatch(r'Patente\s+Cami[oó]n\s*:?', linea, re.IGNORECASE):
            return next((
                normalizar_patente(valor)
                for valor in lineas[indice + 1:indice + 10]
                if re.fullmatch(patron, valor, re.IGNORECASE)
            ), '')
    return ''


def _datos_pdf(ruta):
    encontrados = []
    textos = []
    fecha_invalida = False

    try:
        with open(ruta, 'rb') as archivo:
            contenido = BytesIO(archivo.read())
            contenido.name = archivo.name
            reader = PdfReader(contenido)

            for pagina in reader.pages:
                texto = pagina.extract_text() or ''
                textos.append(texto)
                for match in PATRON_PESADA.finditer(texto):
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
                        fecha_invalida = True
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

    lineas = [linea.strip() for linea in '\n'.join(textos).splitlines() if linea.strip()]
    # Una fecha explícita inválida no puede sustituirse por la del nombre.
    fecha_emision = None
    for match in PATRON_EMISION.finditer('\n'.join(textos)):
        dia, mes, anio, hora, minuto, segundo = match.groups()
        try:
            fecha_emision = datetime(int(anio), int(mes), int(dia),
                                     int(hora), int(minuto), int(segundo))
        except ValueError:
            fecha_emision = None
    return ([None] if fecha_invalida else encontrados), extraer_folio(lineas), extraer_patente(lineas), fecha_emision


def _timestamps_pdf(ruta):
    return _datos_pdf(ruta)[0]


def timestamp_real_ticket(ruta, tipo, timestamp_nombre=None):
    timestamps = _timestamps_pdf(ruta)

    if timestamps:
        return (
            timestamps[0] if tipo == 'ENT' else timestamps[-1]
        ), 'PDF'

    return timestamp_nombre, 'NOMBRE_ARCHIVO'


def _nombres_ticket(carpeta, patente, tipo):
    """Filtra en el servidor SMB antes de transferir el catálogo completo."""
    if os.name != 'nt' or not str(carpeta).startswith('\\\\') or not os.path.isdir(carpeta):
        return os.listdir(carpeta)
    import ctypes
    from ctypes import wintypes

    class FindData(ctypes.Structure):
        _fields_ = [
            ('attributes', wintypes.DWORD), ('creation', wintypes.FILETIME),
            ('access', wintypes.FILETIME), ('write', wintypes.FILETIME),
            ('size_high', wintypes.DWORD), ('size_low', wintypes.DWORD),
            ('reserved0', wintypes.DWORD), ('reserved1', wintypes.DWORD),
            ('name', wintypes.WCHAR * 260), ('alternate', wintypes.WCHAR * 14),
        ]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.FindFirstFileW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(FindData)]
    kernel.FindFirstFileW.restype = wintypes.HANDLE
    kernel.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(FindData)]
    kernel.FindNextFileW.restype = wintypes.BOOL
    kernel.FindClose.argtypes = [wintypes.HANDLE]
    kernel.FindClose.restype = wintypes.BOOL
    # Admite los separadores de una patente normalizada; el patrón contractual
    # y la patente exacta vuelven a validarse en descubrir_candidatos.
    patron = 'COM_' + tipo + '_*' + '*'.join(patente) + '*_*.pdf'
    datos = FindData()
    handle = kernel.FindFirstFileW(os.path.join(carpeta, patron), ctypes.byref(datos))
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error == 2:
            return []
        raise ctypes.WinError(error)
    nombres = []
    try:
        while True:
            nombres.append(datos.name)
            if not kernel.FindNextFileW(handle, ctypes.byref(datos)):
                error = ctypes.get_last_error()
                if error != 18:
                    raise ctypes.WinError(error)
                return nombres
    finally:
        kernel.FindClose(handle)


def descubrir_candidatos(
    carpetas,
    patente,
    tipo,
    excluir_nombres=None,
    diagnostico=None,
    nombres_incluidos=None,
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
    incluidos = {str(nombre).casefold() for nombre in nombres_incluidos} if nombres_incluidos is not None else None
    if diagnostico is not None:
        diagnostico.update(carpetas_accesibles=[], carpetas_inaccesibles=[],
                           errores_carpetas=[], coincidencias=0, archivos_invalidos=0)

    for carpeta in carpetas:
        if not carpeta:
            continue

        try:
            nombres = _nombres_ticket(carpeta, patente, tipo)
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

            if incluidos is not None and clave not in incluidos:
                continue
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

            datos_pdf = _datos_pdf(ruta)
            timestamps, folio, patente_pdf = datos_pdf[:3]
            fecha_emision = datos_pdf[3] if len(datos_pdf) > 3 else None
            timestamp = (timestamps[0] if tipo == 'ENT' else timestamps[-1]) if timestamps else timestamp_nombre
            origen = 'PDF' if timestamps else 'NOMBRE_ARCHIVO'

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
                folio=folio,
                patente_pdf=patente_pdf,
                fecha_emision=fecha_emision,
            )

    return sorted(por_nombre.values(), key=_orden_candidato, reverse=True)


def instante_ticket(fecha):
    """Compara instantes UTC; nombres/PDF sin offset usan la zona de planta.

    Una hora local ambigua o inexistente durante un cambio DST no identifica
    un instante real: se rechaza, salvo que venga con un offset explícito.
    """
    if not isinstance(fecha, datetime):
        return None
    if timezone.is_naive(fecha):
        zona = timezone.get_default_timezone()
        if fecha.replace(tzinfo=zona, fold=0).utcoffset() != fecha.replace(tzinfo=zona, fold=1).utcoffset():
            return None
        fecha = fecha.replace(tzinfo=zona)
    try:
        instante = fecha.astimezone(datetime_timezone.utc)
        if instante.astimezone(fecha.tzinfo).replace(tzinfo=None) != fecha.replace(tzinfo=None):
            return None
        return instante
    except (ValueError, OverflowError):
        return None


def _orden_candidato(item):
    minimo = datetime.min.replace(tzinfo=datetime_timezone.utc)
    return (
        instante_ticket(item.timestamp) or minimo,
        instante_ticket(item.fecha_emision) or minimo,
        instante_ticket(item.timestamp_nombre) or minimo,
        item.mtime,
        '_conflicto_' not in item.nombre.casefold(),
        item.nombre,
    )


def motivo_invalidez(
    candidato, tipo, ahora, referencia_entrada=None, timestamp_entrada=None,
    patente=None, folio_entrada=None, ventana=VENTANA_OPERACIONAL, *,
    permitir_historicos=False,
    qa_sbh_sin_ventana=False,
):
    """Reglas únicas para descubrir, confirmar y finalizar ENT/SAL."""
    tipo = str(tipo or '').strip().upper()
    if tipo not in {'ENT', 'SAL'} or candidato.tipo != tipo:
        return 'TIPO_INVALIDO'
    if patente is not None and normalizar_patente(candidato.patente) != normalizar_patente(patente):
        return 'PATENTE_NO_COINCIDE'
    if candidato.patente_pdf and normalizar_patente(candidato.patente_pdf) != normalizar_patente(candidato.patente):
        return 'PATENTE_NO_COINCIDE'
    fecha = instante_ticket(candidato.timestamp)
    actual = instante_ticket(ahora)
    if fecha is None or actual is None:
        return 'FECHA_INVALIDA'
    if fecha > actual:
        return 'FECHA_FUTURA'
    if qa_sbh_sin_ventana:
        # El backend habilita esta política solo para SBH QA. La identidad,
        # el tipo y la lectura del PDF se conservan. El uso previo se admite
        # solo con esta misma politica QA validada por el backend.
        return ''
    if tipo == 'SAL':
        entrada = instante_ticket(timestamp_entrada)
        if entrada is None:
            return 'SIN_TICKET_ENTRADA'
        if fecha <= entrada:
            return 'ANTERIOR_AL_ENT'
        if folio_entrada is not None:
            if not str(folio_entrada).strip() or not str(candidato.folio).strip():
                return 'SIN_FOLIO_CICLO'
            if str(candidato.folio).strip() != str(folio_entrada).strip():
                return 'FOLIO_NO_COINCIDE'
    if not permitir_historicos and actual - fecha > ventana and not _reemision_sal_del_ciclo(
        candidato, tipo, actual, fecha, entrada if tipo == 'SAL' else None,
        folio_entrada, ventana,
    ):
        return 'FUERA_VENTANA_8H'
    if tipo == 'ENT' and not permitir_historicos:
        referencia = instante_ticket(referencia_entrada)
        if referencia is None:
            return 'SIN_REFERENCIA_OPERACIONAL'
        if fecha < referencia.replace(second=0, microsecond=0):
            return 'ANTERIOR_A_OPERACION'
        # Conserva la asociación temporal al ingreso de la operación actual.
        if abs(fecha - referencia) > ventana:
            return 'FUERA_REFERENCIA_OPERACIONAL'
    return ''


def _reemision_sal_del_ciclo(candidato, tipo, actual, pesaje, entrada, folio_entrada, ventana):
    """Admite una reimpresión reciente sin convertir su emisión en pesaje.

    La identificación del ciclo exige ENT asociado, folio y patente leídos del
    PDF, además de un nombre contractual que conserve la hora del pesaje.
    """
    emision = instante_ticket(candidato.fecha_emision)
    nombre = instante_ticket(candidato.timestamp_nombre)
    return bool(
        tipo == 'SAL'
        and '_conflicto_' in candidato.nombre.casefold()
        and candidato.timestamp_origen == 'PDF'
        and candidato.folio and folio_entrada
        and str(candidato.folio).strip() == str(folio_entrada).strip()
        and candidato.patente_pdf
        and normalizar_patente(candidato.patente_pdf) == normalizar_patente(candidato.patente)
        and entrada and entrada < pesaje
        and nombre and abs(nombre - pesaje) < timedelta(minutes=1)
        and emision and pesaje <= emision <= actual
        and actual - emision <= ventana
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
    ahora=None,
    patente=None,
    folio_entrada=None,
    qa_sbh_sin_ventana=False,
    listar_validos=False,
):
    """Aplica las reglas comunes ENT/SAL sin depender del flujo operacional."""

    tipo = str(tipo or '').strip().upper()
    descartes = []
    validos = []

    candidatos = sorted(candidatos, key=_orden_candidato, reverse=True)
    ultimo = candidatos[0] if candidatos else None
    ahora = ahora if ahora is not None else timezone.now()

    for candidato in candidatos:
        motivo = motivo_invalidez(
            candidato, tipo, ahora, referencia_entrada, timestamp_entrada,
            patente, folio_entrada, ventana, permitir_historicos=permitir_historicos,
            qa_sbh_sin_ventana=qa_sbh_sin_ventana,
        )

        citacion_asociada = None

        if not motivo and buscar_uso:
            citacion_asociada = buscar_uso(candidato)

            if citacion_asociada and not qa_sbh_sin_ventana:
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

        if listar_validos:
            validos.append(candidato)
            continue
        return ResultadoSeleccion(
            candidato,
            tuple(descartes),
            ultimo,
        )

    return ResultadoSeleccion(
        validos[0] if validos else None,
        tuple(descartes),
        ultimo,
        candidatos_validos=tuple(validos),
    )


def antiguedad(timestamp, ahora):
    fecha = instante_ticket(timestamp)
    actual = instante_ticket(ahora)
    if fecha is None or actual is None:
        return timedelta(0)
    return max(
        actual - fecha,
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
