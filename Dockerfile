FROM python:3.11-slim

WORKDIR /app

# Instalar dependencias de sistema
RUN apt-get update && apt-get install -y \
    git \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Copiar los archivos del proyecto
COPY requirements.txt .
COPY *.py .
COPY .env .

# Crear directorio templates
RUN mkdir -p templates

# Instalar dependencias de Python
RUN pip install --no-cache-dir -r requirements.txt

# Configuración de variables de entorno
ENV PYTHONUNBUFFERED=1

# Exponer el puerto para la interfaz web
EXPOSE 5555

# Script de inicio: ejecuta ambos bots (reiniciándolos si se caen) y la interfaz web
COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh

# Marca el contenedor como unhealthy si un bot se cae
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 CMD ["python", "healthcheck.py"]

# Ejecutar el script de inicio
CMD ["/app/start.sh"]