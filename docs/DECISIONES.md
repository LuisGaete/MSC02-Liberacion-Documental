# Decisiones técnicas (para explicar en la defensa)

## Sprint 1

Cada decisión indica qué requisito resuelve y dónde está en el código.

### 1. Las reglas de negocio viven en `servicios.py`, no en las pantallas

`reglas/servicios.py` y `clientes/importacion.py` contienen las reglas; las vistas solo reciben el
formulario y muestran el resultado. Así la pantalla y la API del Sprint 3 usan el mismo código, y las
pruebas verifican la regla sin pasar por el navegador.

### 2. Dos barreras para cada regla crítica: el servicio y la base de datos

| Regla | Servicio | Restricción en la base (`reglas/models.py`) |
| --- | --- | --- |
| Una versión activa exige solicitante y respaldo de Finanzas (RF02) | `_validar_para_activar` | `ck_activa_con_respaldo` (CHECK) |
| No pueden existir dos versiones con el mismo número (RF03, CP-04) | `_bloquear_y_verificar` | `uq_regla_numero` (UNIQUE) |
| Una regla tiene como máximo una versión activa | `_publicar` | `uq_una_activa_por_regla` (UNIQUE parcial) |
| El término es posterior al inicio | validación del formulario y del servicio | `ck_inicio_antes_termino` (CHECK) |
| Un código SAP pertenece a un solo cliente (RF16) | `analizar` | `codigo_sap` UNIQUE |

Si el código tuviera un error o alguien escribiera directo en la base, la restricción igual lo impide.
Hay pruebas que intentan saltarse el servicio y verifican que la base rechaza el cambio.

### 3. Control optimista para dos analistas a la vez (CP-04)

Cada formulario de versión lleva oculto `base_numero`: la versión que el analista estaba viendo. Al
guardar, el servicio bloquea la regla (`select_for_update`) y compara con la última versión real. Si
otro analista guardó antes, lanza `ConflictoVersion` y no escribe nada. La prueba
`CP04DosHilosEnParaleloTests` lanza dos guardados exactamente al mismo tiempo en PostgreSQL y verifica
que uno gana y el otro recibe conflicto. Es el mismo mecanismo que usará la confirmación de entregas
en el Sprint 2 (dos ventanillas a la vez).

### 4. Las versiones publicadas no se editan

Solo un borrador se corrige. Activar, cambiar o desactivar crea la versión siguiente; la anterior
queda como "reemplazada". Desactivar también es una versión, para saber quién retiró la exención,
cuándo y por qué. En el Sprint 2, esa misma transacción dejará "superadas" las decisiones abiertas del
cliente (anexo técnico, Parte C: revocación dentro de la ventana de 30 minutos).

### 5. Vigencia semiabierta: incluye el inicio, excluye el término (CP-05)

`inicio <= momento < termino`. Así no hay ambigüedad en el minuto exacto del término, y dos versiones
consecutivas no se solapan en un instante. Todas las fechas se guardan con zona horaria y se muestran
en hora de Chile.

### 6. La importación nunca convierte el Excel en reglas (CAL-04)

Solo se leen nombre, RUT y SAP. Las columnas VIP, fecha y usuario se informan como ignoradas. Las
exenciones se crean desde cero con respaldo de Finanzas, como pidió el cliente en la entrevista 2.

### 7. Auditoría con outbox transaccional

`registrar_evento` exige estar dentro de una transacción: el evento se guarda junto al hecho. Si el
hecho falla, el evento desaparece con él; nunca hay un hecho sin evento ni un evento de algo que no
ocurrió. El modelo `OutboxEvento` no permite editar ni borrar (solo marcar `publicado_en`).
`publicar_outbox` lo copia a MongoDB usando `evento_id` como `_id`: reintentar no duplica.

### 8. Evidencias: tipo real, tamaño y hash

`evidencias/almacen.py` acepta solo PDF, JPG o PNG verificados por sus primeros bytes, no por la
extensión. Guarda el SHA-256 y verifica la integridad antes de entregar el archivo. Los archivos viven
fuera de las carpetas públicas y cada descarga queda auditada (RNF02).

### 9. SQLite para la demo, PostgreSQL para operar

El mismo código corre en ambos. SQLite permite instalar en cualquier PC sin servidor; PostgreSQL es la
base del diseño y la única donde la prueba de hilos en paralelo tiene sentido. Todas las pruebas pasan en
PostgreSQL 16.

### Limitaciones conocidas del Sprint 1

- Si una transacción se revierte después de guardar un respaldo en disco, el archivo queda huérfano en
  `almacen_privado/`. No afecta a los datos; se limpiará con la tarea de retención del Sprint 3.
- El solicitante de Finanzas es un texto: MSC-02 no administra usuarios de Finanzas.
- El alcance de una regla no se cambia: para otro alcance se desactiva y se crea otra regla.
