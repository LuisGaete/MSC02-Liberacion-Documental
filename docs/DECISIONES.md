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

## Sprint 2

### 10. Consultar nunca entrega; confirmar sí (anexo, Parte A)

`atencion/servicios.py`. Cada consulta crea su propia decisión con número único: dos ventanillas que
consultan al mismo tiempo obtienen dos decisiones válidas, porque consultar no mueve carga. La
confirmación sigue siete pasos dentro de una transacción (`confirmar_entrega`):

1. si la clave de idempotencia ya se usó, devuelve esa entrega;
2. bloquea la fila de la decisión (`select_for_update`): la otra ventanilla espera;
3. verifica que siga sin desenlace, no superada, no vencida y que sea del mismo operador;
4. verifica respaldos, PDI, aduanas y folio (RF09);
5. inserta la entrega: `UNIQUE(decision)`, `UNIQUE(folio_bl)` y `UNIQUE(clave_idempotencia)` son la
   última barrera, y un CHECK impide guardar una entrega con PDI observado o aduanas con hallazgo;
6. marca la decisión como entregada y escribe el evento en el outbox;
7. confirma. Recién entonces se entrega el BL.

`CP31DosVentanillasEnParaleloTests` lo demuestra con hilos reales en PostgreSQL: misma decisión
confirmada dos veces a la vez, dos ventanillas con el mismo folio y una entrega contra un rechazo
simultáneos. En todos los casos queda exactamente un desenlace. Se repitió seis veces sin fallas.

### 11. El número de decisión (C-03)

`DEC-AAAA-NNNNNNNN`, generado con un contador central por año (`SecuenciaDecision`) que se bloquea en
la misma transacción: dos ventanillas nunca reciben el mismo número. Una restricción UNIQUE lo
respalda. Un salto por transacción cancelada es válido.

### 12. La ventana de 30 minutos y la revocación en el minuto 12 (anexo, Parte C)

La decisión guarda una copia de la versión aplicada (`snapshot`) y nunca se reescribe. Vence a los
30 minutos o al término de la regla, lo que ocurra primero. Un cambio que no restringe (alargar la
vigencia, cambiar el motivo) respeta la ventana. Una revocación sí la corta: `reglas.desactivar`
llama a `superar_decisiones_de_regla` en la misma transacción, y las decisiones abiertas pasan a
"superada". La pantalla consulta el estado cada 10 segundos y muestra el aviso; aunque no lo
mostrara, el paso 3 de la confirmación bloquea la entrega en el servidor. Si la entrega se confirmó
antes, sigue siendo válida y queda marcada (`revocada_despues_en`) para el control posterior. Si
ambas operaciones ocurren en el mismo instante, el bloqueo de fila hace que una espere a la otra
(prueba `test_cp36_revocacion_y_confirmacion_en_el_mismo_instante`).

### 13. La preparación vive en el servidor

Representante, cédula, poder, PDI y aduanas se guardan antes de confirmar (`Preparacion`). Si se
corta la luz o la red, lo subido no se pierde y al reabrir la pantalla se ve el estado real de la
decisión. Guardar la preparación no es una entrega.

### 14. La estación local no decide nada (anexo, Parte B)

`estacion/estacion.py` es un programa independiente: SQLite local, archivos y datos cifrados con
Fernet, sesión de turno de máximo 8 horas para operadores inscritos. **No guarda reglas VIP**: solo
recibe y entrega un recibo "pendiente de validación". Por eso sincronizar es seguro: no hay dos
versiones de una decisión que reconciliar, solo datos que incorporar.

La sincronización (`Estacion.sincronizar`):
1. exige varias respuestas seguidas del centro antes de empezar (conexión estable) y mide el desfase
   del reloj;
2. reautentica al operador con su cuenta corporativa y a la estación con su token;
3. envía la cola en orden de llegada, una solicitud a la vez, con su UUID y el hash de cada archivo;
4. el centro (`continuidad/servicios.recibir_solicitud`) incorpora cada una en su propia transacción.
   `UNIQUE(estacion, uuid_local)` hace que un reenvío devuelva el mismo registro. Un hash que no
   coincide se rechaza con 422 y la estación conserva su copia. Un folio que ya existe en el centro
   abre CONFLICTO y nunca sobrescribe una entrega;
