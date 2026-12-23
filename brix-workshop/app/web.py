"""Private Workshop file workflow API, reachable through the authenticated local proxy."""
import hmac
import ipaddress
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import Request, urlopen

from worker import FOLDERS, duplicate_groups

ASSETS = Path(__file__).with_name('static')
INPUTS = FOLDERS[:-1]
ACCESS_FILE = Path('/run/secrets/workshop_access')
SYNC_FILE = Path('/run/secrets/workshop_syncthing')


def usable_path(root, relative):
    parts = Path(relative).parts
    if not parts or parts[0] not in FOLDERS or any(p in ('.', '..') or p.startswith('.') for p in parts):
        raise ValueError('invalid file path')
    path = root.joinpath(*parts)
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError('file not found')
    return path


def valid_name(name):
    if not name or len(name.encode('utf-8')) > 180 or name.startswith('.') or name.endswith((' ', '.')):
        raise ValueError('invalid filename')
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name):
        raise ValueError('invalid filename')
    return name


def local_nas_address(server):
    address = ipaddress.IPv4Address(server)
    if address.is_loopback or address.is_multicast or address.is_unspecified or address.is_link_local:
        return False
    return address.is_private or address in ipaddress.IPv4Network('100.64.0.0/10')


def syncthing_api(config, path, method='GET', data=None):
    request = Request(os.environ.get('WORKSHOP_SYNCTHING_URL', 'http://brix-workshop-syncthing-1:8384') + '/rest/' + path, method=method,
                      headers={'X-API-Key': config['api_key'], 'Content-Type': 'application/json'},
                      data=json.dumps(data).encode() if data is not None else None)
    with urlopen(request, timeout=8) as response:
        body = response.read()
        return json.loads(body) if body else None


def sync_information(config):
    local = syncthing_api(config, 'system/status')['myID']
    folder = syncthing_api(config, 'config/folders/brix-workshop')
    shared = {device['deviceID'] for device in folder['devices']}
    connections = syncthing_api(config, 'system/connections')['connections']
    peers = [{'id': device['deviceID'], 'name': device['name'], 'shared': device['deviceID'] in shared,
              'connected': connections.get(device['deviceID'], {}).get('connected', False)}
             for device in syncthing_api(config, 'config/devices') if device['deviceID'] != local]
    return {'id': local, 'address': config['address'], 'peers': peers}


def pair_device(config, device_id, name):
    if not re.fullmatch(r'[A-Z2-7]{7}(?:-[A-Z2-7]{7}){7}', device_id):
        raise ValueError('invalid device ID')
    if device_id == syncthing_api(config, 'system/status')['myID']:
        raise ValueError('cannot pair with self')
    devices = syncthing_api(config, 'config/devices')
    if not any(d['deviceID'] == device_id for d in devices):
        device = syncthing_api(config, 'config/defaults/device')
        device.update(deviceID=device_id, name=name[:64] or 'PC', addresses=['dynamic'],
                      introducer=False, autoAcceptFolders=False)
        syncthing_api(config, 'config/devices', 'POST', device)
    folder = syncthing_api(config, 'config/folders/brix-workshop')
    if not any(d['deviceID'] == device_id for d in folder['devices']):
        syncthing_api(config, 'config/folders/brix-workshop', 'PATCH',
                      {'devices': folder['devices'] + [{'deviceID': device_id}]})


