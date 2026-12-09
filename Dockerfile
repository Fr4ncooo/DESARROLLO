FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Usuario sin privilegios: el contenedor no corre como root
RUN useradd --create-home --uid 10001 appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# La clave de esta línea es un valor temporal solo para el build; no queda en la imagen.
# La clave real llega en tiempo de ejecución como variable de entorno de Render.
RUN DJANGO_SECRET_KEY=valor-temporal-de-build python manage.py collectstatic --noinput \
    && chmod +x entrypoint.sh \
    && chown -R appuser:appuser /app

USER appuser
# Render enruta el tráfico al puerto de la variable PORT (por defecto 10000)
EXPOSE 10000
CMD ["./entrypoint.sh"]
