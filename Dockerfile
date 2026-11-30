FROM python:3.12-slim

WORKDIR /app

# dependencies first: this layer is cached until requirements.txt changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# the database lives in the volume mounted at /data, not inside the image
ENV DB_PATH=/data/data.db
ENV PYTHONUNBUFFERED=1

EXPOSE 8000
CMD ["waitress-serve", "--listen=0.0.0.0:8000", "app:app"]
