import json
import logging
import os
import socket
import sys
import boto3
import psycopg2
from flask import Flask, jsonify, request

class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "instance": os.getenv("INSTANCE_ID", socket.gethostname()),
            "msg": record.getMessage(),
        }
        return json.dumps(payload, ensure_ascii=False)

handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[handler])
log = logging.getLogger("festival-api")

app = Flask(__name__)

DB_CFG = {
    "dbname": os.getenv("POSTGRES_DB", "festival_db"),
    "user": os.getenv("POSTGRES_USER", "festival_user"),
    "password": os.getenv("POSTGRES_PASSWORD", "festival_pass_local"),
    "host": os.getenv("POSTGRES_HOST", "db"),
    "port": int(os.getenv("POSTGRES_PORT", "5432")),
}
S3_ENDPOINT = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
S3_ACCESS_KEY = os.getenv("MINIO_ROOT_USER", "minioadmin")
S3_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "minioadmin123")
S3_BUCKET = os.getenv("MINIO_BUCKET", "posters")

s3 = boto3.client(
    "s3",
    endpoint_url=S3_ENDPOINT,
    aws_access_key_id=S3_ACCESS_KEY,
    aws_secret_access_key=S3_SECRET_KEY,
)

def ensure_schema():
    with psycopg2.connect(**DB_CFG) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    poster_key TEXT NOT NULL
                );
                """
            )
        conn.commit()

@app.get("/health")
def health():
    try:
        with psycopg2.connect(**DB_CFG, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
        s3.head_bucket(Bucket=S3_BUCKET)
        return jsonify({"status": "ok", "instance": os.getenv("INSTANCE_ID", "api")}), 200
    except Exception as exc:
        log.error(f"healthcheck_failed error={exc}")
        return jsonify({"status": "degraded"}), 503

@app.get("/entries")
def list_entries():
    ensure_schema()
    with psycopg2.connect(**DB_CFG) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, poster_key FROM entries ORDER BY id DESC;")
            rows = [{"id": r[0], "title": r[1], "poster_key": r[2]} for r in cur.fetchall()]
    log.info(f"listed_entries count={len(rows)}")
    return jsonify({"entries": rows}), 200

@app.post("/entries")
def create_entry():
    ensure_schema()
    title = request.form.get("title", "Без названия")
    file = request.files.get("poster")
    if not file:
        return jsonify({"error": "Нужен файл poster"}), 400
    key = file.filename
    s3.upload_fileobj(file, S3_BUCKET, key)
    with psycopg2.connect(**DB_CFG) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO entries (title, poster_key) VALUES (%s, %s) RETURNING id;",
                (title, key),
            )
            entry_id = cur.fetchone()[0]
        conn.commit()
    log.info(f"entry_created id={entry_id} key={key}")
    return jsonify({"id": entry_id, "title": title, "poster_key": key}), 201

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)