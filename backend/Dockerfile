# Build from the project folder: docker build -f backend/Dockerfile .
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/backend
COPY backend/pyproject.toml ./
RUN python - <<'PY' > /tmp/req.txt && pip install -r /tmp/req.txt
import tomllib
print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"]))
PY
COPY backend/ ./
COPY dataset/ESTARA_DEMO_DATA /srv/dataset/ESTARA_DEMO_DATA
COPY dataset/knowledge /srv/dataset/knowledge
RUN useradd --system --uid 10001 estara && mkdir -p /srv/storage && chown estara /srv/storage
ENV DATASET_DIR=/srv/dataset/ESTARA_DEMO_DATA STORAGE_DIR=/srv/storage PORT=8080
USER estara
EXPOSE 8080
CMD ["./start.sh"]
