"""
Perfiles corporativos de MSC-01 que MSC-02 reutiliza (EVA 2, sección 10).

MSC-02 NO administra perfiles: en producción los asigna y revoca IT Support en
MSC-01 mediante ticket (C-04 / CAL-06). Para el desarrollo y la EVA 3 se usa un
simulador del contrato de identidad: usuarios y grupos de Django con los mismos
nombres de perfil. El backend nunca acepta un perfil enviado por el navegador.
"""
DOCUMENTACION = "DOCUMENTACION"
VENTANILLA = "VENTANILLA"
CONSULTA = "CONSULTA"
CONTROL_POSTERIOR = "CONTROL_POSTERIOR"

TODOS = (DOCUMENTACION, VENTANILLA, CONSULTA, CONTROL_POSTERIOR)

NOMBRES = {
    DOCUMENTACION: "Documentación",
    VENTANILLA: "Ventanilla",
    CONSULTA: "Consulta",
    CONTROL_POSTERIOR: "Control posterior (Finanzas)",
}


def perfiles_de(usuario) -> set[str]:
    """Perfiles vigentes del usuario según el simulador de MSC-01."""
    if not getattr(usuario, "is_authenticated", False) or not usuario.is_active:
        return set()
    return set(usuario.groups.filter(name__in=TODOS).values_list("name", flat=True))


def tiene_perfil(usuario, *perfiles: str) -> bool:
    return bool(perfiles_de(usuario) & set(perfiles))
