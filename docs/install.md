# Install Boot-Anything

Use a computer that stays on while the PCs run. Keep the setup link private. Anyone with it can control the server.

## Linux with Docker

Run this in Bash on the Linux host. Docker Desktop on a Mac or Windows cannot hear the PCs asking to start.

```bash
docker run -d --name boot-anything --restart unless-stopped --network host --cap-drop ALL --cap-add={NET_BIND_SERVICE,NET_ADMIN,NET_RAW,CHOWN,SETUID,SETGID,KILL} -v boot-anything:/data ghcr.io/leopck/boot-anything && docker logs -f boot-anything
```

Open the setup link. Ctrl-C closes the log. The server keeps running and starts again with Docker. To find the link later, run `docker logs boot-anything`.

- **Data:** the Docker volume `boot-anything`, mounted at `/data`. For example, `docker cp my.iso boot-anything:/data/iso/` copies an ISO into it.
- **Remove the server:** `docker stop boot-anything && docker rm boot-anything`. This keeps your data.
- **Update:** `docker pull ghcr.io/leopck/boot-anything`, remove the old container, then run the first command again.
- **Erase the data too:** after removing the container, run `docker volume rm boot-anything`.
- **Change port:** add `-e BOOT_ANYTHING_PORT=9090` before the image name. With host networking, do not use `-p`.

## Mac or Linux without Docker

```bash
curl -fsSL https://github.com/leopck/Boot-Anything/releases/latest/download/install.sh | bash
```

This runs the [installer](../install.sh) from the latest release. It checks the server archive against the release's SHA-256 checksum. Setup opens in your browser, or you can open the link in the terminal. Leave the terminal open. Press Ctrl-C to stop.

You need Python 3.9 or newer. On a Mac, Apple's command line tools include it (`xcode-select --install`). On Debian or Ubuntu, install missing tools with `sudo apt install curl python3 iproute2 libarchive-tools`.

To answer PCs automatically, install dnsmasq with `brew install dnsmasq` ([Homebrew](https://brew.sh) on Mac) or `sudo apt install dnsmasq-base` (Debian or Ubuntu). Boot-Anything asks for your password in the terminal when you turn this on. Only [Windows setup](windows.md) needs Samba and, on Linux, 7-Zip.

- **Data:** `~/.boot-anything/data`.
- **Start again:** `~/.boot-anything/start.sh`. To change port, add `--port 9090`.
- **Update:** stop the server and repeat the install command. It keeps your data.
- **Remove the server and all its data:** stop it, then run `rm -rf "$HOME/.boot-anything"`.

## If another program already answers PCs

Leave your router's DHCP service on. It gives PCs their addresses. If you already have a network boot server, or another program on this computer uses UDP port 67, 69 or 4011, choose [PCs open a web address](usb-and-internet.md#start-from-a-web-address-on-your-network) in setup. This skips dnsmasq and needs no administrator password.

## From source

```bash
git clone https://github.com/leopck/Boot-Anything.git
cd Boot-Anything
./start.sh
```

This uses `./data`. On Linux, `docker compose up -d` uses the published image with the same folder. To build your own image instead, run `docker build -t boot-anything-local .` and use `boot-anything-local` in place of `ghcr.io/leopck/boot-anything` in the Docker command above.
