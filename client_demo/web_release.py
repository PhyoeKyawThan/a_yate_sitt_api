"""Run the private preview from the standalone API repo and a pinned Expo build."""
import argparse
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import zipfile

from dotenv import load_dotenv
import psycopg


MAX_BYTES = 32 * 1024 * 1024
REQUIRED = {"index.html", "favicon.ico", "assets/demo-cup.png"}


def allowed(name):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name or "\\" in name
            or any(part.startswith(".") for part in path.parts)):
        return False
    return (name in REQUIRED or (path.parts[0] == "assets" and path.suffix in {".png", ".ttf"})
            or (path.parts[0] == "_expo" and path.suffix == ".js"))


def package(root):
    """Only publish web assets. Reject unexpected files, symlinks and source maps."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for file in sorted(root.rglob("*")):
            if file.is_symlink():
                raise ValueError("Symlinks are not allowed in the web release.")
            name = file.relative_to(root).as_posix()
            if file.is_dir() or name == "metadata.json":
                continue
            if not allowed(name):
                raise ValueError(f"Unexpected web asset: {name}")
            archive.writestr(zipfile.ZipInfo(name), file.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def unpack(data, digest, root):
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Unexpected web release size or digest.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        if (not REQUIRED.issubset(names) or not any(n.startswith("_expo/") for n in names)
                or not all(map(allowed, names)) or len(names) != len(archive.infolist())
                or sum(i.file_size for i in archive.infolist()) > MAX_BYTES):
            raise ValueError("Invalid web release contents.")
        for name in names:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(archive.read(name))


def database():
    conn = psycopg.connect(os.environ["DATABASE_URL"], sslmode="require", connect_timeout=10)
    if conn.execute("SELECT current_user").fetchone() != ("ays_demo",):
        conn.close()
        raise ValueError("Only the private demo login can manage web releases.")
    return conn


def publish(root):
    data = package(root)
    digest = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory() as folder:
        unpack(data, digest, Path(folder))
    name = f"web-release/{digest}.zip"
    with database() as conn:
        conn.execute("INSERT INTO ays_demo.client_demo_demoupload (name, content) VALUES (%s, %s) "
                     "ON CONFLICT (name) DO NOTHING", (name, data))
        if fetch(conn, digest) != data:
            raise ValueError("Web release read-back failed.")
    return digest


def fetch(conn, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid web release digest.")
    row = conn.execute("SELECT content FROM ays_demo.client_demo_demoupload "
                       "WHERE name = %s AND octet_length(content) <= %s",
                       (f"web-release/{digest}.zip", MAX_BYTES)).fetchone()
    if not row:
        raise ValueError("Pinned web release missing.")
    return bytes(row[0])


def serve():
    load_dotenv("/etc/secrets/demo.env", interpolate=False)
    digest = os.environ["DEMO_WEB_SHA256"]
    with database() as conn:
        data = fetch(conn, digest)
    folder = Path(tempfile.mkdtemp(prefix="ays-web-"))
    unpack(data, digest, folder)
    os.environ.update(DEMO_WEB_EXPORT=str(folder), DJANGO_SETTINGS_MODULE="config.render_demo")
    from django.core.management import execute_from_command_line
    execute_from_command_line(["manage.py", "prepare_client_demo"])
    os.execv(sys.executable, [sys.executable, "-m", "gunicorn", "client_demo.wsgi:application",
                              "--bind", f"0.0.0.0:{int(os.environ.get('PORT', 10000))}",
                              "--workers", "1", "--threads", "4", "--timeout", "60"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", type=Path, metavar="EXPO_DIST")
    args = parser.parse_args()
    if args.publish:
        print(publish(args.publish))
    else:
        serve()
