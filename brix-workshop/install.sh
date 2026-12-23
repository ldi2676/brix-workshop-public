#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd -- "$(dirname -- "$0")"
if (( EUID == 0 )); then
  echo "일반 SSH 계정으로 실행하세요. sudo로 설치하지 않습니다." >&2; exit 1
fi
command -v python3 >/dev/null
docker info >/dev/null
docker compose version
# Never adopt another project, mount an existing disk, or deploy in portfolio/dashboard.
[[ "$(basename "$PWD")" == brix-workshop ]] || { echo 'brix-workshop 디렉터리에서 실행해야 합니다.'; exit 1; }
for container in $(docker ps -aq --filter label=com.docker.compose.project=brix-workshop); do
  existing_dir="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$container")"
  [[ "$existing_dir" == "$PWD" ]] || { echo '다른 경로에서 실행 중인 Workshop 프로젝트가 있습니다. 기존 설치를 사용하세요.' >&2; exit 1; }
done
if [[ ! -e .env ]]; then
  sync_ip="$(tailscale ip -4 2>/dev/null | head -n1 || true)"
  [[ "$sync_ip" =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+$ ]] || {
    echo 'Tailscale에 로그인하고 연결을 확인한 다음 설치하세요.' >&2; exit 1;
  }
  printf 'WORK_UID=%s\nWORK_GID=%s\nSYNC_IP=%s\n' "$(id -u)" "$(id -g)" "$sync_ip" > .env
fi
chmod 600 .env
if df -Pk . | awk 'NR==2 {exit !($4 >= 25*1024*1024)}'; then :; else
  echo '최소 25GiB 여유 공간이 필요합니다.' >&2; exit 1
fi
for d in data data/sync data/state data/private data/private/nas data/syncthing; do
  [[ ! -L "$d" ]] || { echo "심볼릭 링크 거부: $d"; exit 1; }
  mkdir -p "$d"
done
chmod 700 data data/private data/private/nas data/state data/syncthing data/sync
for f in 00_SHARED 01_SORT 02_MP3 03_MP4_720P 04_JPG 05_RESULTS; do
  [[ ! -L "data/sync/$f" ]] || exit 1
  mkdir -p "data/sync/$f"
done
docker compose config --quiet
if [[ ! -f data/private/syncthing-initialized ]]; then
  if [[ -n "$(docker compose ps -q syncthing)" ]]; then
    echo 'Syncthing 이미 실행 중: 초기 설정을 덮어쓰지 않습니다.' >&2; exit 1
  fi
  if [[ -f data/syncthing/config/config.xml && ! -f data/private/syncthing-login.txt ]]; then
    echo '기존 Syncthing 설정이 발견되어 설치를 중지합니다.' >&2; exit 1
  fi
  if [[ ! -f data/private/syncthing-login.txt ]]; then
    python3 - <<'PYCODE' > data/private/syncthing-login.txt
import secrets
print(secrets.token_urlsafe(24))
PYCODE
  fi
  docker compose pull syncthing
  docker compose run --rm --no-deps -T syncthing generate --home=/var/syncthing/config --no-port-probing --gui-user=workshop --gui-password=- < data/private/syncthing-login.txt
  python3 setup-syncthing.py data/syncthing/config/config.xml
  touch data/private/syncthing-initialized
fi
python3 configure-access.py
docker compose build worker
docker compose up -d
docker compose ps
echo
echo "설치 위치: $PWD"
echo "워크스페이스: $PWD/data/sync"
echo "Syncthing GUI: localhost:3087 (SSH 터널 필요)"
echo "동기화 주소: tcp://$(sed -n 's/^SYNC_IP=//p' .env):3088"
echo "로그인: workshop / 비밀번호는 bash workshop.sh login 으로 확인"
echo "다음: bash workshop.sh nas (NAS 설정), bash workshop.sh demo (기능 확인)"
