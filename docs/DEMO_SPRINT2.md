# Guion de la revisión del Sprint 2 · jueves 11 de diciembre de 2026

Hito del EVA 2: "MVP demostrable y flujo de caída y reenvío". Esta revisión responde en vivo las dos
preguntas que el docente hizo en la defensa del EVA 2: **dos ventanillas al mismo tiempo** y
**cómo se resincroniza el sistema después de una caída**. Duración sugerida: 15 minutos.

## Preparación (10 minutos antes)

```powershell
.\.venv\Scripts\Activate.ps1
python manage.py flush --no-input
python manage.py cargar_demo
python manage.py runserver
```

1. Como `doc.ana`: importar `datos_demo/clientes_demo.xlsx` y crear una regla activa para SAP
   `0100001` (alcance Ambas, de hoy a 60 días, solicitante "Marta Pérez", respaldo
   `respaldo_finanzas_demo.pdf`).
2. Abrir **tres navegadores** (normal, incógnito y otro navegador): `vent.carla`, `vent.pedro` y `doc.ana`.
3. En otra ventana de PowerShell, configurar la estación (README, sección "Estación de recepción local").

## Recorrido

| # | Quién | Qué se hace | Qué debe verse | Caso |
| --- | --- | --- | --- | --- |
| 1 | Rodrigo | Carla busca "Andes" → elige el cliente → booking `BK-7781`, Exportación → Consultar | Decisión `DEC-2026-…` (número correlativo; la entrega del escenario de prueba usa el primero): "Liberado · regla versión 1", ventana de 30 minutos | CP-06, CP-07 |
| 2 | Rodrigo | Pedro consulta el mismo booking | Ambos ven el aviso "Atención en curso: … abrió este booking" | CP-30 |
| 3 | Cristian | Carla guarda la preparación sin poder y con aduanas "No verificado" e intenta confirmar | Bloqueo: "falta adjuntar el poder notarial; aduanas no verificadas" | CP-09 |
| 4 | Cristian | Carla intenta subir `ejecutable_renombrado.pdf` como poder | Rechazo: tipo validado por contenido | CP-08 |
| 5 | Cristian | Carla completa (poder real, aduanas "Sin hallazgo") y confirma con folio `BL-001` **haciendo doble clic** | Una sola entrega. El segundo envío: "ya estaba registrada… No se duplicó" | CP-10, CP-32 |
| 6 | Luis | Pedro prepara y confirma con el **mismo folio** `BL-001` | "El folio BL-001 ya está registrado en otra entrega". En Auditoría: `ALERTA_FOLIO_DUPLICADO` | CP-10 |
| 7 | Luis | Mostrar `python manage.py test atencion` con PostgreSQL, o explicar `CP31DosVentanillasEnParaleloTests` | Dos hilos confirman exactamente al mismo tiempo: queda una sola entrega | CP-31 |
| 8 | Luis | **Minuto 12**: Carla consulta otro booking (`BK-2002`). Ana desactiva la regla con motivo "Finanzas revoca". Esperar 10 segundos en la pantalla de Carla | Aparece el aviso "La exención fue revocada por Finanzas a las HH:MM". Si Carla intenta confirmar: bloqueado. Registra rechazo "Exención revocada durante la atención" | CP-36 |
| 9 | Rodrigo | **Caída**: detener el servidor (Ctrl+C). En la estación: `recibir` con los datos del README | Recibo "PENDIENTE DE VALIDACIÓN: NO autoriza el retiro del BL" | CP-21 |
| 10 | Rodrigo | `sincronizar` con el servidor detenido | "La conexión con el centro no es estable todavía" | CP-21 |
| 11 | Luis | Levantar el servidor. `sincronizar` dos veces | Primera: 1 conciliada. Segunda: 0 nuevas. En Contingencia hay una sola solicitud | CP-22 |
| 12 | Cristian | En Contingencia, Carla pulsa "Retomar atención" | Nueva decisión con la regla vigente (ya revocada: "Sin exención"). Representante y documentos precargados; PDI y aduanas en "no consultado" | CP-35 |
| 13 | Rodrigo | `python manage.py test` | 82 pruebas OK | todos |

## Respuestas cortas para las preguntas del docente

**¿Qué pasa si dos ventanillas confirman al mismo tiempo?**
La confirmación bloquea la fila de la decisión en la base de datos; la segunda ventanilla espera, y al
continuar ve que la decisión ya está resuelta. Si son dos decisiones distintas sobre el mismo BL, el
folio es único en la base: solo una entrega se registra y la otra recibe el error y queda una alerta.
Lo probamos con dos hilos en paralelo en PostgreSQL (CP-31).

**¿Y si alguien hace doble clic?**
Cada pantalla de confirmación lleva una clave de idempotencia; el segundo envío devuelve la misma
entrega (CP-10).

**¿Cómo se sincroniza después de una caída, sin duplicar?**
La estación local no decide nada: solo recibe y cifra. Al volver la red espera una conexión estable,
reautentica al operador y envía una solicitud a la vez con su UUID. El centro tiene UNIQUE por
estación y UUID: un reenvío devuelve el mismo registro. Si la red se corta a mitad, lo que no tuvo
acuse se reenvía con el mismo UUID. Un folio que ya existe abre conflicto y nunca sobrescribe una
entrega (CP-22, CP-23, CP-35).

**¿Y si Finanzas revoca en el minuto 12 de una ventana de 30?**
La ventana protege de cambios que no restringen; una revocación la corta. En la misma transacción de
la revocación, la decisión pasa a superada; la ventanilla ve el aviso y el servidor bloquea la entrega
con exención. Si la entrega ya estaba confirmada, es válida y queda marcada para el control posterior
(CP-36).

## Pendiente para validar en esta revisión

- Ventana de atención de 30 minutos (propuesta del equipo, EVA 2).
- Parámetros de la estación: conexión estable (3 respuestas cada 2 s), purga a las 24 h, escalamiento
  a las 72 h, sesión de turno de 8 h.
- Si C-07 no se validó el 27 de noviembre: RNF04, RNF06 y RNF07.
