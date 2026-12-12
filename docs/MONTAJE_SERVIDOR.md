# Montaje de MSC-02 en el servidor del curso

Guía para dejar MSC-02 funcionando en los servidores entregados por el docente para la EVA 3.
Responsable: Luis Gaete. Lunes: servidor principal en línea. Martes: respaldos, restauración y
vigilancia. Miércoles: pruebas. Jueves: presentación.

| Máquina | Uso | Sistema |
|---|---|---|
| 10.52.0.10 | Servidor principal: Nginx, Gunicorn + Django, PostgreSQL, MongoDB | Debian 12 |
| 10.52.0.11 | Ensayo de restauración (CP-24) | Debian 12 |
| `/srv/datos` | Carpeta compartida del grupo (5 GB). No se usa: no admite escritura (ver parte 9) | — |

Sitio: **https://crl-integra.alumnos.itlopez.com**. El HTTPS lo pone el proxy del docente y llega
al puerto 80 de la 10.52.0.10; por eso aquí no se instala certificado. Se entra a las máquinas por
Guacamole (https://aula.alumnos.itlopez.com), conexión SSH, como `root`.

> Las claves de Guacamole, de `root` y del `.env` nunca van al repositorio (es público), al informe
> ni a la presentación. En los comandos, todo lo que está entre `< >` se reemplaza.

## Prerrequisitos

- Una máquina **Debian 12** (o Ubuntu 22.04/24.04) con acceso `root`, salida a internet para `apt`,
  `pip` y GitHub, y al menos 2 GB de RAM y 5 GB libres.
- Para MongoDB 8: procesador con **AVX** (Parte 1 lo comprueba). Sin AVX, el sistema funciona igual
  y la auditoría queda en PostgreSQL.
- Un nombre de dominio que apunte al puerto 80 de la máquina (en el curso lo da el proxy HTTPS del
  docente). Sin dominio, usar la IP en `ALLOWED_HOSTS` y `CSRF_TRUSTED_ORIGINS` con `http://`.
- Para el ensayo de restauración: una segunda máquina igual (Parte 10). Es opcional para levantar el
  sistema.

**Secretos.** Se generan en el propio servidor y se guardan solo en `/opt/msc02/.env` (permiso
`600`, dueño `msc02`). Nunca se escriben en el repositorio, el informe ni la presentación. Son cinco:
clave de la base (`DB_PASSWORD`), `SECRET_KEY`, clave del administrador de MongoDB, clave del
publicador y clave del lector. Para generar cada una:
`python3 -c "import secrets; print(secrets.token_urlsafe(24))"` (en MongoDB usar solo letras, números
y guiones).

---

## Lunes · Parte 1 · Preparar el servidor principal (10.52.0.10)

```bash
passwd                                   # cambiar la clave de root entregada por correo
apt update && apt upgrade -y
apt install -y sudo git curl gnupg rsync python3-venv python3-pip postgresql nginx
timedatectl set-timezone America/Santiago
grep -c avx /proc/cpuinfo                # MongoDB 8 exige AVX: debe dar un número mayor que 0
```

Si `grep -c avx` da **0**, MongoDB 8 no corre en esta máquina: se sigue sin él (la auditoría queda en
el outbox de PostgreSQL) y se avisa al equipo para decidir con el docente.

## Lunes · Parte 2 · PostgreSQL

```bash
sudo -u postgres psql -c "CREATE ROLE msc02 LOGIN PASSWORD '<clave-base>' CREATEDB;"
sudo -u postgres psql -c "CREATE DATABASE msc02 OWNER msc02;"
```

`CREATEDB` permite el ensayo de restauración en una base aparte, sin tocar la que está en uso.

**Comprobar que la base use UTF-8** (la auditoría guarda tildes y eñes):

```bash
sudo -u postgres psql -tAc "SHOW server_encoding;"     # debe decir UTF8
```

Si dice `SQL_ASCII` (pasa en máquinas o contenedores con idioma `C`), en una instalación **nueva y
todavía vacía** se recrea el cluster con UTF-8 y se repiten los dos comandos de arriba:

```bash
pg_dropcluster --stop 15 main
pg_createcluster 15 main --locale=C.UTF-8 --start
```

`pg_dropcluster` borra todos los datos de PostgreSQL: solo se usa antes de cargar el sistema.

## Lunes · Parte 3 · MongoDB 8.0 (solo si hay AVX)

```bash
curl -fsSL https://pgp.mongodb.com/server-8.0.asc | gpg -o /usr/share/keyrings/mongodb-server-8.0.gpg --dearmor
echo "deb [ signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] http://repo.mongodb.org/apt/debian bookworm/mongodb-org/8.0 main" > /etc/apt/sources.list.d/mongodb-org-8.0.list
apt update && apt install -y mongodb-org
systemctl enable --now mongod
mongosh --quiet --eval 'db.getSiblingDB("admin").createUser({user: "admin", pwd: "<clave-admin-mongo>", roles: ["userAdminAnyDatabase", "readWriteAnyDatabase", "dbAdminAnyDatabase"]})'
```

Claves de MongoDB: solo letras, números y guiones (van dentro de una dirección).

## Lunes · Parte 4 · El sistema, desde GitHub

```bash
useradd --system --create-home --home-dir /home/msc02 --shell /bin/bash msc02
git clone https://github.com/LuisGaete/MSC02-Liberacion-Documental.git /opt/msc02
mkdir -p /var/lib/msc02/almacen_privado /var/backups/msc02
chown -R msc02:www-data /opt/msc02 /var/lib/msc02 /var/backups/msc02
chmod 750 /var/lib/msc02 /var/backups/msc02
cd /opt/msc02
sudo -u msc02 python3 -m venv .venv
sudo -u msc02 .venv/bin/pip install -r requirements-produccion.txt
```

El código sale de `main`: el sitio muestra exactamente lo aprobado en el repositorio.

## Lunes · Parte 5 · Configuración (.env)

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # copiar el resultado
sudo -u msc02 cp deploy/env.produccion.example .env
sudo -u msc02 chmod 600 .env
sudo -u msc02 nano .env
```

Completar `SECRET_KEY`, `DB_PASSWORD` (Parte 2) y, si hay MongoDB, la clave del publicador en
`MONGO_URI`. Si no hay MongoDB, borrar la línea `MONGO_URI`. El dominio ya viene puesto.

| Variable | Valor en el servidor del curso | Qué controla |
|---|---|---|
| `DEBUG` | `0` | Producción: exige HTTPS, cookies seguras y `SECRET_KEY` propia |
| `SECRET_KEY` | la generada arriba (40 caracteres o más) | Firma de sesiones y formularios |
| `ALLOWED_HOSTS` | `crl-integra.alumnos.itlopez.com` | Dominios aceptados |
| `CSRF_TRUSTED_ORIGINS` | `https://crl-integra.alumnos.itlopez.com` | Origen aceptado para formularios |
| `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | `postgres`, `msc02`, `msc02`, clave de la Parte 2, `localhost`, `5432` | Conexión a PostgreSQL |
| `ALMACEN_PRIVADO` | `/var/lib/msc02/almacen_privado` | Carpeta de cédulas, poderes y respaldos |
| `SESION_MINUTOS` | `30` | Cierre de sesión por inactividad |
| `HSTS_SEGUNDOS` | `3600` | Tiempo que el navegador recuerda usar HTTPS |
| `MONGO_URI`, `MONGO_DB`, `MONGO_RETENCION_DIAS` | cuenta `msc02_publicador`, `msc02_auditoria`, `2190` | Auditoría en MongoDB (opcional) |

## Lunes · Parte 6 · Base de datos, datos de demostración y MongoDB

```bash
sudo -u msc02 .venv/bin/python manage.py migrate
sudo -u msc02 .venv/bin/python manage.py collectstatic --noinput
sudo -u msc02 .venv/bin/python manage.py cargar_demo --clave '<clave-demo-propia>'
# (cargar_demo ya incluye el escenario de prueba. En un servidor que ya tiene datos, se carga
#  sin tocar usuarios, token ni claves: sudo -u msc02 .venv/bin/python manage.py cargar_escenario)
# Solo si hay MongoDB:
cp deploy/mongo/mongod.conf /etc/mongod.conf && systemctl restart mongod
sudo -u msc02 .venv/bin/python manage.py preparar_mongo --uri-admin "mongodb://admin:<clave-admin-mongo>@localhost:27017/?authSource=admin" --clave-publicador <clave-publicador> --clave-lector <clave-lector>
```

## Lunes · Parte 7 · Gunicorn, publicador de auditoría y Nginx

```bash
cp deploy/systemd/msc02.service deploy/systemd/msc02-outbox.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now msc02
systemctl enable --now msc02-outbox        # solo si hay MongoDB
cp deploy/nginx/msc02.conf /etc/nginx/sites-available/msc02
ln -sf /etc/nginx/sites-available/msc02 /etc/nginx/sites-enabled/msc02
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
curl -H "Host: crl-integra.alumnos.itlopez.com" http://127.0.0.1/continuidad/api/salud/
```

La última línea debe responder `{"ok": true, ...}`. Abrir **https://crl-integra.alumnos.itlopez.com**
e ingresar con `vent.carla` y la clave de demostración de la Parte 6.

### Verificación posterior al despliegue

| # | Comprobación | Resultado esperado |
|---|---|---|
| 1 | `systemctl is-active msc02 nginx postgresql` (y `mongod msc02-outbox` si hay MongoDB) | `active` en cada uno |
| 2 | `curl -s -H "Host: crl-integra.alumnos.itlopez.com" http://127.0.0.1/continuidad/api/salud/` | `{"ok": true, ...}` |
| 3 | Ingresar con `doc.ana`, `vent.carla`, `cons.diego` y `fin.elena` | Cada uno ve solo las pestañas de su perfil |
| 4 | Como `vent.carla`: buscar `0200001`, booking `BK-SEM-0002`, Exportación, Consultar | "Liberado: exento de pago" (escenario de prueba) |
| 5 | Como `fin.elena`: Control posterior | Aparece la entrega `BL-SEM-0001` |
| 6 | `systemctl restart msc02` y volver a abrir la decisión del paso 4 | Sigue ahí: los datos persisten al reiniciar |
| 7 | `sudo -u msc02 .venv/bin/python manage.py publicar_outbox --estado` | `"pendientes": 0` al cabo de 30 s (si hay MongoDB) |
| 8 | `sudo -u msc02 .venv/bin/python manage.py test` | 145 pruebas OK |

Si algo no da lo esperado, ver **Problemas frecuentes** al final.

---

## Martes · Parte 8 · Actualizar a la versión final

Cuando los pull requests del día 7 estén unidos en `main`:

```bash
cd /opt/msc02
sudo -u msc02 git pull
sudo -u msc02 .venv/bin/pip install -r requirements-produccion.txt
sudo -u msc02 .venv/bin/python manage.py migrate
sudo -u msc02 .venv/bin/python manage.py collectstatic --noinput
systemctl restart msc02 msc02-outbox
```

Este bloque sirve cada vez que haya cambios en `main`.

## Martes · Parte 9 · Respaldos cada 15 minutos

En la 10.52.0.10:

```bash
cd /opt/msc02
cp deploy/systemd/msc02-respaldo.* /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now msc02-respaldo.timer
systemctl start msc02-respaldo.service
ls /var/backups/msc02/frecuentes
# Clave SSH del usuario msc02 para enviar la copia a la 10.52.0.11 (parte 10)
sudo -u msc02 bash -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_ed25519 -C msc02-respaldo'
cat /home/msc02/.ssh/id_ed25519.pub
```

Cada 15 minutos se respaldan la base y los documentos con su manifiesto de hashes (RPO 15 min,
RNF07). La copia fuera del servidor va a la 10.52.0.11 por SSH (parte 10).

**Por qué no `/srv/datos`:** la carpeta compartida pertenece a `nobody` y no admite escritura, ni
siquiera como `root` (`mkdir: Permission denied`). Eso se configura del lado del docente. Enviar la
copia por SSH a la otra máquina cumple lo mismo para CP-24: restaurar en otra máquina, a partir de
la copia, sin tocar el servidor principal.

## Martes · Parte 10 · Máquina de restauración (10.52.0.11) y ensayo CP-24

En Guacamole, conexión **CRL · Ubuntu respaldos 10.52.0.11**, como `root`:

```bash
apt update && apt install -y sudo git rsync python3-venv python3-pip postgresql
timedatectl set-timezone America/Santiago
sudo -u postgres psql -c "CREATE ROLE msc02 LOGIN PASSWORD '<clave-base-restauracion>' CREATEDB;"
sudo -u postgres psql -c "CREATE DATABASE msc02 OWNER msc02;"
useradd --system --create-home --home-dir /home/msc02 --shell /bin/bash msc02
mkdir -p /var/backups/msc02_copia && chown msc02:msc02 /var/backups/msc02_copia
# Autorizar la clave pública de la parte 9 (una sola línea, copiada tal cual):
sudo -u msc02 bash -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo "<clave-publica-de-la-parte-9>" >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys'
git clone https://github.com/LuisGaete/MSC02-Liberacion-Documental.git /opt/msc02
mkdir -p /var/lib/msc02/almacen_privado
chown -R msc02:www-data /opt/msc02 /var/lib/msc02
cd /opt/msc02
sudo -u msc02 python3 -m venv .venv
sudo -u msc02 .venv/bin/pip install -r requirements-produccion.txt
sudo -u msc02 cp deploy/env.produccion.example .env && sudo -u msc02 nano .env
```

En este `.env` basta una `SECRET_KEY` propia y `DB_PASSWORD`; borrar `MONGO_URI`.

De vuelta en la **10.52.0.10**, activar la copia y comprobar que llega:

```bash
sudo -u msc02 bash -c 'ssh-keyscan -t ed25519 10.52.0.11 >> ~/.ssh/known_hosts'
echo 'DESTINO_REMOTO=msc02@10.52.0.11:/var/backups/msc02_copia/' | sudo -u msc02 tee /opt/msc02/.respaldo_remoto
systemctl start msc02-respaldo.service
sudo -u msc02 ssh msc02@10.52.0.11 ls /var/backups/msc02_copia/frecuentes
```

Ensayo, en la **10.52.0.11**:

```bash
cd /opt/msc02
ULTIMO=$(ls -1d /var/backups/msc02_copia/frecuentes/*/ | tail -n 1)
sudo -u msc02 .venv/bin/python manage.py respaldo restaurar $ULTIMO --destino /home/msc02/restauracion_prueba
```

Debe terminar en `"aprobado": true` y `"cumple_rpo": true`, con el RTO medido. Guardar el informe
(`/home/msc02/restauracion_prueba/informe_restauracion.json`) como evidencia de CP-24: la
restauración se hizo en otra máquina, a partir de la copia, sin tocar el servidor principal.
Resultado del ensayo del martes 8: aprobado, cumple el RPO, RTO observado 0,75 s y 0 problemas.

## Martes · Parte 11 · Vigilancia con umbrales

En la 10.52.0.10:

```bash
cp deploy/systemd/msc02-vigilancia.* /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now msc02-vigilancia.timer
sudo -u msc02 bash /opt/msc02/deploy/vigilar.sh; echo "resultado: $?"
journalctl -t msc02-vigilancia --since today
```

`resultado: 0` = todo bajo los umbrales (salud, tiempo de respuesta, respaldo, cola de auditoría,
disco, memoria y certificado).

---

## Miércoles · Pruebas en el servidor (evidencia EVA 3)

| Caso | Quién | Cómo | Evidencia |
|---|---|---|---|
| CP-27 rendimiento | Luis | `cd /opt/msc02 && sudo -u msc02 .venv/bin/python manage.py medir_rendimiento --n 2500` | p95 web y API |
| CP-24 restauración | Luis | Parte 10, con un respaldo del mismo día | `informe_restauracion.json` |
| CP-13 auditoría | Luis | `sudo -u msc02 .venv/bin/python manage.py verificar_auditoria --uri "mongodb://msc02_lector:<clave-lector>@localhost:27017/msc02_auditoria"` | `"aprobado": true` |
| CP-28 usabilidad | Cristian | UI-03 a UI-05 en Chrome y Edge a 1366 px, cronometrando el registro | capturas y tiempos |
| CP-21 y CP-22 contingencia | Rodrigo | Estación en un notebook con `--url https://crl-integra.alumnos.itlopez.com`: recibir sin wifi y sincronizar al volver | salida de la estación y UI-08 |
| RNF06 caída | Luis | `systemctl stop postgresql`, `bash deploy/vigilar.sh` debe avisar 503; `systemctl start postgresql` | registro de vigilancia |

## Problemas frecuentes

| Síntoma | Solución |
|---|---|
| `502 Bad Gateway` | `systemctl status msc02` y `journalctl -u msc02 -n 50`; suele ser el `.env` |
| `400 Bad Request` | `ALLOWED_HOSTS` debe ser `crl-integra.alumnos.itlopez.com` |
| `403` al ingresar | `CSRF_TRUSTED_ORIGINS` debe ser `https://crl-integra.alumnos.itlopez.com` |
| Página sin colores | Repetir `collectstatic` y `chown -R msc02:www-data /opt/msc02` |
| `cargar_demo` se niega | Usar `--clave` con una contraseña propia (no `msc02demo`) |
| MongoDB no arranca (`Illegal instruction`) | El procesador no tiene AVX: seguir sin MongoDB y avisar |
| La copia no llega a la 10.52.0.11 (`Permission denied (publickey)`) | Revisar que la línea de `authorized_keys` en la 10.52.0.11 sea igual a `id_ed25519.pub` de la 10.52.0.10 |
| `ssh-keyscan: unknown option -- q` | Esta versión no tiene `-q`: usar `ssh-keyscan -t ed25519 10.52.0.11 2>/dev/null` |
| `permission denied to create database` en la restauración | `sudo -u postgres psql -c "ALTER ROLE msc02 CREATEDB;"` |
| Error al guardar con tildes: `character ... has no equivalent in encoding "SQL_ASCII"` | La base no es UTF-8: Parte 2, "Comprobar que la base use UTF-8" (en una instalación nueva) |
| `cargar_escenario` dice que falta un usuario | Ejecutar antes `cargar_demo --clave '<clave-demo-propia>'` |
| Desde la 10.52.0.11, cada petición al sitio tarda 5 s exactos | La consulta DNS IPv6 se agota: agregar a `/etc/hosts` la línea `<IP pública del sitio> crl-integra.alumnos.itlopez.com` |
