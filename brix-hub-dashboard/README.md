# BRIX HUB Dashboard

The dashboard provides the private HTTP origin for Workshop as well as the host and NAS status page. It uses Tailscale Serve for authenticated access to Workshop and its settings/status APIs, and forwards file requests to the worker on localhost. Use the same Tailscale user that configured Workshop; the `/health` endpoint is available locally for diagnostics.

Setup:

1. Complete the Workshop installation in the adjacent `brix-workshop` folder.
2. Run `docker compose up -d --build` from this directory.
3. Configure the private HTTPS origin as described in the root README. Visit `/workshop/` to use the workspace.

The dashboard stores its settings in the `dashboard-data` Docker volume. Configure the NAS IP and wake-on-LAN MAC in the dashboard settings if needed. The MAC must be the NAS's own physical network interface, and the broadcast address must match the local network.

Runtime settings are generated locally.
