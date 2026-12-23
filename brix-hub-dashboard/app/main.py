from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlparse

import psutil
import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, field_validator


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
SETTINGS_FILE = DATA_DIR / "settings.json"
ACCESS_FILE = Path("/run/secrets/workshop_access")
BRIX_NAME = os.getenv("BRIX_NAME", socket.gethostname())
STARTED_AT = time.monotonic()
MAC_PATTERN = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
HOST_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
last_wake_at = 0.0


class NasSettings(BaseModel):
    name: str = Field(default="NAS", min_length=1, max_length=40)
    host: str = Field(default="", max_length=253)
    mac: str = Field(default="", max_length=17)
    check_port: int = Field(default=5001, ge=1, le=65535)
    dsm_url: str = Field(default="", max_length=500)
    wol_broadcast: str = Field(default="192.168.1.255", max_length=45)

    @field_validator("name", "host", "mac", "dsm_url", "wol_broadcast", mode="before")
    @classmethod
    def trim_strings(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str) -> str:
        if value and not HOST_PATTERN.fullmatch(value):
            raise ValueError("호스트 이름 또는 IP 형식이 올바르지 않습니다.")
        return value

    @field_validator("mac")
    @classmethod
    def validate_mac(cls, value: str) -> str:
        if value and not MAC_PATTERN.fullmatch(value):
            raise ValueError("MAC 주소는 AA:BB:CC:DD:EE:FF 형식으로 입력하세요.")
        return value.upper().replace("-", ":")

    @field_validator("dsm_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if value:
            parsed = urlparse(value)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("DSM 주소는 http:// 또는 https://로 시작해야 합니다.")
        return value

    @field_validator("wol_broadcast")
    @classmethod
    def validate_broadcast(cls, value: str) -> str:
        try:
            ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError as exc:
            raise ValueError("브로드캐스트 주소는 IPv4 형식이어야 합니다.") from exc
        return value


app = FastAPI(
    title="BRIX Hub Dashboard",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def read_settings() -> NasSettings:
    try:
        return NasSettings.model_validate_json(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return NasSettings()


def write_settings(settings: NasSettings) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=DATA_DIR, encoding="utf-8", delete=False) as handle:
        json.dump(settings.model_dump(), handle, ensure_ascii=False, indent=2)
        temp_path = Path(handle.name)
    temp_path.replace(SETTINGS_FILE)


def percent(value: float) -> float:
    return round(value, 1)


def format_uptime(seconds: float) -> dict[str, int]:
    total = max(0, int(seconds))
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, _ = divmod(remainder, 60)
    return {"days": days, "hours": hours, "minutes": minutes}


def read_temperature() -> float | None:
    candidates = [
        Path("/host/sys/class/thermal/thermal_zone0/temp"),
        Path("/sys/class/thermal/thermal_zone0/temp"),
    ]
    candidates.extend(Path("/host/sys/class/hwmon").glob("hwmon*/temp*_input"))
    values: list[float] = []
    for path in candidates:
        try:
            raw = float(path.read_text(encoding="utf-8").strip())
            value = raw / 1000 if raw > 200 else raw
            if 0 < value < 120:
                values.append(value)
        except (OSError, ValueError):
            continue
    return round(max(values), 1) if values else None


async def tcp_probe(host: str, port: int) -> tuple[bool, float | None]:
    if not host:
        return False, None
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1.5)
        writer.close()
        await writer.wait_closed()
        return True, round((time.monotonic() - started) * 1000)
    except (OSError, asyncio.TimeoutError):
        return False, None


def system_metrics() -> dict[str, Any]:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "name": BRIX_NAME,
        "cpu_percent": percent(psutil.cpu_percent(interval=0.15)),
        "memory": {
            "percent": percent(memory.percent),
            "used_gb": round(memory.used / 1024**3, 1),
            "total_gb": round(memory.total / 1024**3, 1),
        },
        "disk": {
            "percent": percent(disk.percent),
            "used_gb": round(disk.used / 1024**3, 1),
            "total_gb": round(disk.total / 1024**3, 1),
        },
        "temperature_c": read_temperature(),
        "uptime": format_uptime(time.time() - psutil.boot_time()),
        "dashboard_uptime": format_uptime(time.monotonic() - STARTED_AT),
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


def require_owner(request: Request) -> dict:
    try:
        access = json.loads(ACCESS_FILE.read_text(encoding="utf-8"))
        if not isinstance(access, dict) or not all(isinstance(access.get(key), str) and access[key] for key in ("owner", "token")):
            raise ValueError("Incomplete access configuration")
    except (OSError, ValueError):
        raise HTTPException(503, "Workshop access is not configured")
    if request.headers.get("Tailscale-User-Login") != access.get("owner"):
        raise HTTPException(403, "Open Workshop through your private Tailscale connection")
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Unexpected request origin")
    return access


@app.api_route("/workshop", methods=["GET"])
@app.api_route("/workshop/{path:path}", methods=["GET", "PUT", "POST"])
async def workshop_proxy(request: Request, path: str = "", access: dict = Depends(require_owner)):
    """Use the existing private Tailscale origin without exposing another LAN port."""
    if request.method != "GET":
        if request.headers.get("X-Workshop-Action") != "1":
            raise HTTPException(403, "Missing Workshop action header")
    headers = {"X-Workshop-Proxy-Token": access["token"]}
    content = None
    if request.method != "GET":
        length = request.headers.get("content-length")
        if length is None or not length.isdigit():
            raise HTTPException(411, "File length required")
        if int(length) > 4 * 1024**3:
            raise HTTPException(413, "File too large")
        headers["Content-Length"] = length
        headers["Content-Type"] = request.headers.get("content-type", "application/octet-stream")
        content = request.stream()
    target = "http://127.0.0.1:3089" + request.url.path
    if request.url.query:
        target += "?" + request.url.query
    client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=None, write=None), trust_env=False)
    try:
        upstream = await client.send(client.build_request(request.method, target, headers=headers, content=content), stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "Workshop temporarily unavailable")

    async def close_upstream():
        await upstream.aclose()
        await client.aclose()

    reply_headers = {key: value for key, value in upstream.headers.items() if key.lower() in
                     {"content-type", "content-length", "content-disposition", "cache-control", "x-content-type-options"}}
    return StreamingResponse(upstream.aiter_raw(), status_code=upstream.status_code,
                             headers=reply_headers, background=BackgroundTask(close_upstream))


