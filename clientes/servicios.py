"""Alta individual de clientes (mejora detectada en las pruebas de la EVA 3).

Aplica las mismas reglas que la importación masiva (RF16): RUT con dígito verificador
válido, código SAP único guardado como texto (conserva ceros iniciales) y nombre obligatorio.
No crea reglas de exención: la condición VIP sigue entrando solo como regla con respaldo de
Finanzas. Queda auditada en la misma transacción.
"""
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from auditoria.servicios import registrar_evento

from . import rut as rut_util
from .models import Cliente


@dataclass
class DatosCliente:
    nombre: str
    rut: str
    codigo_sap: str


def validar(datos: DatosCliente) -> dict:
    """Devuelve los errores por campo (vacío si todo está bien)."""
    errores = {}
    nombre = (datos.nombre or "").strip()
    sap = (datos.codigo_sap or "").strip()
    if not nombre:
        errores["nombre"] = "El nombre es obligatorio."
    elif len(nombre) > 200:
        errores["nombre"] = "El nombre admite hasta 200 caracteres."
    if not rut_util.es_valido(datos.rut or ""):
        errores["rut"] = "RUT inválido: revise el dígito verificador."
    if not sap:
        errores["codigo_sap"] = "El código SAP es obligatorio."
    elif len(sap) > 30 or any(c.isspace() for c in sap):
        errores["codigo_sap"] = "El código SAP no admite espacios y tiene hasta 30 caracteres."
    else:
        existente = Cliente.objects.filter(codigo_sap=sap).first()
        if existente:
            errores["codigo_sap"] = f"El código SAP {sap} ya pertenece a {existente.nombre}."
    return errores


def crear_cliente(datos: DatosCliente, *, actor: str) -> Cliente:
    errores = validar(datos)
    if errores:
        raise ValidationError(errores)
    try:
        with transaction.atomic():
            cliente = Cliente.objects.create(
                nombre=datos.nombre.strip(), rut=rut_util.normalizar(datos.rut),
                codigo_sap=datos.codigo_sap.strip())
            registrar_evento(tipo="CLIENTE_CREADO", agregado=cliente, actor=actor, payload={
                "origen": "alta individual", "codigo_sap": cliente.codigo_sap,
                "rut": cliente.rut, "nombre": cliente.nombre})
    except IntegrityError:
        # Otra persona creó el mismo código SAP en el mismo instante: la restricción única lo impide.
        raise ValidationError({"codigo_sap": f"El código SAP {datos.codigo_sap.strip()} ya existe."})
    return cliente


def otros_sap_del_rut(cliente: Cliente) -> list[str]:
    """Un mismo RUT puede tener más de un código SAP; se avisa para evitar duplicados por error."""
    return list(Cliente.objects.filter(rut=cliente.rut).exclude(pk=cliente.pk).values_list("codigo_sap", flat=True))