def start_web(workshop):
    access = json.loads(ACCESS_FILE.read_text(encoding='utf-8'))
    secret = access['token']

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            # File paths and credentials do not belong in access logs.
            pass

        def authorized(self):
            return hmac.compare_digest(self.headers.get('X-Workshop-Proxy-Token', ''), secret)

        def send_bytes(self, body, content_type='application/json; charset=utf-8', status=200):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, data, status=200):
            self.send_bytes(json.dumps(data, ensure_ascii=False).encode(), status=status)

        def reject(self, status, message):
            self.close_connection = True
            self.send_json({'error': message}, status)

        def db(self):
            conn = sqlite3.connect((workshop.state / 'queue.sqlite3').as_uri() + '?mode=ro', uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            return conn

        def status(self):
            with closing(self.db()) as db:
                jobs = [dict(row) for row in db.execute('''SELECT rel,bytes,mode,result,backed,error,archive_error,created
                    FROM jobs ORDER BY created DESC LIMIT 100''')]
                pending = db.execute('SELECT count(*) FROM jobs WHERE backed=0').fetchone()[0]
                duplicates = duplicate_groups(db)
            cfg = {}
            if workshop.cfg.is_file():
                cfg = json.loads(workshop.cfg.read_text(encoding='utf-8'))
            pending_bytes = sum(p.stat().st_size for p in workshop.pending.glob('*.bin') if p.is_file() and not p.is_symlink())
            return {'jobs': jobs, 'duplicates': duplicates, 'nas': {
                'configured': bool(cfg.get('username') and cfg.get('password')),
                'server': cfg.get('server', access.get('nas_host', '')),
                'share': cfg.get('share', 'BRIX-Archive'),
                'username': cfg.get('username', ''), 'pending': pending, 'pending_bytes': pending_bytes,
            }}

        def files(self):
            records = []
            for path in workshop.paths():
                try:
                    if path.resolve() != path.absolute():
                        continue
                    info = path.stat()
                    if stat.S_ISREG(info.st_mode):
                        records.append({'path': path.relative_to(workshop.sync).as_posix(), 'size': info.st_size, 'mtime': info.st_mtime})
                except OSError:
                    continue
            return sorted(records, key=lambda f: f['mtime'], reverse=True)[:500]

        def do_GET(self):
            if not self.authorized():
                return self.reject(403, 'Forbidden')
            url = urlsplit(self.path)
            static = {'/workshop': ('index.html', 'text/html; charset=utf-8'),
                      '/workshop/': ('index.html', 'text/html; charset=utf-8'),
                      '/workshop/app.js': ('app.js', 'application/javascript; charset=utf-8'),
                      '/workshop/style.css': ('style.css', 'text/css; charset=utf-8')}
            if url.path in static:
                file, kind = static[url.path]
                return self.send_bytes((ASSETS / file).read_bytes(), kind)
            try:
                if url.path == '/workshop/api/status':
                    return self.send_json(self.status())
                if url.path == '/workshop/api/sync':
                    return self.send_json(sync_information(json.loads(SYNC_FILE.read_text())))
                if url.path == '/workshop/api/files':
                    return self.send_json(self.files())
                if url.path == '/workshop/api/download':
                    relative = parse_qs(url.query).get('path', [''])[0]
                    path = usable_path(workshop.sync, relative)
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, 'rb') as stream:
                        info = os.fstat(stream.fileno())
                        if not stat.S_ISREG(info.st_mode):
                            raise ValueError('invalid file')
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/octet-stream')
                        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote(path.name, safe=''))
                        self.send_header('Content-Length', str(info.st_size))
                        self.send_header('X-Content-Type-Options', 'nosniff')
                        self.send_header('Cache-Control', 'no-store')
                        self.end_headers()
                        remaining = info.st_size
                        while remaining:
                            block = stream.read(min(1024 * 1024, remaining))
                            if not block:
                                self.close_connection = True
                                break
                            self.wfile.write(block)
                            remaining -= len(block)
                    return
            except (ValueError, OSError, sqlite3.Error):
                return self.reject(400, 'File or job information unavailable')
            return self.reject(404, 'Not found')

        def do_PUT(self):
            if not self.authorized():
                return self.reject(403, 'Forbidden')
            url = urlsplit(self.path)
            if url.path != '/workshop/api/upload':
                return self.reject(404, 'Not found')
            params = parse_qs(url.query)
            folder = params.get('folder', [''])[0]
            if folder not in INPUTS:
                return self.reject(400, 'Invalid destination')
            temp = None
            try:
                name = valid_name(params.get('name', [''])[0])
                size = int(self.headers['Content-Length'])
                if size < 0 or size > workshop.max_size:
                    return self.reject(413, 'File exceeds the 4 GiB limit')
                if shutil.disk_usage(workshop.sync).free <= workshop.reserve + size * 2:
                    return self.reject(507, 'Insufficient free space')
                base = workshop.sync / folder
                if base.is_symlink() or not base.is_dir():
                    raise ValueError('unsafe folder')
                temp = base / ('.' + uuid.uuid4().hex + '.partial')
                self.connection.settimeout(60)
                with temp.open('xb') as stream:
                    remaining = size
                    while remaining:
                        block = self.rfile.read(min(1024 * 1024, remaining))
                        if not block:
                            raise ValueError('incomplete upload')
                        stream.write(block)
                        remaining -= len(block)
                    stream.flush()
                    os.fsync(stream.fileno())
                dest = base / name
                try:
                    os.link(temp, dest)
                except FileExistsError:
                    original = Path(name)
                    dest = base / (original.stem + '--' + uuid.uuid4().hex[:8] + original.suffix)
                    os.link(temp, dest)
                self.send_json({'path': dest.relative_to(workshop.sync).as_posix()}, 201)
            except (ValueError, TypeError, KeyError, OSError):
                self.reject(400, 'Upload could not be completed')
            finally:
                if temp:
                    temp.unlink(missing_ok=True)

        def do_POST(self):
            if not self.authorized():
                return self.reject(403, 'Forbidden')
            path = urlsplit(self.path).path
            if path == '/workshop/api/sync':
                try:
                    size = int(self.headers['Content-Length'])
                    if not 0 < size <= 4096:
                        raise ValueError('invalid body')
                    data = json.loads(self.rfile.read(size))
                    pair_device(json.loads(SYNC_FILE.read_text()), data['id'].strip().upper(), data.get('name', '').strip())
                    return self.send_json({'paired': True})
                except (ValueError, TypeError, KeyError, OSError):
                    return self.reject(400, 'Device ID or connection could not be configured')
            if path != '/workshop/api/nas':
                return self.reject(404, 'Not found')
            temp = None
            try:
                size = int(self.headers['Content-Length'])
                if not 0 < size <= 16384:
                    raise ValueError('invalid body size')
                cfg = json.loads(self.rfile.read(size))
                server = cfg['server'].strip()
                share = cfg['share'].strip()
                username = cfg['username'].strip()
                password = cfg['password']
                if not local_nas_address(server) or not share or share in ('.', '..') or any(c in share for c in '/\\\r\n'):
                    raise ValueError('invalid NAS address')
                if not username or not isinstance(password, str) or not password or len(password) > 512:
                    raise ValueError('invalid credentials')
                if workshop.cfg.parent.is_symlink():
                    raise ValueError('unsafe configuration path')
                temp = workshop.cfg.parent / ('.' + uuid.uuid4().hex + '.json')
                with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as stream:
                    settings = dict(server=server, share=share, username=username, password=password, encrypt=True)
                    interfaces = os.environ.get('WORKSHOP_NAS_INTERFACES', '')
                    subnet = os.environ.get('WORKSHOP_NAS_SUBNET', '')
                    if interfaces and subnet:
                        network = ipaddress.IPv4Network(subnet, strict=False)
                        if network.is_private and ipaddress.IPv4Address(server) in network:
                            settings['interfaces'] = interfaces.split(',')
                            settings['lan_subnet'] = str(network)
                    json.dump(settings, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, workshop.cfg)
                self.send_json({'configured': True})
            except (ValueError, TypeError, KeyError, OSError):
                self.reject(400, 'NAS configuration could not be saved')
            finally:
                if temp:
                    temp.unlink(missing_ok=True)

    server = ThreadingHTTPServer((os.environ.get('WORKSHOP_WEB_HOST', '0.0.0.0'), int(os.environ['WORKSHOP_WEB_PORT'])), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name='workshop-web', daemon=True).start()