5. solo con el acuse verificado (UUID y hashes) la estación marca la solicitud como conciliada; la
   copia local se purga 24 horas después. Lo no conciliado nunca se borra: a las 72 horas se escala.

Si la red se corta a mitad, lo que no tuvo acuse queda pendiente y se reenvía con el mismo UUID.
Retomar una solicitud exige una decisión nueva con la regla vigente y repetir PDI y aduanas
(`CP35AgenciaSinRedHorasTests` simula cinco horas sin red con una revocación en el medio).

### Limitaciones conocidas del Sprint 2

- La estación es de línea de comandos y guarda su clave en un archivo de su carpeta; en producción
  sería una aplicación de escritorio con la clave en el almacén seguro de Windows.
- La subida de adjuntos reenvía el archivo completo si se corta (no por partes). Con el límite de
  10 MB por archivo es suficiente para el piloto.
- Los minutos de "conexión estable" y el tamaño de los lotes son parámetros por acordar con TI; en el
  código se exigen 3 respuestas seguidas, cada 2 segundos.
- El aviso de revocación se consulta cada 10 segundos; la garantía real es el bloqueo en el servidor.

## Sprint 3

### 15. La imputación es un hecho adicional, no una edición (HU-08, CAL-01)

`control/servicios.py`. Imputar crea un registro `Imputacion` ligado a la entrega; la decisión y la
entrega quedan intactas, como evidencia de lo que pasó. `UNIQUE(entrega)` impide imputar dos veces.
La imputación es **lógica**: el BL físico se invalida en el sistema externo (MSC Link) y aquí solo se
registra la referencia y la constancia; una restricción CHECK impide marcar la gestión como
confirmada sin ambas.

### 16. Segregación por identidad, no por perfil (RF12, CP-15)

`puede_imputar` compara la **persona** que entregó con la que imputa. Un usuario con perfil de
Ventanilla y de Control posterior a la vez tampoco puede imputar su propia entrega.

### 17. Un año calendario, con el límite incluido (CP-16)

`fecha_limite` suma un año a la fecha de entrega en hora de Chile (el 29 de febrero vence el 28). Se
permite imputar hasta el último minuto de ese día. No se usa "365 días", que falla en años bisiestos.

### 18. La API solo informa (RF13)

`GET /api/v1/clientes/{sap}/exencion` crea una decisión de canal API en estado INFORMATIVA. Una
restricción de la base exige un solo emisor por decisión (persona en ventanilla o sistema por API) y
la confirmación de entrega rechaza cualquier decisión que no sea de ventanilla. Nunca devuelve datos
de representantes. Si la base falla, responde 503 con Retry-After: jamás un VIP falso.

### 19. Credenciales: prefijo público y verificador del secreto (RNF13)

La clave es `msc02_<prefijo>.<secreto>`. Se guarda el prefijo (sirve para identificarla en registros)
y el SHA-256 del secreto; el secreto se muestra una sola vez. Como el secreto es aleatorio de 256 bits,
un SHA-256 es suficiente (no es una contraseña humana que necesite un hash lento). Rotar emite una
nueva y deja la anterior viva como máximo 24 horas; revocar es inmediato y no afecta a otros sistemas.

### 20. Límite de tasa con ventana móvil y bloqueo de fila (RNF12, CP-18)

`reservar_cupo` bloquea la fila del consumidor, cuenta las peticiones de los últimos 60 segundos y, si
llegó al límite, responde 429 con los segundos que faltan para que la más antigua salga de la ventana.
El bloqueo evita que 20 peticiones simultáneas pasen todas: la prueba en paralelo con límite 10 deja
exactamente 10 aceptadas y 10 rechazadas. Cada consumidor tiene su propio cupo.

### 21. Las métricas cuentan cada hecho en su fecha (RF14, CP-26)

