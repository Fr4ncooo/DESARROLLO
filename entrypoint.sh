#!/bin/sh
set -e

python manage.py migrate --noinput

if [ "$CACHE_EN_BD" = "True" ]; then
    python manage.py createcachetable
fi

# Solo para la primera puesta en marcha: crea los usuarios y datos de prueba (claves desde secretos)
if [ "$ERP_CREAR_USUARIOS_INICIALES" = "True" ]; then
    python manage.py crear_usuarios_demo
fi

exec gunicorn DESARROLLO.wsgi:application \
    --bind "0.0.0.0:${PORT:-8080}" \
    --workers 2 --threads 4 --timeout 60 \
    --access-logfile -
