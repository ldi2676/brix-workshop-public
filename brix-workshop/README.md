# Workshop worker and synchronization

See the root README for installation. The worker watches the six folders under `data/sync`. It records jobs and current file hashes in `data/state/queue.sqlite3`. Each staged original remains available until encrypted SMB backup has been verified.

- Normal web usage: open `/workshop/` on the private dashboard.
- Use the PC synchronization tab to copy the server device ID and connection address, register the other device ID, and accept the shared folder in the other Syncthing client.
- Choose a new directory on the client, rather than an existing folder full of unrelated data.
- Set up one dedicated private NAS SMB share and a limited read/write account in the NAS UI. The NAS backup tab stores these settings locally and uploads into `BRIX-Archive`, grouped by input folder.
- Optional explicit interface retry: set `WORKSHOP_NAS_SUBNET` (the private NAS LAN subnet) and `WORKSHOP_NAS_INTERFACES` (comma-separated Linux interface names) in `.env` before recreating the worker. Leave both empty on a typical system.

Operations:

```bash
bash workshop.sh status
bash workshop.sh logs
bash workshop.sh demo
bash workshop.sh stop
bash workshop.sh start
```

To restore a specific archive version, read the archived file's companion JSON from the NAS. Pass `relative_path` and `sha256` to `bash workshop.sh restore '<relative-path>' '<sha256>'`. The worker verifies the metadata and remote bytes before writing a new copy in `05_RESULTS/Restored`. An existing output is never overwritten.

The containers use `unless-stopped`. If Tailscale IP assignment races Docker at system startup, the `recover-syncthing-on-boot.sh` helper can restore the failed endpoint after the address is available using a user-owned boot job. See its source before enabling it.

The live-test scripts are opt-in. Use a separate installation containing only synthetic files for peer tests. Keep the generated data directory, .env, and backups private.
