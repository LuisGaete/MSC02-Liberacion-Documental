# MSC-02 · Gestión de liberación documental

Proyecto Integrado TIHV43 · P14-C2 · G02 · CRL Integra
Luis Gaete Jara · Rodrigo Pérez Jopia · Cristian Lobos Fuentes

Sistema que reemplaza el Excel compartido de exenciones de pago por una fuente oficial, con reglas
versionadas, respaldo de Finanzas, decisiones trazables y auditoría. Diseño: Informe EVA 2 (v2.1).

## Estado: Sprints 1, 2 y 3 construidos (alcance completo del EVA 2)

### Sprint 1 (16 al 29 de noviembre de 2026)

| Historia | Qué hace | Pantalla | Pruebas |
| --- | --- | --- | --- |
| HU-11 · RF16 | Importa clientes desde Excel (nombre, RUT, SAP); informa filas rechazadas; no crea reglas VIP | UI-01 | CP-01 |
| Mejora EVA 3 · RF16 | Alta individual de un cliente con las mismas validaciones que la importación; auditada | UI-01 · Nuevo cliente | AltaIndividualTests |
| HU-01 · RF01 | Crea una regla de exención para el cliente que reserva, con alcance, motivo y vigencia | UI-02 | CP-02 |
| HU-02 · RF02 | No activa una regla sin solicitante y respaldo de Finanzas | UI-02 | CP-03 |
| HU-03 · RF03 | Cada cambio crea una versión nueva; dos analistas a la vez → el segundo recibe conflicto | UI-02 | CP-04 |
| RF04 | La regla exime solo dentro de su vigencia (incluye el inicio, excluye el término) | Verificar vigencia | CP-05 |
| RF15 | Auditoría de solo inserción, escrita en la misma transacción que el hecho (outbox) | Auditoría | pruebas de auditoría |
| RNF01 | Cuatro perfiles de MSC-01 (simulador), verificados en el servidor | todas | pruebas de permisos |

### Sprint 2 (30 de noviembre al 13 de diciembre de 2026)

| Historia | Qué hace | Pantalla | Pruebas |
| --- | --- | --- | --- |
| HU-04 · RF05 | Busca por booking, SAP, RUT o nombre; nombre ambiguo exige elegir; booking nuevo se asocia sin asumir exención | UI-03 | CP-06 |
| HU-05 · RF06 | Decisión con número único `DEC-AAAA-NNNNNNNN` que copia la versión aplicada; ventana de 30 minutos sin superar el término de la regla | UI-03 / UI-04 | CP-07 |
| HU-06 · RF07–RF09 | Preparación guardada en el servidor; entrega solo con cédula, poder, PDI sin observación, aduanas sin hallazgo y folio | UI-04 | CP-08, CP-09 |
| Anexo A | Doble clic o reenvío → misma entrega (idempotencia); folio repetido bloqueado y alertado | UI-04 | CP-10, CP-32 |
| HU-07 · RF10 | Rechazo con motivo tipificado; después no se puede entregar | UI-05 | CP-11 |
| Anexo A | Aviso de atención en curso cuando otra ventanilla abrió el mismo booking | UI-04 | CP-30 |
| Anexo A | **Dos ventanillas a la vez**: bloqueo de la decisión + UNIQUE; una sola entrega | — | CP-31 (hilos en paralelo, PostgreSQL) |
| Anexo C | **Revocación en el minuto 12**: la decisión queda superada, aviso en pantalla, entrega bloqueada en el servidor | UI-04 | CP-36 |
| HU-12 · RF17 | **Estación local** sin red: recibo pendiente, cola cifrada; sincroniza sin duplicar al volver | UI-08 + `estacion/` | CP-21, CP-22, CP-23, CP-35 |

### Sprint 3 (14 al 27 de diciembre de 2026)

