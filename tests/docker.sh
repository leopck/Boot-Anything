#!/bin/bash
# Run as root on a disposable Linux host with Docker, curl, iproute2 and smbclient.
set -euo pipefail
server=http://127.0.0.1:18125
work=$(mktemp -d)
volume=$(docker volume create)

cleanup() {
    if [[ -n ${container:-} ]]; then docker rm -f "$container" >/dev/null; fi
    docker volume rm "$volume" >/dev/null
    ip link del ba-test
    rm -rf "$work"
}

ip link add ba-test type dummy
trap cleanup EXIT
ip addr add 192.168.1.1/24 brd + dev ba-test
ip link set ba-test up
container=$(docker run -d --pull never --restart unless-stopped --network host --cap-drop ALL \
    --cap-add={NET_BIND_SERVICE,NET_ADMIN,NET_RAW,CHOWN,SETUID,SETGID,KILL} \
    -e BOOT_ANYTHING_PORT=18125 -v "$volume:/data" ghcr.io/leopck/boot-anything)
curl -fsS --retry 5 --retry-connrefused "$server/health" >"$work/health"
grep -qx ok "$work/health"
curl -fsS -c "$work/cookie" "$server/?key=$(docker exec "$container" cat /data/key)"

# A local file in place of installation media lets Samba serve a real client.
docker exec "$container" sh -ec 'cd /data/systems; mkdir -p windows/media; echo test >windows/version.txt; echo media >windows/media/setup.txt'
curl -fsS -b "$work/cookie" -d '{"interface":"ba-test","systems":["windows"],"password":"test"}' \
    "$server/api/settings" >/dev/null
for ((i=0; i<60; i++)); do
    if ss -H -lnt 'sport = :4450' | grep -F '192.168.1.1:4450'; then break; fi
    sleep 0.2
done
for port in 67 4011; do ss -H -lun "sport = :$port" | grep -F "%ba-test:$port"; done
curl -fsS --max-time 5 tftp://192.168.1.1/autoexec.ipxe | grep -F 'http://192.168.1.1:18125/boot'
test "$(docker exec "$container" stat -c %U /data/dnsmasq.pid)" = nobody

export PASSWD_FILE="$work/password"
docker exec "$container" cat /data/samba/password >"$PASSWD_FILE"
smbclient //192.168.1.1/windows -p 4450 -U boot-anything -c "get setup.txt $work/setup.txt"
grep -qx media "$work/setup.txt"
smbclient //192.168.1.1/reports -p 4450 -U boot-anything -c "put $work/setup.txt check.txt"
docker exec "$container" cat /data/reports/check.txt | grep -x media
# Stopping dnsmasq after it has dropped privileges requires KILL.
docker stop "$container" >/dev/null
test "$(docker inspect --format '{{.State.ExitCode}}' "$container")" = 0
