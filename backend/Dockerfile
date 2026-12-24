FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml ./
COPY app ./app
COPY agent ./agent
COPY tools ./tools
COPY db ./db
COPY evals ./evals
COPY migrations ./migrations
COPY alembic.ini ./
RUN pip install --no-cache-dir ".[gemini,groq]"
RUN useradd --create-home app && chown -R app /app
USER app
EXPOSE 8000
# Apply migrations, then serve. One worker: runs execute in-process (see app/runs.py).
# PORT is set by hosts like Render; 8000 otherwise.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