| Historia | Qué hace | Pantalla / comando | Pruebas |
| --- | --- | --- | --- |
| HU-08 · RF11 | Control posterior imputa una entrega con motivo, dentro de un año calendario (límite incluido); la decisión y la entrega originales se conservan | UI-06 | CP-14, CP-16 |
| HU-08 · RF12 | Quien registró la entrega no puede imputarla, aunque tenga ambos perfiles | UI-06 | CP-15 |
| CAL-01 · C-06 | La imputación es lógica; la invalidación del BL en el sistema externo se registra aparte con referencia y constancia | UI-06 | CP-14 |
| HU-09 · RF13 · RNF10 | API `GET /api/v1/clientes/{sap}/exencion`: 200, 400, 401, 404, 405 y 503; decisión informativa que no sirve para entregar; contrato OpenAPI | `/api/v1/openapi.yaml` | CP-17 |
| RNF12 · CAL-02 | 60 consultas por ventana móvil de 60 s por consumidor; la 61 recibe 429 con Retry-After, sin afectar a otros | — | CP-18 (también en paralelo, PostgreSQL) |
| RNF13 · CAL-03 | Credencial por sistema; se guarda solo prefijo y verificador; rotación con 24 h de solapamiento y revocación inmediata | `manage.py credencial_api` | CP-19 |
| HU-10 · RF14 | Seguimiento diario: entregas, rechazos e imputaciones en su fecha real; consultas aparte; por empresa y bloque horario; 14 días | UI-07 | CP-26 |
| C-04 · CAL-06 | TI asigna o retira perfiles con ticket y ejecutor; rige en la siguiente petición | `manage.py perfil` | CP-20 |
| RNF07 | Respaldo con manifiesto de hashes; restauración aislada que verifica archivos, relaciones, conteos y evidencias, y mide RTO/RPO | `manage.py respaldo` | CP-24 |
| RNF04 | Medición de p95 con 2.500 liberaciones sintéticas (no deja datos) | `manage.py medir_rendimiento` | CP-27 |
| S-01, S-02, S-04 | URL directa denegada, CSRF obligatorio, texto con HTML se muestra como texto | — | CP-12 |

---

## Instalación en Windows (sin Docker)

Requisito: **Python 3.12 o superior**. Si no lo tiene, descárguelo de python.org y, al instalar,
marque la casilla **"Add python.exe to PATH"**.

Abra **PowerShell** en la carpeta `codigo` del proyecto (en el Explorador: clic derecho dentro de la
carpeta → "Abrir en Terminal") y ejecute:

```powershell
# 1. Crear y activar un entorno virtual (solo la primera vez)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependencias
pip install -r requirements.txt

# 3. Crear la base de datos y cargar datos ficticios de demo
python manage.py migrate
python manage.py cargar_demo

# 4. Levantar el sistema
python manage.py runserver
```

Abra **http://127.0.0.1:8000** en el navegador.

> Si PowerShell bloquea `Activate.ps1`, ejecute una vez
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` y repita el paso 1.
> Las veces siguientes basta con: `.\.venv\Scripts\Activate.ps1` y `python manage.py runserver`.

### Usuarios de demo (contraseña de todos: `msc02demo`)

| Usuario | Perfil | Para qué |
| --- | --- | --- |
| `doc.ana` | Documentación | Importar clientes, crear y versionar reglas |
| `doc.bruno` | Documentación | Segundo analista para mostrar el conflicto de CP-04 |
| `vent.carla` | Ventanilla | Atender: consultar, preparar, confirmar o rechazar |
| `vent.pedro` | Ventanilla | Segunda ventanilla para mostrar el aviso de atención en curso y el folio repetido |
| `cons.diego` | Consulta | Solo lectura de reglas, clientes y auditoría |
| `fin.elena` | Control posterior (Finanzas) | Revisar entregas, ver cédula y poder, imputar |
| `ti.admin` | TI (sitio técnico `/ti/`) | Simula a IT Support: asigna o retira perfiles en el simulador de MSC-01; la auditoría ahí es de solo lectura |

`cargar_demo` también deja en `datos_demo/`:
- `clientes_demo.xlsx`: 10 filas, una con RUT inválido y otra sin SAP (CP-01),
- `respaldo_finanzas_demo.pdf`: respaldo ficticio para activar reglas,
- `ejecutable_renombrado.pdf`: archivo falso que el sistema debe rechazar,
- `token_estacion_demo.txt`: credencial de la estación de contingencia `agencia-valpo-01`,
- `claves_api_demo.txt`: claves de API de demo para Container Control System, MSC 360 y MSC Go.

### Escenario de prueba (datos semilla)

`cargar_demo` termina llamando a `cargar_escenario`, que deja el sistema listo para ejecutar los casos
del plan **sin preparación adicional**. Usa los mismos servicios que las pantallas, así que todo pasa
por las validaciones y queda en la auditoría:

| Dato | Para qué caso |
| --- | --- |
| Cliente `0200001` Exportadora Los Andes Sur SpA, regla **activa** (ambas operaciones, un año) | Ventanilla con exención (CP-06 a CP-10), API con `vip: true` |
| Cliente `0200002` Agroexportadora Limarí Ltda., regla en **borrador sin respaldo** | Una regla sin respaldo no rige (CP-03) |
| Cliente `0200003` Comercial Bío Bío S.A., **sin regla** | Ventanilla sin exención, API con `vip: false` |
| Cliente `0200004` Frutas del Elqui SpA, regla **solo exportación** | El alcance se respeta (importación: sin exención) |
| Bookings `BK-SEM-0001` a `BK-SEM-0004` | Buscar por booking en ventanilla |
| Entrega `BL-SEM-0001`, registrada por `vent.pedro` | Control posterior: `fin.elena` la revisa e imputa; métricas del día con datos |

Los clientes del escenario usan códigos `02000xx`, distintos de los de `clientes_demo.xlsx`: la
importación de CP-01 sigue mostrando 8 clientes nuevos. `cargar_escenario` se puede repetir sin
duplicar, y en un servidor ya montado se ejecuta solo (no cambia usuarios, token de estación ni claves
de API). Para una base sin escenario: `cargar_demo --sin-escenario`.

## Pruebas automatizadas

```powershell
python manage.py test
```

Resultado esperado: **145 pruebas, OK (9 omitidas)**. Las omitidas son las pruebas con hilos en
paralelo (CP-04, CP-18 y CP-31), que necesitan PostgreSQL (SQLite no ejecuta escrituras en paralelo),
y las que necesitan un MongoDB real.

### Con PostgreSQL (opcional, recomendado para la EVA 3)

1. Instale PostgreSQL para Windows (postgresql.org) y cree la base y el usuario:
   `CREATE ROLE msc02 LOGIN PASSWORD 'msc02' CREATEDB;` y `CREATE DATABASE msc02 OWNER msc02;`
2. `pip install -r requirements-postgres.txt`
3. Copie `.env.example` como `.env` y cambie `DB_ENGINE=postgres` (y la contraseña).
4. `python manage.py migrate`, `python manage.py cargar_demo`, `python manage.py test`
   → **145 pruebas, OK (4 omitidas: la verificación automática de CP-24, que se ejecuta sobre SQLite, y
   las que necesitan un MongoDB real)**.

### Auditoría en MongoDB (opcional)

`pip install -r requirements-mongo.txt`, defina `MONGO_URI` en `.env` y ejecute
`python manage.py publicar_outbox` (o `--cada 60` para repetir cada minuto). Sin MongoDB, la
auditoría se consulta igual desde la pantalla **Auditoría** (tabla outbox en SQL).

---

## Comandos de TI y de verificación

```powershell
# API: consumidores y credenciales (la clave completa se muestra una sola vez)
python manage.py credencial_api listar
python manage.py credencial_api rotar "Container Control System" --ticket TI-1300
python manage.py credencial_api revocar <prefijo> --motivo "Rotación completada" --ticket TI-1301