Entregas por `entregada_en`, rechazos por `registrado_en`, imputaciones por `creada_en`, en hora de
Chile. Una imputación de hoy sobre una entrega de ayer suma hoy y no borra la de ayer. Las consultas
se cuentan aparte porque consultar no es entregar. Si la base falla, la pantalla dice "información no
disponible" en vez de dibujar ceros falsos. El gráfico se dibuja en el servidor (SVG, sin librerías)
con colores validados para daltonismo y una tabla equivalente.

### 22. Restaurar es verificar, no solo arrancar (RNF07, CP-24)

`manage.py respaldo crear` guarda una copia consistente de la base (API de respaldo de SQLite o
`pg_dump`) y de los documentos, con un manifiesto de hashes y conteos. `restaurar` trabaja en una
carpeta aislada y comprueba: hash de cada archivo, `integrity_check` y relaciones huérfanas, conteos
por tabla y que cada evidencia registrada coincida con su archivo. Mide el tiempo (RTO observado) y
la antigüedad de los datos (RPO). Un documento alterado hace fallar la restauración.

**Sobre el RPO de 15 minutos:** con copias puntuales, el RPO es la antigüedad de la última copia. Para
cumplir 15 minutos en producción se necesita recuperación continua (PITR) del PostgreSQL administrado;
el comando sirve para el ensayo y el procedimiento, y la configuración se valida con TI.

### 23. Rendimiento medido, no supuesto (RNF04, CP-27)

`medir_rendimiento` crea 2.500 liberaciones sintéticas dentro de una transacción que se revierte, con
un cambio de regla a mitad de la medición, y reporta p50 y p95. En el equipo de desarrollo: ventanilla
p95 ≈ 3 ms (objetivo < 2 s) y API p95 ≈ 8 ms (objetivo < 300 ms). Es una medición local: en producción
se repite en un ambiente equivalente, porque la red y el servidor cambian los números.

### 24. Diseño visual tomado del prototipo de interfaz

Se adoptó el diseño del prototipo del grupo (paleta naval #001A2C / #002B49 / #003A66, azul
#0A58CA, dorado #D4AF37, tipografía del sistema, pestañas con código UI y sprint, tarjetas
blancas con borde suave). Solo se tomó lo visual: el prototipo no tenía lógica y no se fusionó
su código. Se mantuvieron los cuatro perfiles de MSC-01 (sin un quinto perfil de supervisor),
los datos ficticios y la paleta validada del gráfico de UI-07, que no se reemplaza por la de marca.
Las pestañas se muestran según el perfil; ocultar una pestaña no es el control de acceso, que
sigue en el servidor (`perfil_requerido`).

### 25. Montaje en servidor: Nginx, Gunicorn, PostgreSQL y temporizadores (RNF06, RNF07, S-04)

El sistema se monta en el servidor del curso (Debian 12, 10.52.0.10). El HTTPS lo termina el proxy
del docente y llega al puerto 80, donde Nginx es la única entrada y le indica a Django que la visita
fue HTTPS; Gunicorn atiende por socket interno y PostgreSQL y MongoDB quedan solo locales. Con `DEBUG=0` se exigen cookies seguras,
sesión de 30 min sin uso y una `SECRET_KEY` propia; `cargar_demo` se niega a usar la contraseña de
demo. El respaldo corre cada 15 min (RPO) y la restauración se ensaya en una base PostgreSQL
aislada (`respaldo restaurar`), verificando hashes, claves foráneas, conteos y evidencias; la copia
va por SSH a la 10.52.0.11 (la carpeta compartida `/srv/datos` no admite escritura) y el ensayo de CP-24 se hace en otra máquina (10.52.0.11). Un
temporizador revisa cada 5 min seis umbrales (salud, tiempo de respuesta, antigüedad del respaldo,
disco, memoria y certificado). La salud responde 503 si la base no contesta. Archivos en `deploy/`;
pasos en `docs/MONTAJE_SERVIDOR.md`.

### 26. MongoDB según el §9: esquema validado, solo inserción y cadena de hashes (RF15, RNF03, CP-13)

