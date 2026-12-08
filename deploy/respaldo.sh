#!/usr/bin/env bash
# Respaldo de MSC-02: base (pg_dump) + documentos privados + manifiesto con hashes.
# Lo ejecuta msc02-respaldo.timer cada 15 minutos.
set -euo pipefail
cd /opt/msc02
CARPETA=/var/backups/msc02
mkdir -p "$CARPETA/frecuentes" "$CARPETA/diarios"

.venv/bin/python manage.py respaldo crear --carpeta "$CARPETA/frecuentes" > /dev/null
ULTIMO=$(ls -1d "$CARPETA"/frecuentes/*/ | tail -n 1)
date +%s > "$CARPETA/ultimo_ok"

# El primero de cada día (o si aún no hay copia de hoy) se guarda también como diario.
HOY=$(date +%Y%m%d)
if ! ls -d "$CARPETA"/diarios/"$HOY"-* > /dev/null 2>&1; then
    cp -a "$ULTIMO" "$CARPETA/diarios/"
    # Una vez al día se verifica la cadena de hashes de MongoDB y el informe queda con el respaldo.
    if grep -qE '^MONGO_URI=.+' /opt/msc02/.env; then
        DIARIO="$CARPETA/diarios/$(basename "$ULTIMO")"
        if ! .venv/bin/python manage.py verificar_auditoria > "$DIARIO/verificacion_auditoria.json" 2>&1; then
            logger -t msc02-vigilancia -p user.crit "La verificacion diaria de la auditoria en MongoDB encontro problemas"
        fi
    fi
fi

# Retención: frecuentes 48 horas, diarios 14 días.
find "$CARPETA/frecuentes" -mindepth 1 -maxdepth 1 -type d -mmin +2880 -exec rm -rf {} +
find "$CARPETA/diarios" -mindepth 1 -maxdepth 1 -type d -mtime +14 -exec rm -rf {} +

# Copia fuera del servidor (opcional): defina DESTINO_REMOTO en /opt/msc02/.respaldo_remoto
if [ -f /opt/msc02/.respaldo_remoto ]; then
    # shellcheck disable=SC1091
    . /opt/msc02/.respaldo_remoto
    rsync -a --delete "$CARPETA/" "$DESTINO_REMOTO"
fi