# Probar la API (PowerShell); use una clave de datos_demo\claves_api_demo.txt
curl.exe -H "X-API-Key: msc02_xxxxxxxx.yyyy" http://127.0.0.1:8000/api/v1/clientes/0100001/exencion

# Perfiles: procedimiento por ticket (simulador de MSC-01)
python manage.py perfil vent.carla --retirar VENTANILLA --ticket TI-2210 --ejecutor ti.admin

# Respaldo y restauración verificada en una carpeta aislada (CP-24)
python manage.py respaldo crear
python manage.py respaldo restaurar respaldos\<carpeta> --destino restauracion_prueba

# Rendimiento con 2.500 liberaciones sintéticas (CP-27)
python manage.py medir_rendimiento
```

## Estación de recepción local (contingencia, UI-08)

Programa aparte para el PC de la agencia cuando no hay conexión con el centro. **No decide
exenciones ni autoriza entregas**: recibe la solicitud y los documentos cifrados y entrega un recibo
"pendiente de validación". Al volver la red, sincroniza sin duplicar.

Con el sistema central corriendo (`python manage.py runserver`), abra **otra** ventana de PowerShell:

```powershell
cd estacion
..\.venv\Scripts\Activate.ps1
python estacion.py configurar --url http://127.0.0.1:8000 --estacion agencia-valpo-01 --token (Get-Content ..\datos_demo\token_estacion_demo.txt)
python estacion.py inscribir-operador carla
python estacion.py abrir-turno carla
python estacion.py catalogo --usuario vent.carla --clave msc02demo

# Simule la caída: detenga el servidor central (Ctrl+C en su ventana) y reciba una solicitud
python estacion.py recibir --sap 0100001 --booking BK-7781 --operacion EXPORTACION --representante "Juan Pérez" --rut-representante 12.345.678-5 --identificacion ..\datos_demo\respaldo_finanzas_demo.pdf --poder ..\datos_demo\respaldo_finanzas_demo.pdf
python estacion.py sincronizar --usuario vent.carla --clave msc02demo   # falla: no hay conexión estable

