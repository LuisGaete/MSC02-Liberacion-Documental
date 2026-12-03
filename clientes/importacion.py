"""
Importación del maestro de clientes desde Excel (HU-11, RF16, UI-01, CP-01).

Flujo en dos pasos: primero se ANALIZA el archivo y se muestra la vista previa;
luego, al confirmar, se IMPORTAN las filas válidas en una sola transacción.

Reglas:
- Solo se leen nombre, RUT y código SAP. Otras columnas (VIP, fecha, usuario)
  se informan como ignoradas: NUNCA se convierten en reglas de exención.
- RUT normalizado y con dígito verificador válido; nombre obligatorio; SAP
  obligatorio y único.
- Reintentar el mismo archivo no duplica: un SAP que ya existe con el mismo RUT
  queda "sin cambios"; con otro RUT se rechaza (no se reasigna).
- Si el archivo no se puede leer, no se carga ninguna fila.
"""
import unicodedata
import uuid
from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction

from auditoria.servicios import registrar_evento

from . import rut as rut_util
from .models import Cliente

SINONIMOS = {
    "nombre": "nombre", "razonsocial": "nombre", "cliente": "nombre", "nombrecliente": "nombre",
    "rut": "rut", "rutcliente": "rut",
    "sap": "sap", "codigosap": "sap", "codsap": "sap", "codigo": "sap", "sapcode": "sap",
}


@dataclass
class FilaValida:
    fila: int
    nombre: str
    rut: str
    sap: str
    nuevo: bool  # False = ya existía con el mismo RUT (sin cambios)


@dataclass
class FilaRechazada:
    fila: int
    nombre: str
    rut: str
    sap: str
    motivo: str


@dataclass
class Analisis:
    validas: list[FilaValida] = field(default_factory=list)
    rechazadas: list[FilaRechazada] = field(default_factory=list)
    columnas_ignoradas: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def nuevas(self) -> list[FilaValida]:
        return [f for f in self.validas if f.nuevo]

    @property
    def sin_cambios(self) -> list[FilaValida]:
        return [f for f in self.validas if not f.nuevo]


def _clave(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return "".join(c for c in texto.lower() if c.isalnum())


def _texto(valor) -> str:
    """Convierte una celda a texto. Un número entero se escribe sin '.0'."""
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def analizar(ruta) -> Analisis:
    from openpyxl import load_workbook

    resultado = Analisis()
    try:
        libro = load_workbook(ruta, read_only=True, data_only=True)
    except Exception:
        resultado.error = "No se pudo leer el archivo. Verifique que sea un Excel .xlsx válido."
        return resultado

    hoja = libro.worksheets[0]
    filas = hoja.iter_rows(values_only=True)
    try:
        encabezados = next(filas)
    except StopIteration:
        resultado.error = "El archivo está vacío."
        return resultado

    posiciones: dict[str, int] = {}
    for i, titulo in enumerate(encabezados):
        destino = SINONIMOS.get(_clave(titulo))
        if destino and destino not in posiciones:
            posiciones[destino] = i
        elif titulo not in (None, ""):
            resultado.columnas_ignoradas.append(str(titulo))

    faltantes = [c for c in ("nombre", "rut", "sap") if c not in posiciones]
    if faltantes:
        resultado.error = ("Faltan columnas obligatorias: " + ", ".join(faltantes)
                           + ". Se esperan Nombre, RUT y Código SAP.")
        return resultado

    existentes = dict(Cliente.objects.values_list("codigo_sap", "rut"))
    vistos: dict[str, int] = {}

    for numero, fila in enumerate(filas, start=2):
        if numero - 1 > settings.IMPORTACION_MAX_FILAS:
            resultado.error = f"El archivo supera el máximo de {settings.IMPORTACION_MAX_FILAS} filas."
            resultado.validas.clear()
            resultado.rechazadas.clear()
            return resultado

        def celda(nombre_col):
            pos = posiciones[nombre_col]
            return _texto(fila[pos]) if pos < len(fila) else ""

        nombre, rut_crudo, sap = celda("nombre"), celda("rut"), celda("sap")
        if not (nombre or rut_crudo or sap):
            continue  # fila completamente vacía

        rut_normal = rut_util.normalizar(rut_crudo)
        motivo = ""
        if not nombre:
            motivo = "Nombre vacío"
        elif not rut_util.es_valido(rut_crudo):
            motivo = "RUT inválido"
        elif not sap:
            motivo = "Código SAP vacío"
        elif sap in vistos:
            motivo = f"Código SAP repetido en el archivo (fila {vistos[sap]})"
        elif sap in existentes and existentes[sap] != rut_normal:
            motivo = "Código SAP ya asignado a otro RUT"

        if motivo:
            resultado.rechazadas.append(FilaRechazada(numero, nombre, rut_crudo, sap, motivo))
            continue

        vistos[sap] = numero
        resultado.validas.append(FilaValida(numero, nombre, rut_normal, sap, nuevo=sap not in existentes))

    libro.close()
    return resultado


def importar(ruta, *, actor: str, nombre_archivo: str = "") -> Analisis:
    """
    Vuelve a analizar el archivo (el maestro pudo cambiar desde la vista previa)
    e inserta las filas nuevas en una sola transacción.
    """
    with transaction.atomic():
        resultado = analizar(ruta)
        if resultado.error:
            return resultado
        nuevos = [Cliente(codigo_sap=f.sap, rut=f.rut, nombre=f.nombre) for f in resultado.nuevas]
        Cliente.objects.bulk_create(nuevos)
        if nuevos or resultado.rechazadas:
            registrar_evento(
                tipo="CLIENTES_IMPORTADOS",
                agregado_tipo="ImportacionClientes",
                agregado_id=str(uuid.uuid4()),
                actor=actor,
                payload={
                    "archivo": nombre_archivo,
                    "cargados": len(nuevos),
                    "sin_cambios": len(resultado.sin_cambios),
                    "rechazados": len(resultado.rechazadas),
                    "sap_cargados": [c.codigo_sap for c in nuevos[:200]],
                    "columnas_ignoradas": resultado.columnas_ignoradas,
                },
            )
    return resultado
