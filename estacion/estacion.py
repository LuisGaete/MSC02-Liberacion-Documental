"""
MSC-02 · Estación de recepción local (UI-08, HU-12, RF17).

Programa independiente que corre en el PC de la agencia cuando NO hay conexión
con el sistema central (caen los dos enlaces, cae el centro o MSC-01).

Qué hace y qué NO hace:
- Recibe la solicitud y los documentos (cédula, poder) y entrega un recibo
  "PENDIENTE DE VALIDACIÓN". NO decide exenciones ni autoriza entregas: no
  guarda reglas VIP. Por eso la sincronización posterior no puede generar dos
  versiones de una misma decisión.
- Todo se guarda cifrado (Fernet / AES) en la carpeta de datos de la estación.
- Al volver la red, `sincronizar` envía la cola en orden de llegada, una
  solicitud a la vez, con su UUID como clave de idempotencia y el hash de cada
  archivo. Si la red se corta a mitad, se retoma desde la primera sin acuse.
  Solo con el acuse verificado se marca conciliada; la copia local se purga
  después (24 horas por defecto).

Uso (en PowerShell, dentro de la carpeta `estacion`):
    python estacion.py configurar --url http://127.0.0.1:8000 --estacion agencia-valpo-01 --token TOKEN
    python estacion.py inscribir-operador carla
    python estacion.py abrir-turno carla
    python estacion.py catalogo --usuario vent.carla          (con red: baja el maestro de clientes)
    python estacion.py recibir --sap 0100001 --booking BK-7781 --operacion EXPORTACION \
        --representante "Juan Pérez" --rut-representante 12.345.678-5 \
        --identificacion cedula.pdf --poder poder.pdf
    python estacion.py estado
    python estacion.py sincronizar --usuario vent.carla
    python estacion.py purgar

Requisitos: pip install -r requirements-estacion.txt  (requests, cryptography)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet

CARPETA_DEFECTO = Path(__file__).resolve().parent / "estacion_datos"
SESION_MAX_HORAS = 8           # sesión local nominativa de turno (RNF14)
CATALOGO_MAX_HORAS = 8         # antigüedad máxima operativa del catálogo
PURGA_HORAS = 24               # borrar la copia local 24 h después del acuse
ESCALAR_HORAS = 72             # pendientes sin conciliar se escalan, no se borran

AVISO_RECIBO = "PENDIENTE DE VALIDACIÓN: este recibo NO autoriza el retiro del BL."


def ahora() -> datetime:
    return datetime.now(timezone.utc).astimezone()


class ErrorEstacion(Exception):
    pass


class Estacion:
    """Estado local de la estación: configuración, cola cifrada y sesión de turno."""

    def __init__(self, carpeta: Path = CARPETA_DEFECTO):
        self.carpeta = Path(carpeta)
        self.archivos = self.carpeta / "archivos"
        self.ruta_config = self.carpeta / "config.json"
        self.ruta_clave = self.carpeta / "clave.key"
        self.ruta_db = self.carpeta / "cola.sqlite3"

    # --- configuración ---------------------------------------------------------------
    def configurar(self, url: str, estacion_id: str, token: str) -> None:
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.archivos.mkdir(exist_ok=True)
        if not self.ruta_clave.exists():
            # En producción la clave iría al almacén seguro del equipo (Windows DPAPI).
            self.ruta_clave.write_bytes(Fernet.generate_key())
        fernet = Fernet(self.ruta_clave.read_bytes())
        config = {"url": url.rstrip("/"), "estacion_id": estacion_id,
                  "token": fernet.encrypt(token.encode()).decode(), "operadores": []}
        if self.ruta_config.exists():
            config["operadores"] = json.loads(self.ruta_config.read_text("utf-8")).get("operadores", [])
        self.ruta_config.write_text(json.dumps(config, indent=2), "utf-8")
        self._db().close()

    @property
    def config(self) -> dict:
        if not self.ruta_config.exists():
            raise ErrorEstacion("La estación no está configurada. Ejecute: estacion.py configurar ...")
        return json.loads(self.ruta_config.read_text("utf-8"))

    @property
    def fernet(self) -> Fernet:
        return Fernet(self.ruta_clave.read_bytes())

    def token(self) -> str:
        return self.fernet.decrypt(self.config["token"].encode()).decode()

    def _db(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.ruta_db)
        con.row_factory = sqlite3.Row
        con.executescript("""
            CREATE TABLE IF NOT EXISTS solicitud (
                uuid_local TEXT PRIMARY KEY,
                incidente TEXT NOT NULL,
                hora_local TEXT NOT NULL,
                operador TEXT NOT NULL,
                datos_cifrados BLOB NOT NULL,
                adjuntos TEXT NOT NULL,          -- {"identificacion": {"archivo":..., "sha256":...}, ...}
                estado TEXT NOT NULL,            -- LOCAL_PENDIENTE, ENVIADA, CONCILIADA, CONFLICTO
                intentos INTEGER NOT NULL DEFAULT 0,
                ultimo_error TEXT,
                acuse TEXT,
                acuse_en TEXT,
                purgada_en TEXT
            );
            CREATE TABLE IF NOT EXISTS sesion (
                id INTEGER PRIMARY KEY CHECK (id = 1), operador TEXT, abierta_en TEXT, vence_en TEXT
            );
            CREATE TABLE IF NOT EXISTS incidente (
                codigo TEXT PRIMARY KEY, inicio TEXT NOT NULL, cerrado_en TEXT
            );
            CREATE TABLE IF NOT EXISTS catalogo (
                id INTEGER PRIMARY KEY CHECK (id = 1), generado TEXT, descargado_en TEXT, datos_cifrados BLOB
            );
            CREATE TABLE IF NOT EXISTS reloj (
                id INTEGER PRIMARY KEY CHECK (id = 1), desfase_segundos INTEGER, medido_en TEXT
            );
        """)
        return con

    @contextmanager
    def _con(self):
        """Conexión que confirma al terminar y SIEMPRE se cierra (en Windows evita archivos bloqueados)."""
        con = self._db()
        try:
            with con:
                yield con
        finally:
            con.close()

    # --- operadores y turno -----------------------------------------------------------
    def inscribir_operador(self, nombre: str) -> None:
        config = self.config
        if nombre not in config["operadores"]:
            config["operadores"].append(nombre)
            self.ruta_config.write_text(json.dumps(config, indent=2), "utf-8")

    def abrir_turno(self, operador: str, momento: datetime | None = None) -> datetime:
        if operador not in self.config["operadores"]:
            raise ErrorEstacion(f"'{operador}' no está inscrito en esta estación para recibir en contingencia.")
        momento = momento or ahora()
        vence = momento + timedelta(hours=SESION_MAX_HORAS)
        with self._con() as con:
            con.execute("INSERT OR REPLACE INTO sesion (id, operador, abierta_en, vence_en) VALUES (1, ?, ?, ?)",
                        (operador, momento.isoformat(), vence.isoformat()))
        return vence

    def operador_en_turno(self, momento: datetime | None = None) -> str:
        momento = momento or ahora()
        with self._con() as con:
            fila = con.execute("SELECT operador, vence_en FROM sesion WHERE id = 1").fetchone()
        if not fila or datetime.fromisoformat(fila["vence_en"]) <= momento:
            raise ErrorEstacion("No hay un turno abierto o venció (máximo 8 horas). Ejecute: estacion.py abrir-turno")
        return fila["operador"]

    # --- incidente --------------------------------------------------------------------
    def incidente_abierto(self, momento: datetime) -> str:
        with self._con() as con:
            fila = con.execute("SELECT codigo FROM incidente WHERE cerrado_en IS NULL").fetchone()
            if fila:
                return fila["codigo"]
            codigo = f"{self.config['estacion_id']}-{momento:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
            con.execute("INSERT INTO incidente (codigo, inicio) VALUES (?, ?)", (codigo, momento.isoformat()))
            return codigo

    # --- catálogo -----------------------------------------------------------------------
    def guardar_catalogo(self, datos: dict, momento: datetime | None = None) -> None:
        momento = momento or ahora()
        cifrado = self.fernet.encrypt(json.dumps(datos).encode())
        with self._con() as con:
            con.execute("INSERT OR REPLACE INTO catalogo (id, generado, descargado_en, datos_cifrados) "
                        "VALUES (1, ?, ?, ?)", (datos.get("generado"), momento.isoformat(), cifrado))

    def buscar_en_catalogo(self, sap: str = "", rut: str = "", momento: datetime | None = None) -> tuple[dict | None, str]:
        """Solo para ayudar a identificar al cliente. El catálogo NUNCA decide exenciones."""
        momento = momento or ahora()
        with self._con() as con:
            fila = con.execute("SELECT descargado_en, datos_cifrados FROM catalogo WHERE id = 1").fetchone()
        if not fila:
            return None, "Sin catálogo local: el cliente se registra como dato declarado."
        datos = json.loads(self.fernet.decrypt(fila["datos_cifrados"]))
        antiguedad = momento - datetime.fromisoformat(fila["descargado_en"])
        aviso = ""
        if antiguedad > timedelta(hours=CATALOGO_MAX_HORAS):
            aviso = "Catálogo con más de 8 horas: el cliente se registra como dato declarado."
        rut_limpio = rut.replace(".", "").upper()
        for c in datos.get("clientes", []):
            if (sap and c["codigo_sap"] == sap) or (rut_limpio and c["rut"] == rut_limpio):
                return c, aviso
        return None, aviso or "Cliente no encontrado en el catálogo local: se resolverá en el centro."

    # --- recepción ------------------------------------------------------------------------
    def recibir(self, *, sap: str = "", rut: str = "", booking: str = "", operacion: str = "",
                representante: str = "", rut_representante: str = "", folio_pendiente: str = "",
                observacion: str = "", identificacion: Path | None = None, poder: Path | None = None,
                momento: datetime | None = None) -> dict:
        momento = momento or ahora()
        operador = self.operador_en_turno(momento)
        if not (sap or rut):
            raise ErrorEstacion("Indique el código SAP o el RUT del cliente que reserva.")
        uuid_local = str(uuid.uuid4())
        incidente = self.incidente_abierto(momento)
        _, aviso_catalogo = self.buscar_en_catalogo(sap, rut, momento)

        adjuntos = {}
        for nombre, ruta in (("identificacion", identificacion), ("poder", poder)):
            if ruta is None:
                continue
            contenido = Path(ruta).read_bytes()
            if len(contenido) > 10 * 1024 * 1024:
                raise ErrorEstacion(f"El archivo {ruta} supera los 10 MB.")
            destino = self.archivos / f"{uuid_local}-{nombre}.bin"
            destino.write_bytes(self.fernet.encrypt(contenido))
            adjuntos[nombre] = {"archivo": destino.name, "nombre": Path(ruta).name,
                                "sha256": hashlib.sha256(contenido).hexdigest()}

        with self._con() as con:
            fila = con.execute("SELECT desfase_segundos FROM reloj WHERE id = 1").fetchone()
        datos = {
            "uuid_local": uuid_local, "incidente": incidente, "hora_local": momento.isoformat(),
            "desfase_segundos": fila["desfase_segundos"] if fila else 0, "operador_turno": operador,
            "cliente_sap": sap, "cliente_rut": rut, "codigo_booking": booking, "operacion": operacion,
            "representante_nombre": representante, "representante_rut": rut_representante,
            "folio_pendiente": folio_pendiente, "observacion": observacion,
            "adjuntos": {k: v["sha256"] for k, v in adjuntos.items()},
        }
        with self._con() as con:
            con.execute("INSERT INTO solicitud (uuid_local, incidente, hora_local, operador, datos_cifrados, "
                        "adjuntos, estado) VALUES (?, ?, ?, ?, ?, ?, 'LOCAL_PENDIENTE')",
                        (uuid_local, incidente, momento.isoformat(), operador,
                         self.fernet.encrypt(json.dumps(datos).encode()), json.dumps(adjuntos)))
        return {"uuid_local": uuid_local, "incidente": incidente, "hora_local": momento.isoformat(),
                "operador": operador, "aviso": AVISO_RECIBO, "aviso_catalogo": aviso_catalogo}

    def solicitudes(self, estado: str | None = None) -> list[sqlite3.Row]:
        with self._con() as con:
            if estado:
                return con.execute("SELECT * FROM solicitud WHERE estado = ? ORDER BY hora_local", (estado,)).fetchall()
            return con.execute("SELECT * FROM solicitud ORDER BY hora_local").fetchall()

    # --- sincronización --------------------------------------------------------------------
    def _sesion_http(self, usuario: str, clave: str):
        import requests

        s = requests.Session()
        s.auth = (usuario, clave)
        s.headers.update({"X-Estacion": self.config["estacion_id"], "X-Estacion-Token": self.token()})
        return s

    def conexion_estable(self, verificaciones: int = 3, pausa: float = 2.0) -> bool:
        """No se empieza al primer paquete que pasa: se exigen varias respuestas seguidas."""
        import requests

        for i in range(verificaciones):
            try:
                inicio = time.monotonic()
                r = requests.get(f"{self.config['url']}/continuidad/api/salud/", timeout=5)
                if r.status_code != 200:
                    return False
                hora_central = datetime.fromisoformat(r.json()["hora"])
                desfase = int((ahora() - hora_central).total_seconds() - (time.monotonic() - inicio) / 2)
                with self._con() as con:
                    con.execute("INSERT OR REPLACE INTO reloj (id, desfase_segundos, medido_en) VALUES (1, ?, ?)",
                                (desfase, ahora().isoformat()))
            except Exception:
                return False
            if i < verificaciones - 1:
                time.sleep(pausa)
        return True

    def descargar_catalogo(self, usuario: str, clave: str) -> int:
        r = self._sesion_http(usuario, clave).get(f"{self.config['url']}/continuidad/api/catalogo/", timeout=30)
        if r.status_code != 200:
            raise ErrorEstacion(f"No se pudo descargar el catálogo: {r.status_code} {r.text[:200]}")
        datos = r.json()
        self.guardar_catalogo(datos)
        return len(datos.get("clientes", []))

    def sincronizar(self, usuario: str, clave: str, *, verificaciones: int = 3, pausa: float = 2.0,
                    corte_despues_de: int | None = None) -> dict:
        """
        Envía la cola en orden de llegada. `corte_despues_de` simula una caída de red
        a mitad de la sincronización (para pruebas y la demo).
        """
        if not self.conexion_estable(verificaciones, pausa):
            raise ErrorEstacion("La conexión con el centro no es estable todavía. Reintente en unos minutos.")
        sesion = self._sesion_http(usuario, clave)
        resumen = {"conciliadas": 0, "conflictos": 0, "repetidas": 0, "errores": 0, "pendientes": 0}
        pendientes = [f for f in self.solicitudes() if f["estado"] in ("LOCAL_PENDIENTE", "ENVIADA")]
        for n, fila in enumerate(pendientes):
            if corte_despues_de is not None and n >= corte_despues_de:
                resumen["pendientes"] = len(pendientes) - n
                resumen["corte_simulado"] = True
                break
            resultado = self._enviar_una(sesion, fila)
            resumen[resultado] += 1
        if not [f for f in self.solicitudes() if f["estado"] in ("LOCAL_PENDIENTE", "ENVIADA")]:
            with self._con() as con:
                con.execute("UPDATE incidente SET cerrado_en = ? WHERE cerrado_en IS NULL", (ahora().isoformat(),))
        return resumen

    def _enviar_una(self, sesion, fila) -> str:
        import requests

        uuid_local = fila["uuid_local"]
        datos = json.loads(self.fernet.decrypt(fila["datos_cifrados"]))
        adjuntos = json.loads(fila["adjuntos"])
        with self._con() as con:
            con.execute("UPDATE solicitud SET estado = 'ENVIADA', intentos = intentos + 1 WHERE uuid_local = ?",
                        (uuid_local,))
        archivos = {nombre: (meta["nombre"], self.fernet.decrypt((self.archivos / meta["archivo"]).read_bytes()))
                    for nombre, meta in adjuntos.items()}
        try:
            r = sesion.post(f"{self.config['url']}/continuidad/api/solicitudes/",
                            data={"datos": json.dumps(datos)}, files=archivos, timeout=60)
        except requests.RequestException as e:
            # Sin acuse: queda pendiente y se reintenta con el MISMO UUID (no duplica).
            self._marcar(uuid_local, "LOCAL_PENDIENTE", error=f"sin conexión: {e.__class__.__name__}")
            raise ErrorEstacion("Se perdió la conexión durante la sincronización. Las solicitudes sin acuse "
                                "quedan pendientes y se reenviarán sin duplicar.")
        if r.status_code in (200, 201):
            acuse = r.json()
            esperados = sorted(m["sha256"] for m in adjuntos.values())
            if acuse.get("uuid_local") != uuid_local or sorted(acuse.get("hashes_aceptados", [])) != esperados:
                self._marcar(uuid_local, "LOCAL_PENDIENTE", error="acuse no coincide: se conserva la copia local")
                return "errores"
            estado = "CONFLICTO" if acuse.get("estado") == "CONFLICTO" else "CONCILIADA"
            self._marcar(uuid_local, estado, acuse=acuse)
            if acuse.get("repetida"):
                return "repetidas"
            return "conflictos" if estado == "CONFLICTO" else "conciliadas"
        self._marcar(uuid_local, "LOCAL_PENDIENTE", error=f"{r.status_code}: {r.text[:300]}")
        if r.status_code in (401, 403):
            raise ErrorEstacion(f"El centro rechazó las credenciales ({r.status_code}): {r.json().get('error', '')}")
        return "errores"

    def _marcar(self, uuid_local: str, estado: str, *, acuse: dict | None = None, error: str | None = None) -> None:
        with self._con() as con:
            if acuse is not None:
                con.execute("UPDATE solicitud SET estado = ?, acuse = ?, acuse_en = ?, ultimo_error = NULL "
                            "WHERE uuid_local = ?", (estado, json.dumps(acuse), ahora().isoformat(), uuid_local))
            else:
                con.execute("UPDATE solicitud SET estado = ?, ultimo_error = ? WHERE uuid_local = ?",
                            (estado, error, uuid_local))

    # --- purga --------------------------------------------------------------------------------
    def purgar(self, *, inmediato: bool = False, momento: datetime | None = None) -> dict:
        """Borra la copia local SOLO de solicitudes con acuse verificado. Nunca borra pendientes."""
        momento = momento or ahora()
        purgadas, escalar = 0, []
        for fila in self.solicitudes():
            if fila["estado"] in ("CONCILIADA", "CONFLICTO") and not fila["purgada_en"]:
                if inmediato or momento - datetime.fromisoformat(fila["acuse_en"]) >= timedelta(hours=PURGA_HORAS):
                    for meta in json.loads(fila["adjuntos"]).values():
                        (self.archivos / meta["archivo"]).unlink(missing_ok=True)
                    with self._con() as con:
                        con.execute("UPDATE solicitud SET datos_cifrados = ?, purgada_en = ? WHERE uuid_local = ?",
                                    (b"", momento.isoformat(), fila["uuid_local"]))
                    purgadas += 1
            elif fila["estado"] in ("LOCAL_PENDIENTE", "ENVIADA"):
                if momento - datetime.fromisoformat(fila["hora_local"]) >= timedelta(hours=ESCALAR_HORAS):
                    escalar.append(fila["uuid_local"])
        return {"purgadas": purgadas, "escalar_al_responsable": escalar}


# --- Línea de comandos ----------------------------------------------------------------------

def _clave(args) -> str:
    return args.clave or getpass.getpass(f"Contraseña corporativa de {args.usuario}: ")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="MSC-02 · Estación de recepción local (contingencia)")
    p.add_argument("--carpeta", default=str(CARPETA_DEFECTO), help="Carpeta de datos de la estación")
    sub = p.add_subparsers(dest="comando", required=True)

    c = sub.add_parser("configurar")
    c.add_argument("--url", required=True)
    c.add_argument("--estacion", required=True)
    c.add_argument("--token", required=True)
    sub.add_parser("inscribir-operador").add_argument("operador")
    sub.add_parser("abrir-turno").add_argument("operador")

    r = sub.add_parser("recibir")
    for campo in ("sap", "rut", "booking", "operacion", "representante", "rut-representante",
                  "folio-pendiente", "observacion"):
        r.add_argument(f"--{campo}", default="")
    r.add_argument("--identificacion")
    r.add_argument("--poder")

    sub.add_parser("estado")
    for nombre in ("catalogo", "sincronizar"):
        s = sub.add_parser(nombre)
        s.add_argument("--usuario", required=True)
        s.add_argument("--clave", help="Si se omite, se pide sin mostrarla")
    sub.add_parser("purgar").add_argument("--inmediato", action="store_true",
                                          help="Purgar ya las conciliadas (solo para la demo)")

    args = p.parse_args(argv)
    est = Estacion(Path(args.carpeta))
    try:
        if args.comando == "configurar":
            est.configurar(args.url, args.estacion, args.token)
            print(f"Estación {args.estacion} configurada en {est.carpeta}")
        elif args.comando == "inscribir-operador":
            est.inscribir_operador(args.operador)
            print(f"Operador {args.operador} inscrito.")
        elif args.comando == "abrir-turno":
            vence = est.abrir_turno(args.operador)
            print(f"Turno de {args.operador} abierto hasta las {vence:%H:%M}.")
        elif args.comando == "recibir":
            recibo = est.recibir(
                sap=args.sap, rut=args.rut, booking=args.booking, operacion=args.operacion,
                representante=args.representante, rut_representante=args.rut_representante,
                folio_pendiente=args.folio_pendiente, observacion=args.observacion,
                identificacion=Path(args.identificacion) if args.identificacion else None,
                poder=Path(args.poder) if args.poder else None)
            print("=" * 64)
            print("RECIBO DE SOLICITUD · MSC-02 · CONTINGENCIA")
            print(f"Número: {recibo['uuid_local']}")
            print(f"Hora local: {recibo['hora_local']}   Operador: {recibo['operador']}")
            print(f"Incidente: {recibo['incidente']}")
            print(recibo["aviso"])
            if recibo["aviso_catalogo"]:
                print(f"Nota: {recibo['aviso_catalogo']}")
            print("=" * 64)
        elif args.comando == "estado":
            filas = est.solicitudes()
            for f in filas:
                print(f"{f['hora_local'][:19]}  {f['estado']:<15} {f['uuid_local']}  intentos={f['intentos']}"
                      + (f"  error={f['ultimo_error']}" if f["ultimo_error"] else ""))
            print(f"Total: {len(filas)}")
        elif args.comando == "catalogo":
            print(f"{est.descargar_catalogo(args.usuario, _clave(args))} clientes en el catálogo local.")
        elif args.comando == "sincronizar":
            print("Verificando que la conexión con el centro sea estable...")
            resumen = est.sincronizar(args.usuario, _clave(args))
            print(json.dumps(resumen, indent=2, ensure_ascii=False))
        elif args.comando == "purgar":
            print(json.dumps(est.purgar(inmediato=args.inmediato), indent=2, ensure_ascii=False))
    except ErrorEstacion as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
