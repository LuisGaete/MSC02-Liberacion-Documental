"""
Respaldo y restauración verificada (RNF07, CP-24, S-10).

    python manage.py respaldo crear
    python manage.py respaldo restaurar respaldos/20261215-101500 --destino restauracion_prueba

`crear` guarda una copia consistente de la base y de los documentos privados, con un
manifiesto de hashes SHA-256 y conteos por tabla.

`restaurar` NO toca el sistema en uso: restaura en una carpeta aislada (como pide CP-24),
verifica hashes de todos los archivos, la integridad referencial, los conteos y que cada
evidencia registrada en la base coincida con su archivo. Mide el tiempo (RTO observado) y la
antigüedad de los datos recuperados (RPO). Si algo falla, lo informa: no se declara aprobado
solo porque la web arranca.

SQLite (demo) se respalda con la API de copia en caliente de SQLite. En PostgreSQL se usan
pg_dump/pg_restore si están instalados; en producción el RPO de 15 minutos lo da la
recuperación continua (PITR) del servicio administrado, que se valida con TI.
"""
import hashlib
import json
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

OBJETIVO_RTO_HORAS = 4
OBJETIVO_RPO_MINUTOS = 15


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


def _conteos_django() -> dict:
    return {m._meta.db_table: m.objects.count() for m in apps.get_models() if m._meta.managed}


