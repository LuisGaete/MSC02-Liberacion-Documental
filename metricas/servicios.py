"""
Métricas diarias (HU-10, RF14, UI-07, CP-26).

Cada hecho se cuenta en SU fecha real, en hora de Chile:
- entregas por entregada_en, rechazos por registrado_en, imputaciones por creada_en.
  Una imputación de hoy sobre una entrega de ayer suma una imputación HOY y no
  resta la entrega de ayer.
- las consultas (decisiones) se cuentan aparte: consultar no es entregar.
Los datos se leen de PostgreSQL/SQL (no del outbox), para no depender de eventos
aún sin publicar (EVA 2, sección 9).
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from atencion.models import Decision, Entrega, Rechazo
from control.models import Imputacion

# Bloques de atención propuestos en el EVA 2 (E3): mañana 09:00-13:00 y tarde 14:30-16:00.
BLOQUES = (("Mañana 09:00–13:00", time(9, 0), time(13, 0)),
           ("Tarde 14:30–16:00", time(14, 30), time(16, 0)))
FUERA = "Fuera de bloque"


def _rango(dia: date):
    zona = timezone.get_current_timezone()
    inicio = timezone.make_aware(datetime.combine(dia, time.min), zona)
    return inicio, inicio + timedelta(days=1)


def bloque_de(momento) -> str:
    t = timezone.localtime(momento).time()
    for nombre, desde, hasta in BLOQUES:
        if desde <= t < hasta:
            return nombre
    return FUERA


@dataclass
class ResumenDia:
    dia: date
    entregas: int = 0
    rechazos: int = 0
    imputaciones: int = 0
    decisiones_con_exencion: int = 0
    decisiones_sin_exencion: int = 0
    consultas_api: int = 0
    por_empresa: list = field(default_factory=list)   # [(empresa, entregas)]
    por_bloque: list = field(default_factory=list)    # [(bloque, entregas)]
    motivos_rechazo: list = field(default_factory=list)


def resumen_dia(dia: date) -> ResumenDia:
    desde, hasta = _rango(dia)
    entregas = list(Entrega.objects.filter(entregada_en__gte=desde, entregada_en__lt=hasta)
                    .select_related("decision__cliente"))
    rechazos = Rechazo.objects.filter(registrado_en__gte=desde, registrado_en__lt=hasta)
    decisiones = Decision.objects.filter(emitida_en__gte=desde, emitida_en__lt=hasta)
    web = decisiones.filter(canal=Decision.Canal.WEB)
    r = ResumenDia(
        dia=dia,
        entregas=len(entregas),
        rechazos=rechazos.count(),
        imputaciones=Imputacion.objects.filter(creada_en__gte=desde, creada_en__lt=hasta).count(),
        decisiones_con_exencion=web.filter(resultado=Decision.Resultado.CON_EXENCION).count(),
        decisiones_sin_exencion=web.filter(resultado=Decision.Resultado.SIN_EXENCION).count(),
        consultas_api=decisiones.filter(canal=Decision.Canal.API).count(),
    )
    r.por_empresa = Counter(e.decision.cliente.nombre for e in entregas).most_common()
    conteo_bloques = Counter(bloque_de(e.entregada_en) for e in entregas)
    r.por_bloque = [(nombre, conteo_bloques.get(nombre, 0)) for nombre, _, _ in BLOQUES] + [(FUERA, conteo_bloques.get(FUERA, 0))]
    etiquetas = dict(Rechazo.Motivo.choices)
    r.motivos_rechazo = [(etiquetas.get(m, m), n) for m, n in Counter(rechazos.values_list("motivo", flat=True)).most_common()]
    return r


def serie(hasta: date, dias: int = 14) -> list[ResumenDia]:
    return [resumen_dia(hasta - timedelta(days=i)) for i in range(dias - 1, -1, -1)]


# --- Gráfico: barras agrupadas por día, calculado en el servidor (sin librerías) ---------

SERIES = (("entregas", "Entregas", "var(--serie-1)"),
          ("rechazos", "Rechazos", "var(--serie-2)"),
          ("imputaciones", "Imputaciones", "var(--serie-3)"))


def grafico(dias: list[ResumenDia], seleccionado: date) -> dict:
    ancho, alto = 960, 260
    izq, der, arriba, abajo = 44, 12, 16, 40
    area_w, area_h = ancho - izq - der, alto - arriba - abajo
    maximo = max([1] + [getattr(d, k) for d in dias for k, _, _ in SERIES])
    # Escala con marcas "redondas"
    paso = next(p for p in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000) if maximo / p <= 5)
    tope = paso * -(-maximo // paso)
    grupo = area_w / len(dias)
    barra = min(18, (grupo - 14) / 3)
    marcas = [{"y": arriba + area_h - v / tope * area_h, "valor": v} for v in range(0, tope + 1, paso)]
    grupos = []
    for i, d in enumerate(dias):
        x0 = izq + i * grupo + (grupo - 3 * barra - 4) / 2
        barras = []
        for j, (clave, nombre, color) in enumerate(SERIES):
            v = getattr(d, clave)
            h = v / tope * area_h
            x, y, r = x0 + j * (barra + 2), arriba + area_h - h, min(4, h, barra / 2)
            # Extremo de datos redondeado (4 px) y base recta anclada a la línea de cero.
            d_path = (f"M{x:.1f},{arriba + area_h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
                      f"H{x + barra - r:.1f}Q{x + barra:.1f},{y:.1f} {x + barra:.1f},{y + r:.1f}"
                      f"V{arriba + area_h:.1f}Z") if v else ""
            barras.append({"d": d_path, "color": color, "titulo": f"{d.dia:%d-%m}: {v} {nombre.lower()}"})
        grupos.append({"barras": barras, "etiqueta": f"{d.dia:%d-%m}", "cx": izq + i * grupo + grupo / 2,
                       "sel": d.dia == seleccionado, "x": izq + i * grupo, "w": grupo,
                       "fecha": d.dia.isoformat(),
                       "resumen": f"{d.dia:%d-%m}: {d.entregas} entregas · {d.rechazos} rechazos · "
                                  f"{d.imputaciones} imputaciones"})
    return {"ancho": ancho, "alto": alto, "izq": izq, "der": ancho - der, "base": arriba + area_h,
            "marcas": marcas, "grupos": grupos, "series": SERIES, "y_etq": alto - 14}
