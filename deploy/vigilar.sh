#!/usr/bin/env bash
# Revisión de umbrales de MSC-02. La ejecuta msc02-vigilancia.timer cada 5 minutos.
# Cada problema queda en el registro del sistema:  journalctl -t msc02-vigilancia
set -uo pipefail
DOMINIO=$(grep -E '^ALLOWED_HOSTS=' /opt/msc02/.env | cut -d= -f2 | cut -d, -f1)
ESTADO=0
aviso() { logger -t msc02-vigilancia -p "user.$1" "$2"; echo "$1: $2"; [ "$1" = crit ] && ESTADO=2; [ "$1" = warning ] && [ $ESTADO -lt 1 ] && ESTADO=1; }

# 1. El centro responde y su base contesta, en menos de 2 s (RNF04, RNF06).
#    Se consulta por el Nginx local: el HTTPS público lo pone el proxy del curso.
SALIDA=$(curl -s -o /dev/null -w '%{http_code} %{time_total}' --max-time 10 -H "Host: $DOMINIO" "http://127.0.0.1/continuidad/api/salud/")
CODIGO=${SALIDA%% *}; TIEMPO=${SALIDA##* }
if [ "$CODIGO" != "200" ]; then aviso crit "Salud respondio $CODIGO (esperado 200)";
elif awk "BEGIN{exit !($TIEMPO > 2)}"; then aviso warning "Salud lenta: ${TIEMPO}s (umbral 2 s)"; fi

# 2. Último respaldo con menos de 20 minutos (RPO 15 min + margen)
if [ -f /var/backups/msc02/ultimo_ok ]; then
    EDAD=$(( ($(date +%s) - $(cat /var/backups/msc02/ultimo_ok)) / 60 ))
    [ "$EDAD" -gt 20 ] && aviso crit "Ultimo respaldo hace $EDAD min (umbral 20)"
else
    aviso crit "No hay respaldos registrados"
fi

# 3. Auditoría: la cola del outbox no debe tener eventos sin publicar por más de 5 min (EVA 2, §9)
if grep -qE '^MONGO_URI=.+' /opt/msc02/.env; then
    COLA=$(cd /opt/msc02 && .venv/bin/python manage.py publicar_outbox --estado 2>/dev/null)
    if [ -z "$COLA" ]; then
        aviso crit "No se pudo leer la cola de auditoria"
    else
        MIN=$(echo "$COLA" | python3 -c 'import json,sys; print(int(json.load(sys.stdin)["mas_antiguo_min"]))')
        PEND=$(echo "$COLA" | python3 -c 'import json,sys; print(json.load(sys.stdin)["pendientes"])')
        [ "$MIN" -gt 5 ] && aviso crit "Auditoria sin publicar en MongoDB: $PEND eventos, el mas antiguo hace $MIN min (umbral 5)"
    fi
fi

# 4. Disco: alerta sobre 80 %, crítico sobre 90 %
for RUTA in / /var/lib/msc02 /var/backups/msc02; do
    [ -d "$RUTA" ] || continue
    USO=$(df --output=pcent "$RUTA" | tail -1 | tr -dc '0-9')
    if [ "$USO" -ge 90 ]; then aviso crit "Disco $RUTA al $USO %";
    elif [ "$USO" -ge 80 ]; then aviso warning "Disco $RUTA al $USO %"; fi
done

# 5. Memoria disponible bajo 15 %
LIBRE=$(awk '/MemAvailable/{a=$2}/MemTotal/{t=$2}END{print int(a*100/t)}' /proc/meminfo)
[ "$LIBRE" -lt 15 ] && aviso warning "Memoria disponible $LIBRE % (umbral 15 %)"

# 6. Certificado HTTPS con más de 14 días de vigencia
#    (lo administra el docente; si el servidor no llega a su propio dominio, se omite)
FIN=$(echo | timeout 10 openssl s_client -servername "$DOMINIO" -connect "$DOMINIO:443" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)
if [ -n "$FIN" ]; then
    DIAS=$(( ($(date -d "$FIN" +%s) - $(date +%s)) / 86400 ))
    [ "$DIAS" -lt 14 ] && aviso warning "Certificado vence en $DIAS dias"
fi

[ $ESTADO -eq 0 ] && logger -t msc02-vigilancia -p user.info "OK"
exit $ESTADO
