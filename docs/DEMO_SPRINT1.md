# Guion de la revisión del Sprint 1 · viernes 27 de noviembre de 2026

Duración sugerida: 10 a 12 minutos. Hito del EVA 2: "diseño revisable y primer incremento de clientes
y reglas". Lo que el EVA 2 prometió verificar en esta revisión:

1. una fila inválida no carga un cliente,
2. una regla sin respaldo no se activa,
3. una edición conserva su versión anterior.

## Antes de empezar (5 minutos antes)

```powershell
.\.venv\Scripts\Activate.ps1
python manage.py flush --no-input      # base limpia
python manage.py cargar_demo
python manage.py runserver
```

Abra dos navegadores (o uno normal y otro en modo incógnito) para tener a dos analistas a la vez.

## Recorrido

| # | Quién expone | Qué se hace | Qué debe verse | Caso |
| --- | --- | --- | --- | --- |
| 1 | Rodrigo | Ingresa como `vent.carla` e intenta abrir Reglas | Error 403: Ventanilla no ve ni modifica reglas | RNF01 |
| 2 | Cristian | Ingresa como `doc.ana` → Importar clientes → `datos_demo/clientes_demo.xlsx` → Validar | Vista previa: 8 nuevos, 2 rechazados (fila 6 RUT inválido, fila 8 sin SAP). Columnas VIP, Fecha y Usuario ignoradas | CP-01 |
| 3 | Cristian | Importar filas válidas; luego validar el mismo archivo otra vez | 8 cargados. En el reintento: 0 nuevos y 8 "ya existían": no duplica | CP-01 |
| 4 | Cristian | Descargar observaciones | CSV con las 2 filas y su motivo | CP-01 |
| 5 | Luis | Nueva regla: SAP `0100001`, alcance Ambas, vigencia de hoy a 60 días, solicitante "Marta Pérez", **sin respaldo** → Guardar y activar | Mensaje: "Falta el respaldo de Finanzas… sigue en borrador". En Verificar vigencia, SAP 0100001 → "Sin exención" | CP-03 |
| 6 | Luis | Editar borrador → adjuntar `respaldo_finanzas_demo.pdf` → Activar | Versión 1 activa. Verificar vigencia → "Exento de pago · versión 1" | CP-02 |
| 7 | Luis | Intentar adjuntar `ejecutable_renombrado.pdf` en una nueva versión | Rechazo: el tipo se valida por el contenido, no por la extensión | CP-08 (parcial) |
| 8 | Luis | **Conflicto**: `doc.ana` y `doc.bruno` abren "Crear nueva versión" de la misma regla. Ana guarda y activa. Luego Bruno guarda | Ana crea la v2. Bruno recibe: "Otro usuario guardó la versión 2 mientras usted editaba… nada fue sobrescrito". El historial muestra v1 (reemplazada) y v2 (activa) | CP-04 |
| 9 | Luis | Verificar vigencia con un momento antes del inicio y otro igual al término | Sin exención en ambos; con exención dentro del intervalo | CP-05 |
| 10 | Rodrigo | Desactivar la regla con motivo "Finanzas revoca" | Se crea una versión "Desactivada"; deja de eximir; la historia se conserva | RF03 |
| 11 | Rodrigo | Auditoría → filtrar por la regla | Cada paso con fecha, actor y detalle. Explicar: solo inserción, misma transacción | RF15 |
| 12 | Cristian | Mostrar `python manage.py test` | Todas OK (las de hilos en paralelo se omiten en SQLite y corren en PostgreSQL) | todos |

## Preguntas probables y respuesta corta

- **¿Por qué el reintento no duplica clientes?** El código SAP es único en la base; si ya existe con
  el mismo RUT queda "sin cambios", y con otro RUT se rechaza: nunca se reasigna.
- **¿Qué impide activar sin respaldo si alguien se salta la pantalla?** El servicio valida, y además
  la base tiene una restricción CHECK: una versión activa sin respaldo ni solicitante no se puede
  guardar.
- **¿Cómo se evita que dos analistas se pisen?** Control optimista: cada formulario lleva el número
  de versión que se estaba viendo; si cambió, conflicto. Y la base tiene UNIQUE(regla, número), así
  que dos versiones iguales no pueden existir aunque guarden en el mismo milisegundo. Hay una prueba
  con dos hilos en paralelo que lo demuestra en PostgreSQL.
- **¿Por qué SQLite?** Solo para la demo en cualquier PC. El sistema corre igual en PostgreSQL
  cambiando una línea del `.env`, y las pruebas pasan en ambos.
- **¿Qué es simulado?** MSC-01 (usuarios y grupos de Django), el almacenamiento (carpeta privada) y
  MongoDB (opcional). Está declarado en el README y en el EVA 2.

## Pendiente para validar en esta revisión (C-07)

Pedir al Gerente de Documentación que confirme o deje como supuesto: RNF04 (2 s en pantalla, 300 ms
en API), RNF06 (99,5 %) y RNF07 (RTO 4 h, RPO 15 min). Registrar la respuesta en el acta.
