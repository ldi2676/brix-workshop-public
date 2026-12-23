"""Create private credentials locally for the Workshop HTTP proxy and Syncthing API."""
import json
import os
import secrets
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path(__file__).resolve().parent
private = root / "data/private"
private.mkdir(parents=True, exist_ok=True, mode=0o700)
os.chmod(private, 0o700)

def write_new(path, value, mode):
    if path.exists():
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, mode)

try:
    status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
    if status.get("BackendState") != "Running":
        raise ValueError("Tailscale is not connected")
    owner = status["User"][str(status["Self"]["UserID"])]["LoginName"]
    address = next(line.split("=", 1)[1] for line in (root / ".env").read_text().splitlines() if line.startswith("SYNC_IP="))
    key = ET.parse(root / "data/syncthing/config/config.xml").findtext("gui/apikey")
    if not owner or not key:
        raise ValueError("Required configuration is missing")
except (OSError, ValueError, KeyError, StopIteration, subprocess.CalledProcessError, ET.ParseError) as exc:
    raise SystemExit("Connect Tailscale and initialize Syncthing before configuring Workshop.") from exc

# The parent directory is private. The proxy token file must be readable by the
# non-root dashboard container UID when it is mounted directly as a file.
write_new(private / "workshop-access.json", {
    "owner": owner,
    "token": secrets.token_urlsafe(48),
    "nas_host": os.environ.get("WORKSHOP_NAS_HOST", ""),
}, 0o644)
write_new(private / "workshop-syncthing.json", {
    "api_key": key,
    "address": f"tcp://{address}:3088",
}, 0o600)
print("Private Workshop access configured.")
