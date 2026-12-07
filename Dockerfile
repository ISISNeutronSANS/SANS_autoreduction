FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY sans_service ./sans_service
RUN pip install --no-cache-dir '.[nexus]'
ENV DATA_DIR=/data OUTPUT_DIR=/reduced DATABASE_PATH=/state/sans-service.sqlite3
EXPOSE 8000
CMD ["uvicorn", "sans_service.api:app", "--host", "0.0.0.0", "--port", "8000"]
