#!/bin/bash
# Boot a virtual PC through the Boot-Anything image, on a network of its own with its own router.
#
#   sudo tests/boot.sh [SYSTEM] [STAGE]    default: ubuntu ready
#   sudo FIRMWARE=bios tests/boot.sh       the same on an older BIOS computer
#
# The virtual PC cannot reach the internet, so systems that need it, such as alpine, do not work
# here. Needs Linux with docker, qemu-system-x86_64, OVMF, dnsmasq, curl and jq, and an image named
# "boot-anything" (docker build -t boot-anything .). Screenshots and logs end up in $OUTPUT.
set -euo pipefail

SYSTEM=${1:-ubuntu}
STAGE=${2:-ready}
FIRMWARE=${FIRMWARE:-uefi}
OUTPUT=${OUTPUT:-/tmp/boot-anything-boot}
DATA=${DATA:-$OUTPUT/data}
PORT=8080
KEY=boot-test
LAN=bootlan0 # The "network" that the server, the router and the virtual PC share.
SERVER=10.77.0.2
ROUTER=10.77.0.1
DOWNLOAD_TIMEOUT_S=900
BOOT_TIMEOUT_S=${BOOT_TIMEOUT_S:-600}

die() { echo "error: $*" >&2; exit 1; }

clean_up() {
  docker logs boot-anything-test > "$OUTPUT/boot-anything.log" 2>&1 || true
  docker rm -f boot-anything-test > /dev/null 2>&1 || true
  [ -z "${PC:-}" ] || kill "$PC" 2> /dev/null || true
  ip netns pids bootrouter 2> /dev/null | xargs -r kill || true
  ip netns del bootrouter 2> /dev/null || true
  ip link del tapboot0 2> /dev/null || true
  ip link del "$LAN" 2> /dev/null || true
}

build_network() {
  # Docker's firewall would otherwise also filter frames inside this bridge.
  sysctl -qw net.bridge.bridge-nf-call-iptables=0 2> /dev/null || true
  ip link add "$LAN" type bridge
  ip addr add "$SERVER/24" dev "$LAN"
  ip link set "$LAN" up
  ip netns add bootrouter
  ip link add vboot0 type veth peer name lan netns bootrouter
  ip link set vboot0 master "$LAN" up
  ip -n bootrouter addr add "$ROUTER/24" dev lan
  ip -n bootrouter link set lan up
  ip route add default via "$ROUTER" dev "$LAN" metric 9999
  ip tuntap add tapboot0 mode tap
  ip link set tapboot0 master "$LAN" up
  # An ordinary home router: it hands out addresses and knows nothing about network boot.
  ip netns exec bootrouter dnsmasq --port=0 --interface=lan --dhcp-range=10.77.0.50,10.77.0.99,1h \
    --dhcp-leasefile="$OUTPUT/router.leases" --pid-file= --log-facility="$OUTPUT/router.log"
}

api() { curl -fsS -b "boot_anything_key=$KEY" "http://$SERVER:$PORT/api/$1" "${@:2}"; }

start_boot_anything() {
  docker run -d --name boot-anything-test --network host --cap-add NET_ADMIN \
    -e BOOT_ANYTHING_KEY=$KEY -v "$DATA:/data" boot-anything > /dev/null
  for _ in $(seq 30); do api state > /dev/null 2>&1 && break; sleep 1; done
  # The system starts by itself, so nobody has to press a key.
  api settings -H 'Content-Type: application/json' -d "{\"interface\": \"$LAN\", \"systems\": [\"$SYSTEM\"],
    \"password\": \"boot-test\", \"autostart\": \"$SYSTEM\", \"autostart_s\": 5}" > /dev/null
}

wait_for_download() {
  local state
  for _ in $(seq $((DOWNLOAD_TIMEOUT_S / 3))); do
    state=$(api state | jq -r ".systems[] | select(.id == \"$SYSTEM\") | .download.state")
    [ "$state" = failed ] && die "the download failed: $(api state | jq -r '.systems[].download.error | select(. != null and . != "")')"
    [ "$state" = ready ] && return
    sleep 3
  done
  die "the download took too long"
}

start_pc() {
  local firmware=()
  if [ "$FIRMWARE" = uefi ]; then
    cp /usr/share/OVMF/OVMF_VARS_4M.fd "$OUTPUT/vars.fd"
    firmware=(-drive "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd"
      -drive "if=pflash,format=raw,file=$OUTPUT/vars.fd")
  fi
  qemu-system-x86_64 -name boot-anything-pc -machine q35,accel=kvm:tcg -cpu max -smp 4 -m 4096 -display none \
    "${firmware[@]}" \
    -netdev tap,id=lan,ifname=tapboot0,script=no,downscript=no \
    -device virtio-net-pci,netdev=lan,mac=52:54:00:77:00:01,bootindex=1 \
    -monitor unix:"$OUTPUT/monitor",server,nowait > "$OUTPUT/pc.log" 2>&1 &
  PC=$!
}

take_screenshot() {
  echo "screendump $OUTPUT/$1.png -f png" | nc -N -U "$OUTPUT/monitor" > /dev/null 2>&1 || true
}

wait_for_stage() {
  local stage previous=
  for _ in $(seq "$BOOT_TIMEOUT_S"); do
    stage=$(api state | jq -r '.computers[0].stage // "silent"')
    if [ "$stage" != "$previous" ]; then
      echo "computer: $stage"
      previous=$stage
      sleep 2
      take_screenshot "$stage"
    fi
    [ "$stage" = "$STAGE" ] && return
    sleep 1
  done
  take_screenshot last
  api state | jq '.service, .computers'
  die "the computer did not get to '$STAGE'"
}

[ "$(id -u)" = 0 ] || die "run this with sudo"
mkdir -p "$OUTPUT"
clean_up
trap clean_up EXIT
build_network
start_boot_anything
wait_for_download
echo "service: $(api state | jq -r '.service.state + " " + .service.problem')"
start_pc
wait_for_stage
api state | jq '.computers[0]'
echo "PASS: $SYSTEM got to '$STAGE' ($FIRMWARE)"
