#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/bin:/usr/sbin:/bin:/sbin
container=brix-workshop-syncthing-1
network=brix-workshop_default

# Docker can lose the network endpoint when its Tailscale port cannot bind.
# Repair only that boot failure, preserving intentional stops and the container.
for ((attempt=0; attempt<60; attempt++)); do
    if details=$(docker inspect --format '{{.State.Status}}|{{.State.Error}}' "$container" 2>/dev/null); then
        break
    fi
    sleep 5
done
[[ -n ${details:-} ]] || { echo 'Docker or Syncthing unavailable'; exit 1; }

case "$details" in
    'exited|'*'failed to bind host port '*':3088/tcp: cannot assign requested address'*) ;;
    *) exit 0 ;;
esac

sync_ip=$(docker inspect --format '{{with index .HostConfig.PortBindings "22000/tcp"}}{{(index . 0).HostIp}}{{end}}' "$container")
[[ -n $sync_ip ]] || { echo 'Syncthing bind address unavailable'; exit 1; }
for ((attempt=0; attempt<60; attempt++)); do
    if ip -4 -o addr show dev tailscale0 2>/dev/null | awk -v addr="$sync_ip" '$4 == addr "/32" {found=1} END {exit !found}'; then
        break
    fi
    sleep 5
done
(( attempt < 60 )) || { echo 'Tailscale bind address did not become available'; exit 1; }

# Recheck after waiting so a manual stop or repair takes precedence.
[[ $(docker inspect --format '{{.State.Status}}|{{.State.Error}}' "$container") == "$details" ]] || exit 0
docker start "$container"
if [[ $(docker inspect --format '{{with index .NetworkSettings.Networks "brix-workshop_default"}}{{.EndpointID}}{{end}}' "$container") == '' ]]; then
    docker network connect --alias syncthing --alias "$container" "$network" "$container"
fi
for ((attempt=0; attempt<12; attempt++)); do
    if curl -fsS --max-time 3 http://127.0.0.1:3087/rest/noauth/health >/dev/null; then
        echo 'Syncthing network and health restored'
        exit 0
    fi
    sleep 5
done
echo 'Syncthing recovery did not pass its host health check'
exit 1
