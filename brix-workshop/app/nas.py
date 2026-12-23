"""Transfer a queued immutable snapshot to a dedicated SMB share."""
import errno
import fcntl
import ipaddress
import socket
import struct
import time
from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

def digest(stream):
    h = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        h.update(chunk)
    return h.hexdigest()

def key_for(rel, sha):
    return hashlib.sha256((rel + "\0" + sha).encode("utf-8")).hexdigest()

def safe_name(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(" .")[:75] or "file"

def archive_name(rel, sha):
    p = Path(rel)
    # Preserve a readable stem and extension; include full path+content identity.
    extension = p.suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,12}", p.suffix) else ""
    return safe_name(p.stem) + "--" + key_for(rel, sha) + extension

def publish(smb, local, remote, expected):
    """Never replace final file; verify remote bytes before acknowledging."""
    try:
        with smb.open_file(remote, "rb") as f:
            if digest(f) != expected:
                raise ValueError("existing archive has different hash")
        return
    except OSError as exc:
        if exc.errno != errno.ENOENT:
            raise
    tmp = remote + ".partial-" + uuid.uuid4().hex
    created = False
    try:
        with open(local, "rb") as src, smb.open_file(tmp, "xb") as dst:
            created = True
            shutil.copyfileobj(src, dst, 1024 * 1024)
        with smb.open_file(tmp, "rb") as f:
            if digest(f) != expected:
                raise ValueError("remote verification failed")
        # smbclient.rename does not replace an existing destination.
        smb.rename(tmp, remote)
    finally:
        if created:
            try:
                smb.remove(tmp)
            except OSError:
                pass

def interface_connection(address, timeout, server, interfaces):
    """Try only the explicitly configured local interfaces and SMB destination."""
    if address != (server, 445):
        raise OSError("destination outside NAS allowlist")
    last_error = None
    for interface in interfaces:
        connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            connection.settimeout(min(float(timeout or 8), 5))
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
            info = fcntl.ioctl(connection.fileno(), 0x8915, struct.pack("256s", interface.encode()[:15]))
            connection.bind((socket.inet_ntoa(info[20:24]), 0))
            connection.connect(address)
            return connection
        except OSError as exc:
            last_error = exc
            connection.close()
            time.sleep(1)
    raise OSError("NAS unreachable on configured interfaces") from last_error


@contextmanager
def session(cfg):
    import smbclient as smb
    server, share = cfg["server"], cfg["share"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", server) or not share or any(c in share for c in "/\\\r\n"):
        raise ValueError("invalid server/share")
    original_connection = socket.create_connection
    interfaces = cfg.get("interfaces", [])
    if interfaces:
        address = ipaddress.IPv4Address(server)
        subnet = cfg.get("lan_subnet")
        if subnet:
            network = ipaddress.IPv4Network(subnet, strict=False)
            if not network.is_private or address not in network:
                raise ValueError("interface routing requires a configured private NAS subnet")
        elif not address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified:
            raise ValueError("interface routing requires a private NAS address")
        if not isinstance(interfaces, list) or not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", i) for i in interfaces):
            raise ValueError("invalid NAS interfaces")

        def connect(address, timeout=8, source_address=None, **kwargs):
            return interface_connection(address, timeout, server, interfaces)

        socket.create_connection = connect
    try:
        smb.register_session(server, username=cfg["username"], password=cfg["password"],
                             connection_timeout=8, encrypt=cfg.get("encrypt", True))
        yield smb
    finally:
        socket.create_connection = original_connection


def remote_path(cfg, rel, sha):
    base = "\\\\" + cfg["server"] + "\\" + cfg["share"] + "\\BRIX-Archive"
    bucket = base + "\\" + safe_name(Path(rel).parts[0])
    return base, bucket, bucket + "\\" + archive_name(rel, sha)


def transfer(cfg, snapshot, rel, sha, metadata_path):
    base, bucket, remote = remote_path(cfg, rel, sha)
    with session(cfg) as smb:
        for directory in (base, bucket):
            try:
                smb.mkdir(directory)
            except OSError as exc:
                if exc.errno != errno.EEXIST:
                    raise
        publish(smb, snapshot, remote, sha)
        with open(metadata_path, "rb") as f:
            meta_sha = digest(f)
        publish(smb, metadata_path, remote + ".json", meta_sha)


def restore(cfg, rel, sha, destination):
    """Retrieve a verified archive version without modifying the original."""
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("restore destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _, _, remote = remote_path(cfg, rel, sha)
    partial = destination.parent / ("." + uuid.uuid4().hex + ".restore-partial")
    try:
        with session(cfg) as smb:
            with smb.open_file(remote + ".json", "rb") as stream:
                metadata = json.load(stream)
            if metadata.get("sha256") != sha or metadata.get("relative_path", rel) != rel:
                raise ValueError("archive metadata mismatch")
            with smb.open_file(remote, "rb") as source, partial.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
                output.flush()
                os.fsync(output.fileno())
        with partial.open("rb") as stream:
            if digest(stream) != sha:
                raise ValueError("restored file hash mismatch")
        if "bytes" in metadata and partial.stat().st_size != metadata["bytes"]:
            raise ValueError("restored file size mismatch")
        os.link(partial, destination)
    finally:
        partial.unlink(missing_ok=True)
    return metadata

if __name__ == "__main__":
    try:
        cfg = json.loads(Path(sys.argv[1]).read_text())
        transfer(cfg, sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
        print("verified")
    except Exception as exc:
        # Avoid accidentally logging credentials or SMB request internals.
        print(type(exc).__name__, file=sys.stderr)
        sys.exit(1)
