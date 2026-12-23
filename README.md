# BRIX Workshop

[한국어 설치 및 사용 안내](README.ko.md)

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

The worker and dashboard HTTP listeners bind only to localhost. Workshop and the dashboard's private settings and status APIs authenticate the Tailscale owner identity forwarded by Serve. The worker uses a private local proxy token. NAS credentials and Syncthing API keys are generated or entered locally. A private LAN, trusted devices, and configured Tailscale access are assumed. Use Tailscale Serve, with Funnel disabled.

## Install

Requirements: Linux on x86-64, Docker Engine with Compose, Python 3, an authenticated Tailscale client, FFmpeg dependencies downloadable by Docker, and at least 25 GiB free space. Run as a regular Linux user permitted to use Docker. Local TCP ports 8080, 3087, 3089 and Tailscale TCP port 3088 must be available. Use a dedicated test or home server without an existing BRIX installation.

```bash
git clone https://github.com/ldi2676/brix-workshop-public.git
cd brix-workshop-public
tailscale status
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

On a host with an existing Serve configuration, select an unused HTTPS port or integrate the dashboard using an available route. Visit the HTTPS URL displayed by Serve and append `/workshop/`. Connect your client to the same tailnet using the user identity that configured the server.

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

### First run

From `brix-workshop`, run `bash workshop.sh demo`. A synthetic text file appears in `01_SORT`. Within roughly 1–2 minutes, its classified copy should appear in `05_RESULTS/Documents`. Check the job list or run `bash workshop.sh status`. To try a conversion, upload a short WAV or MP4 using the appropriate job type. To try deduplication, upload two files with identical bytes under different names and open the duplicate tab.

### NAS backup and restore

Create a dedicated SMB3 share and a restricted read/write NAS account. Enter the NAS IPv4 address, share name and credentials under **NAS 백업** or run `bash workshop.sh nas`. SMB encryption must be available. The worker queues snapshots when the NAS is unavailable and retries; after successful verification, the `backed` status becomes complete. To restore a version, read its `relative_path` and `sha256` from the adjacent archive JSON and run:

```bash
cd brix-workshop
bash workshop.sh restore '00_SHARED/example.txt' '<64-character-sha256>'
```

The verified copy appears in `05_RESULTS/Restored`. Existing files are preserved. The SHA-256 argument must be the actual lowercase hash from the archive metadata.

## Tests

Run the unit suite in the worker container image:

```bash
cd brix-workshop
docker compose build worker
docker run --rm --network none \
  -v "$PWD:/project:ro" -w /project \
  brix-workshop-worker:latest python -B -m unittest discover -s tests -v
cd ../brix-hub-dashboard
docker compose build dashboard
docker run --rm --network none \
  -v "$PWD:/project:ro" -w /project \
  brix-hub-dashboard-dashboard:latest python -B -m unittest discover -s tests -v
cd ../brix-workshop
```

The opt-in live tests use disposable Syncthing and encrypted Samba containers. They generate synthetic fixtures. The live Syncthing test requires the installed Workshop's input workspace to contain only test files, and refuses to add a temporary peer when a real device is registered.

```bash
python3 tests/live_sync_test.py
docker build -t brix-workshop-smb-test:local tests/smb-fixture
python3 tests/live_smb_test.py
```

Unit and live tests cover original preservation, duplicate detection, media conversion, bidirectional peer synchronization, SMB retry, remote hash verification and restore. See the component READMEs for operational details. Tests use synthetic files and disposable test containers.

Private runtime files belong in local data directories and are excluded from the repository. Keep `.env`, `data/`, Syncthing IDs and keys, and NAS credentials private. The repository can be public while the deployed dashboard and data remain private.
