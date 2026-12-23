# BRIX Workshop

A self-hosted file workspace for a small Linux home server. Submit a file from the private web interface or a Syncthing folder, let the worker process it, and retrieve the result from any paired device. Original inputs are retained.

개인 서버에서 파일 동기화, 분류, 중복 검출, 미디어 변환 및 NAS 백업을 자동화하는 프로젝트입니다.

## Features

- Private browser upload and downloads through Tailscale Serve.
- Two-way Syncthing file synchronization with device pairing in the web UI.
- Automatic classification into documents, images, audio, video, archives, and other files.
- SHA-256 duplicate groups and CSV reports; no automatic file deletion.
- FFmpeg conversions to MP3, H.264 MP4 (maximum 1280×720), and JPEG (maximum long edge 1920px).
- SQLite-backed job queue and local snapshots. NAS backups use encrypted SMB3, verify remote bytes before acknowledging, and preserve file versions.
- NAS restore verifies metadata and SHA-256 before publishing the restored file.

## Architecture

| Component | Role |
|---|---|
| Syncthing | Synchronizes the workspace among approved devices |
| Workshop worker | File processing, duplicate checks, backup queue, private API |
| Dashboard | Tailscale HTTPS origin and authenticated Workshop UI |

The worker and dashboard HTTP listeners bind only to localhost. The dashboard authenticates the Tailscale owner identity forwarded by Serve and uses a private local proxy token. NAS credentials and Syncthing API keys are generated or entered locally. A private LAN, trusted devices, and configured Tailscale access are assumed.

## Install

Requirements: Linux on x86-64, Docker Engine with Compose, Python 3, an authenticated Tailscale client, FFmpeg dependencies downloadable by Docker, and at least 25 GiB free space.

```bash
cd brix-workshop
bash install.sh
cd ../brix-hub-dashboard
docker compose up -d --build
```

Configure Tailscale Serve for the local dashboard. On a new dedicated host:

```bash
sudo tailscale serve --bg http://127.0.0.1:8080
tailscale serve status
```

On a host with an existing Serve configuration, select an unused HTTPS port or integrate the dashboard using an available route. Visit the HTTPS URL displayed by Serve and append `/workshop/`. Connect your client to the same tailnet.

## Use

Choose a job type, select files, and press **작업 시작**. The input is staged after it has remained unchanged for about 40 seconds. Download results from **파일 및 결과물**. Select **PC 동기화** to register a Syncthing device, or **NAS 백업** to configure the dedicated SMB share.

| Folder | Purpose |
|---|---|
| 00_SHARED | Shared files and NAS backup |
| 01_SORT | Classify and copy files |
| 02_MP3 | Extract/convert audio |
| 03_MP4_720P | Convert video |
| 04_JPG | Convert images |
| 05_RESULTS | Generated results, duplicate reports, restored files |

The browser upload limit is 4 GiB per file. Local pending snapshots are retained before NAS acknowledgment, subject to the configured spool and disk reserve. Syncthing deletions propagate across paired PCs, while NAS archive versions are kept separately.

## Tests

Run the unit suite in the worker container image:

```bash
cd brix-workshop
docker compose build worker
docker run --rm --network none \
  -v "$PWD:/project:ro" -w /project \
  brix-workshop-worker:latest python -B -m unittest discover -s tests -v
```

The opt-in live tests use disposable Syncthing and encrypted Samba containers. They generate synthetic fixtures. The live Syncthing test requires the installed Workshop's input workspace to contain only test files, and refuses to add a temporary peer when a real device is registered.

```bash
python3 tests/live_sync_test.py
docker build -t brix-workshop-smb-test:local tests/smb-fixture
python3 tests/live_smb_test.py
```

Unit and live tests cover original preservation, duplicate detection, media conversion, bidirectional peer synchronization, SMB retry and remote hash verification. See the component READMEs for operational details.

Private runtime files belong in local data directories and are excluded from the repository.