class Command(BaseCommand):
    help = "Crear un respaldo verificable o restaurarlo en un ambiente aislado y medir RTO/RPO."

    def add_arguments(self, parser):
        parser.add_argument("accion", choices=["crear", "restaurar"])
        parser.add_argument("origen", nargs="?", help="Carpeta del respaldo (para restaurar)")
        parser.add_argument("--carpeta", default="respaldos", help="Dónde guardar los respaldos")
        parser.add_argument("--destino", default="restauracion_prueba", help="Carpeta aislada para restaurar")
        parser.add_argument("--base-aislada", default="", help="PostgreSQL: base donde restaurar (se borra y recrea). "
                                                                 "Por defecto <nombre>_restauracion")

    # --- crear --------------------------------------------------------------------------
    def handle(self, *args, accion, origen, carpeta, destino, base_aislada="", **opciones):
        self.base_aislada = base_aislada
        if accion == "crear":
            self.stdout.write(json.dumps(self.crear(Path(carpeta)), indent=2, ensure_ascii=False))
        else:
            if not origen:
                raise CommandError("Indique la carpeta del respaldo a restaurar.")
            informe = self.restaurar(Path(origen), Path(destino))
            self.stdout.write(json.dumps(informe, indent=2, ensure_ascii=False))
            if not informe["aprobado"]:
                raise CommandError("La restauración NO cumple: revise 'problemas'.")

    def crear(self, base: Path) -> dict:
        ahora = timezone.now()
        destino = base / timezone.localtime(ahora).strftime("%Y%m%d-%H%M%S")
        destino.mkdir(parents=True, exist_ok=False)
        motor = connection.vendor
        if motor == "sqlite":
            origen = sqlite3.connect(settings.DATABASES["default"]["NAME"])
            copia = sqlite3.connect(destino / "base.sqlite3")
            origen.backup(copia)  # copia consistente aunque el sistema esté en uso
            copia.close()
            origen.close()
            archivo_base = "base.sqlite3"
        elif motor == "postgresql":
            if not shutil.which("pg_dump"):
                raise CommandError("pg_dump no está instalado: use el respaldo del servicio administrado.")
            db = settings.DATABASES["default"]
            env = {"PGPASSWORD": db["PASSWORD"], "PATH": str(Path(shutil.which("pg_dump")).parent)}
            subprocess.run(["pg_dump", "-Fc", "-h", db["HOST"], "-p", str(db["PORT"]), "-U", db["USER"],
                            "-f", str(destino / "base.dump"), db["NAME"]], check=True, env=env)
            archivo_base = "base.dump"
        else:
            raise CommandError(f"Motor no soportado: {motor}")

        documentos = destino / "almacen_privado"
        if settings.ALMACEN_PRIVADO.exists():
            shutil.copytree(settings.ALMACEN_PRIVADO, documentos,
                            ignore=shutil.ignore_patterns("importaciones"))
        else:
            documentos.mkdir()
        archivos = {p.relative_to(destino).as_posix(): _sha256(p) for p in sorted(destino.rglob("*")) if p.is_file()}
        manifiesto = {"creado_en": ahora.isoformat(), "motor": motor, "base": archivo_base,
                      "conteos": _conteos_django(), "archivos": archivos}
        (destino / "manifiesto.json").write_text(json.dumps(manifiesto, indent=2), encoding="utf-8")
        return {"respaldo": str(destino), "archivos": len(archivos), "conteos": manifiesto["conteos"]}

    # --- restaurar ----------------------------------------------------------------------
    def restaurar(self, origen: Path, destino: Path) -> dict:
        inicio = time.monotonic()
        problemas = []
        manifiesto = json.loads((origen / "manifiesto.json").read_text(encoding="utf-8"))
        if destino.exists():
            shutil.rmtree(destino)
        shutil.copytree(origen, destino)

        # 1. Hashes de todos los archivos del respaldo.
        for rel, esperado in manifiesto["archivos"].items():
            ruta = destino / rel
            if not ruta.exists():
                problemas.append(f"Falta el archivo {rel}")
            elif _sha256(ruta) != esperado:
                problemas.append(f"Hash distinto en {rel}")

        conteos_restaurados = {}
        if manifiesto["motor"] == "sqlite":
            con = sqlite3.connect(destino / manifiesto["base"])
            # 2. Integridad física y referencial.
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                problemas.append("La base restaurada no supera integrity_check")
            huerfanos = con.execute("PRAGMA foreign_key_check").fetchall()
            if huerfanos:
                problemas.append(f"{len(huerfanos)} relaciones huérfanas")
            # 3. Conteos por tabla.
            for tabla, n in manifiesto["conteos"].items():
                real = con.execute(f'SELECT COUNT(*) FROM "{tabla}"').fetchone()[0]
                conteos_restaurados[tabla] = real
                if real != n:
                    problemas.append(f"Conteo distinto en {tabla}: {real} en vez de {n}")
            # 4. Cada evidencia de la base coincide con su archivo restaurado.
            for objeto_id, hash_bd in con.execute("SELECT objeto_id, hash_sha256 FROM evidencias_evidencia"):
                ruta = destino / "almacen_privado" / objeto_id
                if not ruta.exists():
                    problemas.append(f"Evidencia sin archivo: {objeto_id}")
                elif _sha256(ruta) != hash_bd:
                    problemas.append(f"Evidencia alterada: {objeto_id}")
            con.close()
        else:
            conteos_restaurados = self._verificar_postgres(destino, manifiesto, problemas)

        rto_segundos = round(time.monotonic() - inicio, 2)
        antiguedad = timezone.now() - datetime.fromisoformat(manifiesto["creado_en"])
        rpo_minutos = round(antiguedad.total_seconds() / 60, 1)
        informe = {
            "respaldo": str(origen), "restaurado_en": str(destino),
            "rto_observado_segundos": rto_segundos, "objetivo_rto_horas": OBJETIVO_RTO_HORAS,
            "rpo_datos_minutos": rpo_minutos, "objetivo_rpo_minutos": OBJETIVO_RPO_MINUTOS,
            "rpo_nota": ("Con respaldos puntuales, el RPO es la antigüedad del último respaldo. El objetivo de "
                         "15 min exige respaldos cada 15 min o recuperación continua (PITR) en producción."),
            "archivos_verificados": len(manifiesto["archivos"]),
            "conteos": conteos_restaurados, "problemas": problemas,
        }
        if manifiesto["motor"] == "postgresql":
            informe["base_aislada"] = self._nombre_aislada()
        informe["aprobado"] = not problemas and rto_segundos < OBJETIVO_RTO_HORAS * 3600
        informe["cumple_rpo"] = rpo_minutos <= OBJETIVO_RPO_MINUTOS
        (destino / "informe_restauracion.json").write_text(json.dumps(informe, indent=2, ensure_ascii=False),
                                                           encoding="utf-8")
        return informe

    # --- PostgreSQL: restaurar en una base aislada y verificar ---------------------------
    def _nombre_aislada(self) -> str:
        return getattr(self, "base_aislada", "") or f"{settings.DATABASES['default']['NAME']}_restauracion"

    def _verificar_postgres(self, destino: Path, manifiesto: dict, problemas: list) -> dict:
        """Restaura base.dump en una base APARTE (nunca en la que está en uso) y la revisa.

        pg_restore vuelve a crear las claves foráneas y las valida: una relación huérfana hace
        fallar la restauración. Luego se comparan los conteos y los hashes de las evidencias.
        """
        db = settings.DATABASES["default"]
        aislada = self._nombre_aislada()
        if aislada == db["NAME"]:
            raise CommandError("La base aislada no puede ser la base en uso.")
        for herramienta in ("pg_restore", "dropdb", "createdb"):
            if not shutil.which(herramienta):
                raise CommandError(f"{herramienta} no está instalado (paquete postgresql-client).")
        env = {"PGPASSWORD": db["PASSWORD"], "PATH": str(Path(shutil.which("pg_restore")).parent)}
        conexion = ["-h", db["HOST"], "-p", str(db["PORT"]), "-U", db["USER"]]
        subprocess.run(["dropdb", "--if-exists", *conexion, aislada], check=True, env=env)
        subprocess.run(["createdb", *conexion, aislada], check=True, env=env)
        r = subprocess.run(["pg_restore", "--no-owner", "--exit-on-error", *conexion, "-d", aislada,
                            str(destino / manifiesto["base"])], env=env, capture_output=True, text=True)
        if r.returncode != 0:
            problemas.append(f"pg_restore falló: {r.stderr.strip()[:300]}")
            return {}

        import psycopg
        conteos = {}
        with psycopg.connect(host=db["HOST"], port=db["PORT"], user=db["USER"], password=db["PASSWORD"],
                             dbname=aislada) as con:
            for tabla, n in manifiesto["conteos"].items():
                real = con.execute(f'SELECT COUNT(*) FROM "{tabla}"').fetchone()[0]
                conteos[tabla] = real
                if real != n:
                    problemas.append(f"Conteo distinto en {tabla}: {real} en vez de {n}")
            for objeto_id, hash_bd in con.execute("SELECT objeto_id, hash_sha256 FROM evidencias_evidencia"):
                ruta = destino / "almacen_privado" / objeto_id
                if not ruta.exists():
                    problemas.append(f"Evidencia sin archivo: {objeto_id}")
                elif _sha256(ruta) != hash_bd:
                    problemas.append(f"Evidencia alterada: {objeto_id}")
        return conteos
