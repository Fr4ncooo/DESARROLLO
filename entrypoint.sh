#!/bin/sh
set -e

# El plan gratuito de Render no ofrece "pre-deploy command": las migraciones se aplican al iniciar.
python manage.py migrate --noinput

if [ "$CACHE_EN_BD" = "True" ]; then
    python manage.py createcachetable
fi

# Crea o actualiza los usuarios y datos de prueba (claves desde variables secretas de Render).
# Es idempotente: si el usuario ya existe, solo se actualiza su contraseña.
if [ "$ERP_CREAR_USUARIOS_INICIALES" = "True" ]; then
    python manage.py crear_usuarios_demo
fi

exec gunicorn DESARROLLO.wsgi:application \
    --bind "0.0.0.0:${PORT:-10000}" \
    --workers "${WEB_CONCURRENCY:-2}" --threads 4 --timeout 60 \
    --access-logfile -
