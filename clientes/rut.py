"""Validación y normalización de RUT chileno (módulo 11)."""
import re


def normalizar(rut: str) -> str:
    """'12.345.678-5' -> '12345678-5'. Devuelve '' si no tiene forma de RUT."""
    if rut is None:
        return ""
    limpio = re.sub(r"[.\s-]", "", str(rut)).upper()
    if not re.fullmatch(r"\d{1,9}[0-9K]", limpio):
        return ""
    return f"{int(limpio[:-1])}-{limpio[-1]}"


def digito_verificador(cuerpo: int) -> str:
    suma, factor = 0, 2
    for d in reversed(str(cuerpo)):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    resto = 11 - (suma % 11)
    return {11: "0", 10: "K"}.get(resto, str(resto))


def es_valido(rut: str) -> bool:
    normal = normalizar(rut)
    if not normal:
        return False
    cuerpo, dv = normal.split("-")
    return digito_verificador(int(cuerpo)) == dv


def formatear(rut: str) -> str:
    """'12345678-5' -> '12.345.678-5' para mostrar en pantalla."""
    normal = normalizar(rut)
    if not normal:
        return rut
    cuerpo, dv = normal.split("-")
    return f"{int(cuerpo):,}".replace(",", ".") + f"-{dv}"