# Vuelva a levantar el servidor central y sincronice (dos veces: la segunda no duplica nada)
python estacion.py sincronizar --usuario vent.carla --clave msc02demo
python estacion.py sincronizar --usuario vent.carla --clave msc02demo
python estacion.py estado
python estacion.py purgar --inmediato
```

En el sistema central, la solicitud aparece en **Contingencia**. Ventanilla la retoma con
"Retomar atención": se toma una decisión nueva con la regla vigente y se repiten PDI y aduanas.

---

## Montaje en el servidor del curso

El sistema está publicado en **https://crl-integra.alumnos.itlopez.com** (Debian 12, 10.52.0.10;
el HTTPS lo pone el proxy del docente). Pasos completos en `docs/MONTAJE_SERVIDOR.md`. Archivos:

| Archivo | Para qué |
|---|---|
| `requirements-produccion.txt` | Dependencias del servidor (PostgreSQL + Gunicorn) |
| `deploy/env.produccion.example` | Plantilla del `.env` con `DEBUG=0`, dominio y base |
| `deploy/systemd/msc02.service` | Gunicorn como servicio (socket interno) |
| `deploy/nginx/msc02.conf` | Nginx en el puerto 80 detrás del HTTPS del curso: CSS y límite de 12 MB por subida |
| `deploy/respaldo.sh` + `msc02-respaldo.timer` | Respaldo cada 15 min (retención 48 h y diarios 14 días), con copia por SSH a la 10.52.0.11 para ensayar la restauración |
| `deploy/vigilar.sh` + `msc02-vigilancia.timer` | Siete umbrales revisados cada 5 min (incluye la cola de auditoría) |
| `deploy/mongo/mongod.conf` | MongoDB solo local, con usuario y clave, 0,5 GB de caché |
| `deploy/systemd/msc02-outbox.service` | Publica la auditoría en MongoDB cada 30 s |

Comandos de MongoDB (EVA 2, §9): `preparar_mongo` (colección, validación, índices, cuentas),
`publicar_outbox` (`--estado`, `--todos` para reconstruir) y `verificar_auditoria` (cadena de hashes).
Las pruebas contra un MongoDB real se activan con `MONGO_URI_PRUEBAS=mongodb://localhost:27017`.

En el servidor, `cargar_demo` exige `--clave` con una contraseña propia, y la restauración se
ensaya en una base aparte: `python manage.py respaldo restaurar <carpeta> --destino <carpeta-aislada>`.

## Estructura (monolito modular, EVA 2 sección 5)

```
config/        configuración (SQLite por defecto, PostgreSQL por .env)
identidad/     simulador del contrato de MSC-01: perfiles y referencia de usuario
auditoria/     outbox de auditoría (solo inserción) y publicador a MongoDB
evidencias/    almacenamiento privado de respaldos: tipo real, 10 MB, SHA-256
clientes/      maestro de clientes e importación desde Excel (UI-01)
reglas/        reglas de exención y versiones (UI-02)
atencion/      consulta, decisión estable, preparación, entrega y rechazo (UI-03 a UI-05)
continuidad/   incorporación central de solicitudes de contingencia y conflictos (UI-08)
control/       control posterior e imputación (UI-06)
integracion/   API por código SAP, credenciales técnicas y límite de tasa
metricas/      seguimiento diario (UI-07) y medición de rendimiento
estacion/      programa de la estación local (independiente de Django)
templates/     pantallas
```

Cada módulo separa **modelos** (datos y restricciones de la base), **servicios** (reglas de negocio,
transacciones y auditoría) y **vistas** (pantallas y permisos). Las reglas de negocio viven en los
servicios, así la pantalla y la futura API usan el mismo código.

## Lo que es simulado en este incremento (y qué lo reemplaza en producción)

| Aquí | En producción |
| --- | --- |
| Usuarios y grupos de Django como MSC-01 | Contrato de identidad de MSC-01; perfiles por ticket a IT Support |
| Carpeta `almacen_privado/` | Azure Blob privado con cifrado y antivirus corporativo |
| SQLite (demo) | PostgreSQL administrado en Azure |
| Outbox consultado en SQL | Publicación continua a MongoDB |
| Estación local por línea de comandos; clave en un archivo | Aplicación de escritorio; clave en el almacén seguro de Windows (DPAPI) |
| Claves de API entregadas por consola | Bóveda corporativa de cada sistema consumidor |
| Respaldo por comando (copia puntual) | Respaldo del servicio administrado con recuperación continua (PITR) para RPO de 15 min |
| HTTP local | HTTPS obligatorio |

Documentos de apoyo: `docs/DECISIONES.md` (por qué se construyó así, para la defensa) y
`docs/DEMO_SPRINT1.md`, `docs/DEMO_SPRINT2.md` y `docs/DEMO_SPRINT3.md` (guiones de las revisiones) y
`docs/openapi.yaml` (contrato de la API).
