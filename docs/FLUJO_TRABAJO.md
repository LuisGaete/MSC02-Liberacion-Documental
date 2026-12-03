# Flujo de trabajo del equipo (G02 · CRL Integra)

Cómo trabajamos el repositorio de MSC-02, según lo comprometido en la EVA 1 (§6.5: GitHub, ramas
por funcionalidad y revisión por pull request) y la EVA 2 (§6: responsables y revisión cruzada).

## Responsables y revisión cruzada

| Integrante | Rol | Revisa sus pull requests |
|---|---|---|
| Rodrigo Pérez Jopia | Scrum Master, análisis, relación con el cliente y continuidad operativa | Luis (flujos y documentación) |
| Luis Gaete Jara | Backend, API, datos, identidad y seguridad | Cristian (contratos y controles) |
| Cristian Lobos Fuentes | Frontend, dashboard y QA; interfaces de documentos y contingencia | Rodrigo (casos y recuperación) |

## Ramas

- `main` siempre funciona: solo se actualiza por pull request aprobado.
- Una rama por funcionalidad, creada desde `main` actualizado:
  `sprint<N>/<tema>`, por ejemplo `sprint1/identidad-auditoria` o `sprint2/entrega-rechazo`.
- La rama se borra después de unirla.

## Commits

- Mensaje en español, en presente y con la historia o requisito: `HU-11: importa clientes desde Excel (RF16)`.
- Un commit hace una sola cosa. No se suben `.env`, bases de datos, `datos_demo/` ni documentos de clientes.

## Pull requests

1. El título nombra la historia o el requisito; la descripción dice qué cambia y cómo probarlo.
2. Antes de pedir revisión: `python manage.py test` en verde y `python manage.py makemigrations --check` sin cambios.
3. El revisor de la tabla lo revisa y aprueba; si pide cambios, se corrigen en la misma rama.
4. Se une a `main` y el resto del equipo actualiza su copia (Pull) antes de seguir.

## Definición de terminado

Una historia está terminada cuando sus casos de prueba (CP) pasan, el pull request fue aprobado por
el revisor cruzado y la decisión relevante quedó en `docs/DECISIONES.md`. Para cerrar un incremento no
deben quedar fallas críticas de exención, aduanas, integridad, acceso o recuperación (EVA 2, §11).
