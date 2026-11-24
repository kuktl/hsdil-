# How to run the Haldi backend on any hosting service (Google Cloud Run, AWS, DigitalOcean, Render…).
#   Build:  docker build -t haldi-backend .
#   Run:    docker run -p 8080:8080 --env-file .env.production haldi-backend
# Settings come from environment variables (the same names as in .env.example), never from a file
# inside the image. On start it applies database changes (migrations), then starts the server.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENVIRONMENT=production \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Don't run as the all-powerful root user.
RUN useradd --create-home haldi && chown -R haldi /app
USER haldi

EXPOSE 8080
CMD ["sh", "-c", "python -m alembic upgrade head && python run.py"]
