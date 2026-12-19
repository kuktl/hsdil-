FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENVIRONMENT=production \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

RUN useradd --create-home haldi && chown -R haldi /app
USER haldi

EXPOSE 8080
# Migrations run once per deploy (scripts/deploy.py), not on every start: several servers
# starting together must not change the database at the same time. run.py refuses to start
# if the database is behind.
CMD ["python", "run.py"]
