# Guion de la revisión del Sprint 3 y evidencia para el EVA 3 · 24 de diciembre de 2026

Hito del EVA 2: "incremento completo preparado para EVA 3". Duración sugerida: 15 minutos.
Esta revisión cierra el alcance aprobado: imputación, API, gráfico, credenciales y recuperación.

## Preparación

```powershell
.\.venv\Scripts\python.exe manage.py flush --no-input
.\.venv\Scripts\python.exe manage.py cargar_demo
.\.venv\Scripts\python.exe manage.py runserver
```

Antes de empezar, repita la demo del Sprint 2 (pasos 1 a 6) para tener entregas y rechazos del día.
Tenga a mano `datos_demo\claves_api_demo.txt`.

## Recorrido

| # | Quién | Qué se hace | Qué debe verse | Caso |
| --- | --- | --- | --- | --- |
| 1 | Rodrigo | `fin.elena` → Control → abrir la entrega `BL-001` → ver cédula y poder | Documentos visibles; en Auditoría aparece `EVIDENCIA_VISUALIZADA` | RF08 |
| 2 | Rodrigo | Imputar con motivo "Cliente no calificaba como VIP" | "Entrega imputada"; invalidación externa "Pendiente". La decisión y la entrega originales siguen ahí | CP-14 |
| 3 | Rodrigo | Registrar la invalidación externa: referencia `MSCLINK-778899` + constancia PDF | Estado "Confirmada" con la constancia descargable | CP-14 |
| 4 | Luis | Con `ti.admin` en `/ti/` dar a `vent.carla` también el perfil Control posterior. Carla intenta imputar SU entrega | Bloqueado: "Quien registró la entrega no puede imputarla" | CP-15 |
| 5 | Luis | `python manage.py test control.tests.CP16PlazoTests` | Límite de un año calendario incluido, 29 de febrero | CP-16 |
| 6 | Luis | API con la clave de Container Control System: `curl.exe -H "X-API-Key: ..." http://127.0.0.1:8000/api/v1/clientes/0100001/exencion` | JSON con `vip`, `alcances` y `numero_decision`. Sin clave → 401. SAP inexistente → 404 | CP-17 |
| 7 | Luis | `python manage.py test integracion.tests.CP18LimiteTests` (o con PostgreSQL, el de 20 peticiones simultáneas) | La 61 recibe 429 con Retry-After; MSC Go sigue respondiendo | CP-18 |
| 8 | Luis | `credencial_api rotar "Container Control System"`; probar la clave nueva y la antigua; `revocar` la antigua | Nueva 200, antigua 200 hasta revocarla y luego 401; MSC Go no se afecta. En "API y consumidores" no aparece ningún secreto | CP-19 |
| 9 | Cristian | `cons.diego` → Seguimiento: día de hoy y clic en otro día del gráfico | Totales del día, gráfico de 14 días, desglose por empresa y bloque horario; "Ver como tabla" | CP-26 |
| 10 | Cristian | `perfil vent.carla --retirar VENTANILLA --ticket TI-2210 --ejecutor ti.admin`; Carla recarga la consulta | 403 en la siguiente petición; Auditoría muestra ticket, ejecutor y perfil | CP-20 |
| 11 | Cristian | `respaldo crear` y `respaldo restaurar respaldos\<carpeta>` | Informe con `aprobado: true`, archivos verificados, RTO observado y RPO | CP-24 |
| 12 | Rodrigo | `medir_rendimiento` | p95 de ventanilla y API bajo objetivo, con 2.500 liberaciones sintéticas | CP-27 |
| 13 | Rodrigo | `python manage.py test` | 141 pruebas OK | todos |

## Evidencia para el informe EVA 3

Por cada caso de prueba, guarden: la captura de pantalla o la salida de consola, la fecha, quién lo
ejecutó y el resultado (aprobado / no aprobado con la brecha). Para CP-24 y CP-27, adjunten el
informe JSON que genera el comando.

| Caso | Evidencia automática | Evidencia manual sugerida |
| --- | --- | --- |
| CP-01 a CP-11 | `manage.py test clientes reglas atencion` | Capturas de la demo de los Sprints 1 y 2 |
| CP-12, CP-20 | `manage.py test metricas` | Captura del 403 tras retirar el perfil |
| CP-13 | `manage.py test auditoria` | Pantalla Auditoría |
| CP-14 a CP-16 | `manage.py test control` | Capturas de UI-06 |
| CP-17 a CP-19 | `manage.py test integracion` | Salida de `curl.exe` y de `credencial_api` |
| CP-21 a CP-23, CP-35 | `manage.py test continuidad` | Consola de la estación y pantalla Contingencia |
| CP-24 | `manage.py test metricas` | `restauracion_prueba\informe_restauracion.json` |
| CP-26 | `manage.py test metricas` | Captura de UI-07 |
| CP-27 | — | Salida de `medir_rendimiento` |
| CP-25 (corte del Excel) | — | Procedimiento y acta de corte: es una actividad con el cliente, no de software |
| CP-28 (usabilidad) | — | Cronometrar a un compañero registrando una entrega completa (meta: menos de 2 min) |
| CP-29 (revisión) | — | Revisión cruzada del código, sin secretos en el ZIP e instalación desde el LEEME |

## Preguntas probables

- **¿La API puede liberar un BL?** No. Crea una decisión informativa que la confirmación de entrega
  rechaza; además una restricción de la base exige que una decisión de API no tenga operador humano.
- **¿Qué pasa si se filtra la clave de MSC Go?** TI la revoca de inmediato con `credencial_api
  revocar`; deja de funcionar en la siguiente petición y los otros sistemas siguen operando.
- **¿Por qué la imputación no borra la entrega?** Porque la entrega ocurrió: borrarla eliminaría la
  evidencia. La imputación es un hecho nuevo, y la invalidación del BL físico se hace en el sistema externo.
- **¿Cumplen el RPO de 15 minutos?** El ensayo mide la antigüedad de la copia. Para 15 minutos reales
  se necesita la recuperación continua del PostgreSQL administrado; está declarado como requisito de TI.
