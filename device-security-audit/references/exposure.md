# Outside view: what an attacker would see

This is the reconnaissance phase of an attack, done by the owner: discover what answers and how it is configured, never break in. Goal: know exactly how each host answers from three vantage points (**LAN**, **tailnet**, **internet**) and compare with what the user intends. Every probe here targets the user's own hosts and the user's own public IP only.

## 1. Intent

Ask the user (once, as a list) which services each host is supposed to offer and to whom: e.g. "debian-box: SSH from tailnet only, Jellyfin on LAN, nothing public". Everything outside the intent is a finding.

## 2. Inside view

From the snapshot: `drift:listening` (address `0.0.0.0` / `*` / `[::]` = all interfaces), `docker` (published ports), `tailscale` (serve and funnel), firewall rules. A listener on all interfaces with a default-deny firewall is fine only if the firewall really filters it (Docker usually bypasses ufw).

## 3. Outside view (scan from another machine of the user)

Run from a *different* host on the same network, then from a host reaching it only via tailnet. Ask before installing `nmap`.

```bash
nmap -Pn -sT --top-ports 1000 -T3 <lan-ip>          # LAN view
nmap -Pn -sT --top-ports 1000 -T3 <tailscale-ip>    # tailnet view
nmap -Pn -sU --top-ports 50 -T3 <lan-ip>            # UDP, slow, optional
nmap -Pn -sV -p <open ports> <ip>                   # versions of what answered
```

Compare open ports with the intent and with the inside view. A port open from outside that was not in `drift:listening` means you are scanning the wrong host or something is forwarding (router, Docker, VPN).

## 4. Internet view

- Public IP: `curl -s https://ifconfig.me` from the host (ask first: it contacts an external service).
- Router: ask the user to check port forwards and UPnP (turn UPnP off unless a game console needs it). Any forward is a deliberate exposure to list.
- Tailscale funnel: `tailscale funnel status` (in the snapshot). Funnel = public internet.
- IPv6: hosts with global IPv6 addresses may be reachable directly if the router allows inbound IPv6. Check the router's IPv6 firewall.
- Scanning the user's own public IP from outside needs a machine outside the home network (a VPS, a phone hotspot). Offer it; skip if unavailable and note the gap.

## 5. Configuration self-tests

- `lynis audit system` (Debian and macOS): hardening index plus suggestions. Use its warnings as leads, verify each one.
- `ssh-audit <host>`: weak kex/ciphers/MACs in SSH.
- `testssl.sh <host>:<port>` for any HTTPS service the user exposes.
- Password login test: `ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no user@host` must be refused when password auth is meant to be off.

## Boundaries

Discovery, version detection and configuration checks only. Brute-force, exploitation, fuzzing, DoS and any scan of hosts the user does not own stay outside the skill, including "just to see" against neighbours or the ISP's equipment.
