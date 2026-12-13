# Portada · EVA 3 · Implementación, despliegue y pruebas

| Campo | Valor |
| --- | --- |
| Proyecto | MSC-02 · Gestión de liberación documental (caso MSC Chile) |
| Asignatura | Proyecto Integrado · TIHV43 |
| Sección | P14-C2 |
| Docente | Edgar Antonio López Riquelme |
| Equipo | G02 · CRL Integra |
| Integrantes | Luis Gaete Jara · Rodrigo Pérez Jopia · Cristian Lobos Fuentes |
| Modalidad | Presencial |
| Versión | 1.1 |
| Fecha de entrega | Jueves 10 de diciembre de 2026 |
| Commit evaluado | El que marca la etiqueta `eva3-final` (`git checkout eva3-final`; el hash se ve con `git rev-parse eva3-final`) |
| Repositorio | https://github.com/LuisGaete/MSC02-Liberacion-Documental |
| Ambiente desplegado | https://crl-integra.alumnos.itlopez.com |

## Entregables y dónde están

| Entregable | Ubicación |
| --- | --- |
| Código fuente, historial y datos semilla | Este repositorio (`README.md`: puesta en marcha; `cargar_demo` y `cargar_escenario`: datos semilla) |
| Manual de despliegue | `docs/MONTAJE_SERVIDOR.md` (servidor) y `MSC-02_Manual_tecnico.pdf` (instalación local, configuración y pruebas) |
| Manual de usuario | `MSC-02_Manual_de_usuario.pdf`: tareas por rol, pasos numerados, capturas del sistema y mensajes de error |
| Sistema desplegado | https://crl-integra.alumnos.itlopez.com |
| Plan de pruebas y trazabilidad | `README.md` (requerimiento → pantalla → caso) y `docs/DEMO_SPRINT1.md` a `docs/DEMO_SPRINT3.md` |
| Decisiones y cambios respecto del diseño | `docs/DECISIONES.md` (cambios declarados: #27 alta individual de clientes, #28 límite de intentos de ingreso, #29 datos semilla) |

## Credenciales de prueba por rol

| Usuario | Rol |
| --- | --- |
| `doc.ana`, `doc.bruno` | Documentación |
| `vent.carla`, `vent.pedro` | Ventanilla |
| `cons.diego` | Consulta |
| `fin.elena` | Control posterior (Finanzas) |
| `ti.admin` | TI (sitio técnico `/ti/`) |

La contraseña del ambiente desplegado se entrega al docente aparte: el repositorio es público y no
guarda secretos. En una instalación local con `cargar_demo` la contraseña es `msc02demo`.

## Datos semilla para los casos del plan

Los casos se pueden ejecutar sin preparar nada: el escenario de prueba ya trae clientes con y sin
exención, un borrador sin respaldo y una entrega para Control posterior. Detalle en `README.md`,
sección "Escenario de prueba (datos semilla)".
