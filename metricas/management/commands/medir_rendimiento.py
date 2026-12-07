"""
Medición de rendimiento (RNF04, CP-27).

    python manage.py medir_rendimiento            # 2.500 liberaciones sintéticas
    python manage.py medir_rendimiento --n 500

Crea datos SINTÉTICOS dentro de una transacción que se revierte al final (no deja nada
en la base), y mide el percentil 95 de:
- la consulta de ventanilla (emitir una decisión estable), objetivo < 2 s;
- la consulta por API con X-API-Key, objetivo < 300 ms;
ambas también con un cambio de regla concurrente a mitad de la medición.
Es una medición en el equipo local: el resultado en producción depende de la red y del
servidor, y se repite en un ambiente equivalente con TI.
"""
import random
import statistics
import time
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.test import Client
from django.utils import timezone

from atencion import servicios as A
from clientes.models import Booking, Cliente
from clientes.rut import digito_verificador
from identidad.models import UsuarioReferencia
from integracion import servicios as I
from reglas import servicios as R
from reglas.models import Alcance

PDF = b"%PDF-1.4\n% sintetico\n%%EOF\n"


class Revertir(Exception):
    pass


def p95(muestras):
    ordenadas = sorted(muestras)
    return ordenadas[max(0, int(round(0.95 * len(ordenadas))) - 1)]


class Command(BaseCommand):
    help = "Mide p95 de la consulta de ventanilla y de la API con datos sintéticos (no deja datos)."

    def add_arguments(self, parser):
        parser.add_argument("--n", type=int, default=2500, help="Liberaciones del día a simular")
        parser.add_argument("--clientes", type=int, default=300)

    def handle(self, *args, n, clientes, **opciones):
        resultado = {}
        try:
            with transaction.atomic():
                resultado = self._medir(n, clientes)
                raise Revertir()
        except Revertir:
            pass
        self.stdout.write("")
        for nombre, datos in resultado.items():
            estado = "CUMPLE" if datos["p95_ms"] < datos["objetivo_ms"] else "NO CUMPLE"
            self.stdout.write(f"{nombre:<34} n={datos['n']:<5} p50={datos['p50_ms']:>7.1f} ms  "
                              f"p95={datos['p95_ms']:>7.1f} ms  objetivo<{datos['objetivo_ms']} ms  {estado}")
        self.stdout.write(self.style.WARNING("Datos sintéticos revertidos: la base quedó como estaba."))

    def _medir(self, n, cantidad_clientes):
        from django.contrib.auth.models import User
        ahora = timezone.now()
        u, _ = User.objects.get_or_create(username="perf.ventanilla")
        operador = UsuarioReferencia.de(u)
        doc, _ = User.objects.get_or_create(username="perf.documentacion")
        autor = UsuarioReferencia.de(doc)
        clientes = []
        for i in range(cantidad_clientes):
            cuerpo = 60000000 + i
            c = Cliente.objects.create(codigo_sap=f"P{i:06d}", rut=f"{cuerpo}-{digito_verificador(cuerpo)}",
                                       nombre=f"Cliente sintético {i}")
            clientes.append(c)
            if i % 3 == 0:  # un tercio con exención
                R.crear_regla(cliente=c, alcance=Alcance.AMBAS, autor=autor, activar=True, datos=R.DatosVersion(
                    inicio=ahora - timedelta(days=1), termino=ahora + timedelta(days=30), motivo="sintético",
                    solicitante_finanzas="Finanzas", respaldo_archivo=SimpleUploadedFile("r.pdf", PDF)))
        bookings = [Booking.objects.create(codigo_booking=f"PBK-{i:06d}", cliente=random.choice(clientes),
                                           creado_por=operador) for i in range(n)]

        consumidor = I.crear_consumidor("Rendimiento", limite=10**6)
        _, clave = I.emitir_credencial(consumidor)
        from django.conf import settings
        host = next((h for h in settings.ALLOWED_HOSTS if h not in ("*", "")), "localhost").lstrip(".")
        http = Client(HTTP_HOST=host)

        web, api = [], []
        regla_cambiante = clientes[0].reglas.first()
        mitad = n // 2
        for i, b in enumerate(bookings):
            if i == mitad and regla_cambiante:  # cambio de regla concurrente a mitad de la medición
                R.nueva_version(regla=regla_cambiante, base_numero=regla_cambiante.version_actual.numero, autor=autor,
                                datos=R.DatosVersion(inicio=ahora - timedelta(days=1), termino=ahora + timedelta(days=60),
                                                     motivo="cambio", solicitante_finanzas="Finanzas"))
            t = time.perf_counter()
            A.emitir_decision(cliente=b.cliente, booking=b, operacion="EXPORTACION", actor=operador)
            web.append((time.perf_counter() - t) * 1000)
            if i % 5 == 0:
                t = time.perf_counter()
                r = http.get(f"/api/v1/clientes/{b.cliente.codigo_sap}/exencion", HTTP_X_API_KEY=clave,
                             secure=not settings.DEBUG)
                api.append((time.perf_counter() - t) * 1000)
                assert r.status_code == 200, r.status_code
            if i and i % 500 == 0:
                self.stdout.write(f"  {i} de {n}...")

        def resumen(muestras, objetivo):
            return {"n": len(muestras), "p50_ms": statistics.median(muestras), "p95_ms": p95(muestras),
                    "objetivo_ms": objetivo}

        return {"Consulta de ventanilla (decisión)": resumen(web, 2000),
                "API por código SAP (HTTP completo)": resumen(api, 300)}