@app.get("/manifest.webmanifest")
async def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/service-worker.js")
async def service_worker() -> FileResponse:
    return FileResponse(STATIC_DIR / "service-worker.js", media_type="application/javascript")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/settings", dependencies=[Depends(require_owner)])
async def get_settings() -> NasSettings:
    return read_settings()


@app.put("/api/settings", dependencies=[Depends(require_owner)])
async def put_settings(settings: NasSettings) -> NasSettings:
    try:
        write_settings(settings)
    except OSError as exc:
        raise HTTPException(status_code=500, detail="설정을 저장하지 못했습니다.") from exc
    return settings


@app.get("/api/overview", dependencies=[Depends(require_owner)])
async def overview() -> dict[str, Any]:
    settings = read_settings()
    nas_online, latency_ms = await tcp_probe(settings.host, settings.check_port)
    return {
        "brix": system_metrics(),
        "nas": {
            "configured": bool(settings.host),
            "name": settings.name,
            "host": settings.host,
            "check_port": settings.check_port,
            "online": nas_online,
            "latency_ms": latency_ms,
            "dsm_url": settings.dsm_url,
            "wake_ready": nas_wake_ready(settings),
        },
        "updated_at": int(time.time()),
    }


def nas_wake_ready(settings: NasSettings) -> bool:
    if not settings.mac:
        return False
    local_macs = set()
    for path in Path("/sys/class/net").glob("*/address"):
        try:
            local_macs.add(path.read_text().strip().upper())
        except OSError:
            continue
    return settings.mac.upper() not in local_macs


@app.post("/api/nas/wake", dependencies=[Depends(require_owner)])
async def wake_nas() -> dict[str, str]:
    global last_wake_at
    settings = read_settings()
    if not settings.mac:
        raise HTTPException(status_code=400, detail="설정에서 NAS MAC 주소를 먼저 입력하세요.")
    if not nas_wake_ready(settings):
        raise HTTPException(status_code=400, detail="저장된 MAC은 BRIX 본체 주소입니다. NAS 유선랜 MAC으로 수정하세요.")
    now = time.monotonic()
    if now - last_wake_at < 15:
        raise HTTPException(status_code=429, detail="15초 뒤에 다시 시도하세요.")
    mac_bytes = bytes.fromhex(settings.mac.replace(":", ""))
    magic_packet = b"\xff" * 6 + mac_bytes * 16
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(magic_packet, (settings.wol_broadcast, 9))
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Wake-on-LAN 패킷 전송에 실패했습니다.") from exc
    last_wake_at = now
    return {"status": "sent"}


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
        port=int(os.getenv("DASHBOARD_PORT", "8080")),
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