La auditoría se publica en `eventos_auditoria` con la estructura del §9 (`_id`, `schema_version`,
`tipo`, `ocurrido_en`, `actor`, `correlacion`, `detalle`, `integridad`). `preparar_mongo` crea la
validación de esquema, los índices de Q-01 y Q-02, un índice único por agregado y secuencia, el
índice de retención (6 años, propuesta a validar con el cliente) y dos cuentas: `msc02_publicador`
(insertar y leer) y `msc02_lector` (leer). El publicador ya no hace upsert: inserta, y un
reintento choca con la clave única. Cada documento guarda el hash SHA-256 de su contenido
canónico, el hash del anterior del mismo agregado y su secuencia; `verificar_auditoria` recalcula
la cadena y la compara con el outbox de SQL. Como el contenido se deriva solo del outbox, MongoDB
se reconstruye idéntico con `publicar_outbox --todos`. La vigilancia alerta si un evento lleva más
de 5 minutos sin publicarse. Limitación: el actor no guarda el perfil efectivo del momento,
porque el outbox registra solo el subject.

### 27. Alta individual de clientes (mejora detectada al probar, RF16)

El diseño de la EVA 2 cargaba el maestro solo por importación (UI-01). Al usar el sistema se vio
que, para un cliente suelto, armar un Excel de una fila es engorroso. Se agregó "Nuevo cliente"
(`/clientes/nuevo/`, solo Documentación) con las mismas reglas que la importación: RUT con dígito
verificador válido, código SAP único y sin espacios (se guarda como texto, con ceros iniciales) y
nombre obligatorio. No marca exenciones: la condición VIP sigue entrando solo como regla con
respaldo de Finanzas. Se registra el evento CLIENTE_CREADO en la misma transacción. Si dos
personas crean el mismo SAP a la vez, la restricción única de la base impide el duplicado. Si el
RUT ya tenía otro código SAP, se crea igual (un cliente puede tener varios) pero se avisa.

### 28. Límite de intentos de ingreso (RNF01)

Cinco fallos seguidos con el mismo usuario lo bloquean 15 minutos, en la pantalla de ingreso y en la
sincronización de la estación (HTTP Basic, responde 429). Se cuenta por **usuario** y no por IP:
detrás del proxy HTTPS del curso todos llegan con la misma IP, y bloquear por IP dejaría fuera a toda
la sala. El contador vive en la base (`IntentoIngreso`) para que lo compartan los tres procesos de
Gunicorn, y se actualiza con `SELECT ... FOR UPDATE` para que dos intentos simultáneos no se pisen.
Un ingreso correcto lo borra. Los usuarios de demostración conservan una contraseña común a propósito:
sirven para probar cada rol; con usuarios reales cada uno tendría la suya en MSC-01.

### 29. Datos semilla que alcanzan para el plan de pruebas

Los casos del plan de pruebas deben poder ejecutarse con los datos semilla, sin preparación
adicional. Hasta ahora `cargar_demo` dejaba usuarios y archivos, y había que importar
clientes y crear una regla antes de atender. Se agregó `cargar_escenario` (lo llama `cargar_demo`):
4 clientes con códigos `02000xx`, una regla activa, una solo de exportación, un borrador sin respaldo,
bookings y una entrega para Control posterior. Se crea con los servicios de siempre, así que pasa por
las mismas validaciones y queda auditado. Los códigos son distintos de los de `clientes_demo.xlsx`
para que CP-01 siga mostrando 8 clientes nuevos. Es repetible y no toca usuarios, token de la
estación ni claves de API, por eso se puede ejecutar en un servidor ya montado.

### Limitaciones conocidas del Sprint 3

- La administración de credenciales y perfiles es por comando (simula el procedimiento de TI); no hay
  pantalla para crearlas, a propósito: MSC-02 no administra identidades.
- La restauración verificada (CP-24) se ensayó en la máquina 10.52.0.11 del curso; en producción el
  RPO de 15 minutos debería darlo la recuperación continua (PITR) del servicio administrado, a
  validar con TI.
- El límite de tasa usa la base de datos para contar; con varios servidores en producción conviene
  moverlo al API Gateway corporativo o a una caché compartida.
