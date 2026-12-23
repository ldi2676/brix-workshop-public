#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$0")"
case "${1:-help}" in
  login) echo 'user: workshop'; cat data/private/syncthing-login.txt;;
  nas) python3 configure-nas.py;;
  restore)
    [[ $# == 3 ]] || { echo 'Usage: bash workshop.sh restore <relative-path> <sha256>' >&2; exit 1; }
    docker compose exec -T worker python - "$2" "$3" <<'PYCODE'
import json
import re
import sys
from pathlib import Path, PurePosixPath
from nas import restore
from worker import FOLDERS

relative, sha = sys.argv[1:]
source = PurePosixPath(relative)
if (source.is_absolute() or len(source.parts) < 2 or source.parts[0] not in FOLDERS
        or any(part.startswith('.') for part in source.parts)
        or str(source) != relative or not re.fullmatch(r'[0-9a-f]{64}', sha)):
    raise SystemExit('Invalid relative path or SHA-256')
root = Path('/data')
destination = root / 'sync' / '05_RESULTS' / 'Restored' / (sha[:16] + '--' + source.name)
if destination.parent.resolve() != destination.parent:
    raise SystemExit('Restore directory must not contain symlinks')
archive_config = json.loads((root / 'private' / 'nas.json').read_text())
restore(archive_config, relative, sha, destination)
print('Verified restore:', destination.relative_to(root / 'sync'))
PYCODE
    ;;
  wake) python3 - <<'PYCODE'
import json,socket,re
from pathlib import Path
cfg=json.loads(Path("data/private/nas/wol.json").read_text())
mac=bytes.fromhex(re.sub("[:-]","",cfg["mac"]))
assert len(mac)==6
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
    sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
    for _ in range(3):
        sock.sendto(b"\xff"*6+mac*16,(cfg["broadcast"],9))
print("WOL 전송 완료. 실제 부팅 여부는 NAS에서 확인하세요.")
PYCODE
  ;;
  status) docker compose ps; python3 - <<'PYCODE'
import sqlite3
from pathlib import Path
p=Path("data/state/queue.sqlite3")
if p.exists():
    db=sqlite3.connect(f"file:{p}?mode=ro",uri=True)
    for r in db.execute("SELECT result,backed,count(*) FROM jobs GROUP BY result,backed"):
        print("작업:",r[0],"NAS 백업:", "완료" if r[1] else "대기", "개수:",r[2])
    for r in db.execute("SELECT rel,error FROM jobs WHERE result='failed' ORDER BY created DESC LIMIT 10"):
        print("실패:",*r)
else:
    print("작업 DB 초기화 대기 중")
PYCODE
    du -sh data/state/pending 2>/dev/null || true; df -h .;;
  demo) python3 - <<'PYCODE'
from pathlib import Path
p=Path("data/sync/01_SORT/BRIX-DEMO.txt")
try:
    with p.open("x") as f: f.write("BRIX Workshop test\n")
except FileExistsError:
    print("기존 예제 유지")
print("약 1~2분 뒤 05_RESULTS/Documents 에 복사본이 생성됩니다.")
PYCODE
  ;;
  logs) docker compose logs --tail=80 worker syncthing;;
  start) docker compose up -d;;
  stop) docker compose stop;;
  help|*) echo 'bash workshop.sh {login|nas|restore <relative-path> <sha256>|wake|status|demo|logs|start|stop}';;
esac
