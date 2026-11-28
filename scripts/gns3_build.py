#!/usr/bin/env python3
"""Build the Pruhart network lab in GNS3 through the GNS3 server REST API.

Run on the machine where the GNS3 server runs, from the repo root. It uses
the templates already installed in your GNS3:

  VyOS                  routers: ISP, HQ-EDGE, HQ-CORE, CLA-EDGE, CLB-EDGE
  OPNsense              HQ-IDS (Suricata IDS sensor on the HQ uplink tap)
  OpenWrt               clinic wireless access points
  Ethernet switch       HQ-SW, CLA-SW, CLB-SW (VLAN access + 802.1Q trunk ports)
  Ethernet hub          HQ-TAP (copies HQ uplink traffic to the IDS)
  VPCS                  end hosts
  webterm               SOC-WS analyst workstation (Firefox) for the OPNsense/Suricata GUI
  NAT                   IDS-NAT: internet for the IDS rule-set downloads (OPNsense WAN)

Usage
  python scripts/gns3_build.py --list-templates
  python scripts/gns3_build.py                  # build topology only
  python scripts/gns3_build.py --start          # build and start every node
  python scripts/gns3_build.py --push-configs   # also configure VyOS routers
  python scripts/gns3_build.py --project NAME --push-configs --only HQ-EDGE
                                               # (re)configure nodes in an existing project

GNS3 server auth: pass --user/--password, or --auto-auth to read them from the
local GNS3 server config (gns3_server.ini) without printing them.

Standard library only (Python 3.8+).
"""
import argparse
import base64
import configparser
import json
import os
import pathlib
import re
import socket
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIGS = ROOT / "configs"

# name -> (kind, x, y)
NODES = {
    "ISP":          ("router",    0, -460),
    # HQ
    "HQ-EDGE":      ("router",    0, -300),
    "DMZ-PORTAL":   ("vpcs",    190, -300),
    "HQ-TAP":       ("hub",       0, -190),
    "HQ-IDS":       ("ids",     190, -190),
    "SOC-WS":       ("webterm", 330, -120),
    "IDS-NAT":      ("nat",     330, -250),
    "HQ-CORE":      ("router",    0,  -80),
    "HQ-SW":        ("switch",    0,   40),
    "STAFF-PC":     ("vpcs",   -200,  170),
    "EHR-SRV":      ("vpcs",   -100,  230),
    "IOT-DEV":      ("vpcs",      0,  170),
    "GUEST-PC":     ("vpcs",    100,  230),
    "AI-COLLECTOR": ("vpcs",    200,  170),
    # Clinic A
    "CLA-EDGE":     ("router", -520, -300),
    "CLA-SW":       ("switch", -520, -110),
    "CLA-PC":       ("vpcs",   -620,   60),
    "CLA-SRV":      ("vpcs",   -520,   60),
    "CLA-WAP":      ("wap",    -420,   60),
    # Clinic B
    "CLB-EDGE":     ("router",  520, -300),
    "CLB-SW":       ("switch",  520, -110),
    "CLB-PC":       ("vpcs",    420,   60),
    "CLB-SRV":      ("vpcs",    520,   60),
    "CLB-WAP":      ("wap",     620,   60),
}

LINKS = [
    ("ISP", "eth0", "HQ-EDGE", "eth0"),
    ("ISP", "eth1", "CLA-EDGE", "eth0"),
    ("ISP", "eth2", "CLB-EDGE", "eth0"),
    ("HQ-EDGE", "eth1", "HQ-TAP", "e0"),
    ("HQ-TAP", "e1", "HQ-CORE", "eth0"),
    ("HQ-TAP", "e2", "HQ-IDS", "e0"),
    ("HQ-TAP", "e3", "SOC-WS", "eth0"),
    ("HQ-EDGE", "eth2", "DMZ-PORTAL", "e0"),
    ("HQ-CORE", "eth1", "HQ-SW", "e0"),
    ("HQ-SW", "e1", "STAFF-PC", "e0"),
    ("HQ-SW", "e2", "EHR-SRV", "e0"),
    ("HQ-SW", "e3", "IOT-DEV", "e0"),
    ("HQ-SW", "e4", "GUEST-PC", "e0"),
    ("HQ-SW", "e5", "AI-COLLECTOR", "e0"),
    ("IDS-NAT", "nat0", "HQ-IDS", "e1"),
    ("CLA-EDGE", "eth1", "CLA-SW", "e0"),
    ("CLA-SW", "e1", "CLA-PC", "e0"),
    ("CLA-SW", "e2", "CLA-SRV", "e0"),
    ("CLA-SW", "e3", "CLA-WAP", "e0"),
    ("CLB-EDGE", "eth1", "CLB-SW", "e0"),
    ("CLB-SW", "e1", "CLB-PC", "e0"),
    ("CLB-SW", "e2", "CLB-SRV", "e0"),
    ("CLB-SW", "e3", "CLB-WAP", "e0"),
]

# Ethernet switch port plans: port -> ("dot1q", None) or ("access", vlan)
SWITCH_PORTS = {
    "HQ-SW": {0: ("dot1q", 1), 1: ("access", 10), 2: ("access", 20), 3: ("access", 30),
              4: ("access", 40), 5: ("access", 100), 6: ("access", 99), 7: ("access", 99)},
    "CLA-SW": {0: ("dot1q", 1), 1: ("access", 10), 2: ("access", 20), 3: ("access", 30),
               4: ("access", 40), 5: ("access", 99), 6: ("access", 99), 7: ("access", 99)},
    "CLB-SW": {0: ("dot1q", 1), 1: ("access", 10), 2: ("access", 20), 3: ("access", 30),
               4: ("access", 40), 5: ("access", 99), 6: ("access", 99), 7: ("access", 99)},
}

VPCS_IP = {
    "STAFF-PC":     "192.168.10.10/24 192.168.10.1",
    "EHR-SRV":      "192.168.20.10/24 192.168.20.1",
    "IOT-DEV":      "192.168.30.10/24 192.168.30.1",
    "GUEST-PC":     "192.168.40.10/24 192.168.40.1",
    "AI-COLLECTOR": "192.168.100.10/24 192.168.100.1",
    "DMZ-PORTAL":   "192.168.3.10/24 192.168.3.1",
    "CLA-PC":       "10.10.10.10/24 10.10.10.1",
    "CLA-SRV":      "10.10.20.2/24 10.10.20.1",
    "CLB-PC":       "10.20.10.10/24 10.20.10.1",
    "CLB-SRV":      "10.20.20.2/24 10.20.20.1",
}

DOCKER_NET = {
    "SOC-WS": "auto eth0\niface eth0 inet static\n\taddress 192.168.2.20\n\tnetmask 255.255.255.0\n"
              "\tgateway 192.168.2.1\n\tup echo nameserver 192.168.2.1 > /etc/resolv.conf\n",
}

# OPNsense IDS sensor: LAN (vtnet0, on HQ-TAP) address
IDS_CFG = {"HQ-IDS": ("192.168.2.5", "24")}

# OpenWrt access points: LAN bridge (eth0) moved onto the clinic wireless VLAN
WAP_CFG = {
    "CLA-WAP": ("10.10.30.2", "10.10.30.1"),
    "CLB-WAP": ("10.20.30.2", "10.20.30.1"),
}

SITES = [
    ("Clinic A - 10.10.0.0/16", -700, -360, 380, 520, "#2e7d32"),
    ("Headquarters - 192.168.0.0/16", -280, -360, 560, 680, "#1565c0"),
    ("Clinic B - 10.20.0.0/16", 320, -360, 380, 520, "#6a1b9a"),
    ("Internet / ISP (RFC 5737 test ranges)", -150, -510, 300, 110, "#757575"),
]
NOTES = [
    (-700, 340, "IPsec VTI tunnels: HQ-CLA 172.31.10.0/30, HQ-CLB 172.31.20.0/30 | OSPF area 0 | "
                "NetFlow/syslog/SNMP -> AI-COLLECTOR 192.168.100.10"),
    (-700, 362, "HQ-IDS: OPNsense Suricata sensor on HQ-TAP (copy of all HQ WAN traffic) 192.168.2.5 | "
                "SOC-WS analyst workstation 192.168.2.20 | IDS-NAT: rule-set updates"),
]


# ---------------------------------------------------------------------------
class Api:
    def __init__(self, server, user=None, password=None):
        self.base = server.rstrip("/") + "/v2"
        self.auth = None
        if user:
            token = base64.b64encode(f"{user}:{password or ''}".encode()).decode()
            self.auth = f"Basic {token}"

    def call(self, method, path, body=None, raw=None, ok_missing=False, timeout=120, soft=False):
        data, headers = None, {}
        if raw is not None:
            data, headers["Content-Type"] = raw.encode(), "application/octet-stream"
        elif body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        if self.auth:
            headers["Authorization"] = self.auth
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode() or "null"
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text
        except (socket.timeout, TimeoutError):
            if soft:
                return None
            sys.exit(f"GNS3 API timeout on {method} {path}")
        except urllib.error.HTTPError as e:
            if soft:
                return None
            if ok_missing and e.code == 404:
                return None
            sys.exit(f"GNS3 API error {e.code} on {method} {path}: {e.read().decode(errors='replace')}")
        except urllib.error.URLError as e:
            if soft:
                return None
            sys.exit(f"Cannot reach the GNS3 server at {self.base}: {e.reason}")


def auto_auth():
    candidates = [
        pathlib.Path(os.environ.get("APPDATA", "")) / "GNS3" / "2.2" / "gns3_server.ini",
        pathlib.Path.home() / ".config" / "GNS3" / "2.2" / "gns3_server.conf",
    ]
    for path in candidates:
        if path.is_file():
            cp = configparser.ConfigParser()
            cp.read(path)
            if cp.has_section("Server") and cp.getboolean("Server", "auth", fallback=False):
                return cp.get("Server", "user", fallback="admin"), cp.get("Server", "password", fallback="")
            return None, None
    return None, None


def pick_templates(api):
    templates = api.call("GET", "/templates")

    def find(test, label):
        hits = [t for t in templates if test(t)]
        if not hits:
            sys.exit(f"Could not find a {label} template. Run with --list-templates.")
        return hits[0]

    low = lambda t: t["name"].lower()
    return {
        "router": find(lambda t: "vyos" in low(t), "VyOS"),
        "ids":    find(lambda t: "opnsense" in low(t), "OPNsense"),
        "wap":    find(lambda t: "openwrt" in low(t) or "wap" in low(t), "OpenWrt"),
        "switch": find(lambda t: t.get("template_type") == "ethernet_switch", "Ethernet switch"),
        "hub":    find(lambda t: t.get("template_type") == "ethernet_hub", "Ethernet hub"),
        "vpcs":   find(lambda t: t.get("template_type") == "vpcs", "VPCS"),
        "webterm": find(lambda t: "webterm" in low(t), "webterm"),
        "nat":    find(lambda t: t.get("template_type") == "nat", "NAT"),
    }


def port_num(name):
    m = re.search(r"(\d+)$", name)
    return int(m.group(1)) if m else 0


def find_port(node, wanted):
    n = port_num(wanted)
    ports = node.get("ports", [])
    for p in ports:
        if port_num(p.get("short_name") or p.get("name", "")) == n and \
                (p["adapter_number"] == n or p["port_number"] == n):
            return p["adapter_number"], p["port_number"]
    sys.exit(f"{node['name']} has no port {wanted}. Ports: {[p.get('name') for p in ports]}")


def svg_box(w, h, colour):
    return (f'<svg width="{w}" height="{h}"><rect width="{w}" height="{h}" fill="{colour}" '
            f'fill-opacity="0.06" stroke="{colour}" stroke-width="2" stroke-dasharray="8,4" '
            f'rx="12" ry="12"/></svg>')


def svg_text(text, colour, size=14):
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (f'<svg width="{max(200, len(text) * 8)}" height="{size + 8}"><text font-family="Arial" '
            f'font-size="{size}" font-weight="bold" fill="{colour}" x="0" y="{size}">{safe}</text></svg>')


# ---------------------------------------------------------------------------
# Console automation
# ---------------------------------------------------------------------------
def strip_telnet(data):
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        if data[i] != 255:
            out.append(data[i]); i += 1
        elif i + 1 < n and data[i + 1] in (251, 252, 253, 254):
            i += 3
        elif i + 1 < n and data[i + 1] == 250:
            end = data.find(bytes([255, 240]), i + 2)
            i = n if end == -1 else end + 2
        else:
            i += 2
    return bytes(out)


class Console:
    def __init__(self, host, port, name):
        self.name = name
        self.sock = socket.create_connection((host, port), timeout=10)
        self.buf = b""

    def read(self, wait=0.5):
        self.sock.settimeout(wait)
        chunk = b""
        try:
            while True:
                d = self.sock.recv(4096)
                if not d:
                    break
                chunk += d
        except (socket.timeout, BlockingIOError):
            pass
        chunk = strip_telnet(chunk)
        # drop terminal control codes (colours, bracketed-paste markers) that VyOS
        # prints around its prompt, so prompt detection sees plain text
        chunk = re.sub(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]", b"", chunk)
        self.buf += chunk
        return chunk

    def send(self, text):
        self.sock.sendall(text.encode() + b"\r")

    def wait_for(self, pattern, timeout, poke=None, poke_every=5):
        rx = re.compile(pattern)
        deadline, last = time.time() + timeout, 0
        while time.time() < deadline:
            self.read(0.3)
            tail = self.buf[-800:].decode(errors="replace")
            m = rx.search(tail)
            if m:
                return m
            if poke is not None and time.time() - last > poke_every:
                self.sock.sendall(poke)
                last = time.time()
        return None

    def close(self):
        self.sock.close()


def vyos_login(con, boot_timeout):
    """Log in on the serial console. Boot/kernel messages can interleave with the
    prompts, so look for each prompt anywhere in the recent output, not only at the end."""
    deadline = time.time() + boot_timeout
    con.buf, state, last_action = b"", "start", 0.0
    while time.time() < deadline:
        con.read(1.0)
        tail = con.buf[-600:].decode(errors="replace")
        if re.search(r"vyos@[\w\-]+(:~)?[\$#]", tail):
            if state == "start":                     # already logged in from an earlier run
                con.send("exit discard") if tail.rstrip().endswith("#") else None
            return True
        if state in ("start", "retry") and re.search(r"login:", tail):
            con.buf, state, last_action = b"", "user", time.time()
            con.send("vyos")
            continue
        if state == "user" and re.search(r"[Pp]assword:", tail):
            con.buf, state, last_action = b"", "pass", time.time()
            con.send("vyos")
            continue
        if state == "pass" and "Login incorrect" in tail:
            con.buf, state = b"", "retry"
            continue
        if time.time() - last_action > 8:            # nudge the console for a fresh prompt
            con.sock.sendall(b"\r")
            last_action = time.time()
            if state in ("user", "pass"):
                state = "retry"
    return False


def vyos_command(con, command, timeout=30):
    con.buf = b""
    con.send(command)
    con.wait_for(r"(\$|#)\s*$", timeout)
    return con.buf.decode(errors="replace")


def push_vyos(host, port, name, lines, boot_timeout):
    print(f"  {name}: waiting for VyOS console on {host}:{port}")
    con = Console(host, port, name)
    if not vyos_login(con, boot_timeout):
        print(f"  {name}: no login prompt within {boot_timeout}s")
        con.close(); return False
    ver = vyos_command(con, "show version | grep -i -E '^Version'", 20)
    m = re.search(r"Version:\s*(\S+)", ver)
    print(f"  {name}: logged in, VyOS {m.group(1) if m else '(version not read)'}")
    vyos_command(con, "configure")
    if lines and lines[-1] != "commit":
        lines = lines + ["commit"]
    errors, failed_sections, section, sent = [], [], 1, 0
    for line in lines:
        if line == "commit":
            out = vyos_command(con, "commit", 300)
            if re.search(r"(Commit failed|commit failed|failed)", out):
                failed_sections.append(section)
                print(f"  {name}: section {section} commit FAILED, discarded:")
                print("      " + "\n      ".join(out.strip().splitlines()[-8:]))
                vyos_command(con, "discard", 30)
            section += 1
            continue
        out = vyos_command(con, line, 20)
        sent += 1
        if re.search(r"(Invalid command|is not valid|Set failed)", out):
            errors.append(line)
    vyos_command(con, "save", 60)
    vyos_command(con, "exit", 20)
    con.close()
    if errors:
        print(f"  {name}: {len(errors)} command(s) rejected:")
        for e in errors[:8]:
            print(f"      {e}")
    ok = not errors and not failed_sections
    print(f"  {name}: {sent} commands, {section - 1} commit section(s), "
          f"{'all OK' if ok else 'see errors above'}")
    return ok


def probe_vyos(host, port, name, boot_timeout):
    con = Console(host, port, name)
    if not vyos_login(con, boot_timeout):
        print(f"  {name}: no login prompt"); return
    out = vyos_command(con, "show version | head -n 6", 20)
    print(out)
    con.close()


def push_openwrt(host, port, name, ip, gw, boot_timeout):
    """OpenWrt has no console password by default: press Enter, then use uci."""
    print(f"  {name}: waiting for OpenWrt console on {host}:{port}")
    con = Console(host, port, name)
    if not con.wait_for(r"root@[\w\-]+:[^#]*#\s*$", boot_timeout, poke=b"\r", poke_every=5):
        print(f"  {name}: no shell prompt"); con.close(); return False
    cmds = [
        f"uci set system.@system[0].hostname='{name}'",
        "uci set network.lan.proto='static'",
        f"uci set network.lan.ipaddr='{ip}'",
        "uci set network.lan.netmask='255.255.255.0'",
        f"uci set network.lan.gateway='{gw}'",
        f"uci add_list network.lan.dns='{gw}'",
        "uci set dhcp.lan.ignore='1'",
        "uci commit",
        "/etc/init.d/system reload",
        "/etc/init.d/network restart",
    ]
    for c in cmds:
        con.buf = b""
        con.send(c)
        con.wait_for(r"#\s*$", 30)
    con.close()
    print(f"  {name}: LAN set to {ip}/24 via {gw}")
    return True


def push_opnsense(host, port, name, ip, bits, boot_timeout):
    """Set the OPNsense LAN address from the console menu (option 2)."""
    print(f"  {name}: waiting for OPNsense console on {host}:{port}")
    con = Console(host, port, name)
    deadline = time.time() + boot_timeout
    state, last = "start", 0.0
    while time.time() < deadline:
        con.read(0.5)
        tail = con.buf[-1500:].decode(errors="replace")
        if "Enter an option:" in tail:
            break
        if state in ("start", "retry") and re.search(r"login:\s*$", tail):
            con.buf, state, last = b"", "user", time.time(); con.send("root"); continue
        if state == "user" and "Password:" in tail:
            con.buf, state, last = b"", "pass", time.time(); con.send("opnsense"); continue
        if time.time() - last > 8:
            con.sock.sendall(b"\r"); last = time.time()
            if state in ("user", "pass"):
                state = "retry"
    else:
        print(f"  {name}: menu not reached"); con.close(); return False
    answers = [
        (r"Enter the number of the interface", "1"),
        (r"via DHCP\?", "n"),
        (r"Enter the new LAN IPv4 address", ip),
        (r"subnet bit count", bits),
        (r"upstream gateway", ""),
        (r"via WAN tracking\?", "n"),
        (r"via DHCP6\?", "n"),
        (r"Enter the new LAN IPv6 address", ""),
        (r"enable the DHCP server", "n"),
        (r"HTTPS to HTTP\?", "n"),
        (r"self-signed web GUI certificate\?", "n"),
        (r"Restore web GUI access defaults\?", "n"),
    ]
    con.buf = b""
    con.send("2")
    deadline = time.time() + 180
    while time.time() < deadline:
        con.read(0.5)
        text = con.buf.decode(errors="replace")
        if "Press <ENTER> to continue" in text or (re.search(r"Enter an option:\s*$", text) and len(text) > 200):
            con.send("")
            con.close()
            print(f"  {name}: LAN set to {ip}/{bits}")
            return True
        lines = text.rstrip().splitlines()
        last_line = " ".join(lines[-3:])  # prompts can end with a "> " line
        for rx, ans in answers:
            if re.search(rx, last_line):
                con.buf = b""
                con.send(ans)
                break
    con.close()
    print(f"  {name}: interface menu did not finish - set the LAN address by hand (menu option 2)")
    return False


# (host, target, should_reply, what it proves)
PING_CHECKS = [
    ("CLA-PC", "192.168.20.10", True, "Clinic A reaches the HQ EHR server through the IPsec tunnel"),
    ("CLB-PC", "192.168.20.10", True, "Clinic B reaches the HQ EHR server through the IPsec tunnel"),
    ("CLA-PC", "10.20.10.10", True, "Clinic A reaches Clinic B through the HQ hub"),
    ("CLA-PC", "100.100.100.100", True, "Clinic A local internet breakout with NAT"),
    ("STAFF-PC", "192.168.20.10", True, "HQ staff reach the EHR server (inter-VLAN routing)"),
    ("GUEST-PC", "100.100.100.100", True, "Guest Wi-Fi gets internet"),
    ("GUEST-PC", "192.168.20.10", False, "Guest Wi-Fi is blocked from internal servers"),
    ("IOT-DEV", "192.168.20.10", True, "IoT may reach the EHR server"),
    ("IOT-DEV", "192.168.10.10", False, "IoT is blocked from staff workstations"),
    ("DMZ-PORTAL", "192.168.10.10", False, "DMZ cannot open sessions into the inside network"),
]
SHOW_CHECKS = [
    ("HQ-EDGE", "show vpn ipsec sa", r"CLA.*up|up.*CLA", "IPsec SA to Clinic A is up"),
    ("HQ-EDGE", "show vpn ipsec sa", r"CLB.*up|up.*CLB", "IPsec SA to Clinic B is up"),
    ("HQ-EDGE", "show ip ospf neighbor", r"2\.2\.2\.2.*Full", "OSPF adjacency with Clinic A"),
    ("HQ-EDGE", "show ip ospf neighbor", r"3\.3\.3\.3.*Full", "OSPF adjacency with Clinic B"),
    ("HQ-EDGE", "show ip ospf neighbor", r"1\.1\.1\.2.*Full", "OSPF adjacency with HQ-CORE"),
    ("HQ-EDGE", "show ip route ospf", r"10\.10\.0\.0/16", "Clinic A summarized to one /16"),
    ("HQ-EDGE", "show ip route ospf", r"10\.20\.0\.0/16", "Clinic B summarized to one /16"),
    ("HQ-EDGE", "ping 192.168.2.5 count 2", r"bytes from 192\.168\.2\.5", "IDS sensor answers on the monitoring segment"),
]


def vpcs_ping(host, port, name, target):
    con = Console(host, port, name)
    con.sock.sendall(b"\r")
    if not con.wait_for(r"[\w\-]+>\s*$", 15, poke=b"\r"):
        con.close(); return None
    con.buf = b""
    con.send(f"ping {target} -c 3")
    con.wait_for(r"[\w\-]+>\s*$", 30)
    out = con.buf.decode(errors="replace")
    con.close()
    return bool(re.search(r"bytes from", out))


def vyos_show(host, port, name, commands):
    con = Console(host, port, name)
    if not vyos_login(con, 60):
        con.close(); return {}
    vyos_command(con, "set terminal length 0", 10)
    outputs = {}
    for c in commands:
        outputs[c] = vyos_command(con, c, 30)
    con.close()
    return outputs


def run_verify(console_of):
    print("\nVerification")
    results = []
    by_router = {}
    for router, cmd, rx, what in SHOW_CHECKS:
        by_router.setdefault(router, []).append(cmd)
    outputs = {}
    for router, cmds in by_router.items():
        try:
            outputs[router] = vyos_show(*console_of(router), router, sorted(set(cmds)))
        except OSError as e:
            print(f"  {router}: console error {e}")
            outputs[router] = {}
    for router, cmd, rx, what in SHOW_CHECKS:
        ok = bool(re.search(rx, outputs.get(router, {}).get(cmd, ""), re.I))
        results.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {what:<58} ({router}: {cmd})")
    for src, dst, expect, what in PING_CHECKS:
        try:
            got = vpcs_ping(*console_of(src), src, dst)
        except OSError:
            got = None
        ok = got is not None and got == expect
        results.append(ok)
        verdict = "replies" if got else ("no reply" if got is False else "console error")
        print(f"  {'PASS' if ok else 'FAIL'}  {what:<58} ({src} -> {dst}: {verdict})")
    print(f"\n{sum(results)}/{len(results)} checks passed")
    return all(results)


def load_vyos_lines(name):
    path = CONFIGS / f"{name}.vyos"
    if not path.exists():
        return None
    return [l.strip() for l in path.read_text().splitlines()
            if l.strip() and not l.strip().startswith("#")]


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server", default="http://127.0.0.1:3080")
    p.add_argument("--user")
    p.add_argument("--password")
    p.add_argument("--auto-auth", action="store_true")
    p.add_argument("--name", default="Pruhart-Health-AI-Network")
    p.add_argument("--project", help="use this existing project instead of creating one")
    p.add_argument("--list-templates", action="store_true")
    p.add_argument("--start", action="store_true")
    p.add_argument("--push-configs", action="store_true")
    p.add_argument("--probe", action="store_true", help="print 'show version' from ISP and exit")
    p.add_argument("--only", help="comma-separated node names to configure")
    p.add_argument("--verify", action="store_true", help="run the verification checks and print PASS/FAIL")
    p.add_argument("--boot-timeout", type=int, default=600)
    a = p.parse_args()

    user, password = a.user, a.password
    if a.auto_auth and not user:
        user, password = auto_auth()
    api = Api(a.server, user, password)
    print(f"Connected to GNS3 server {api.call('GET', '/version').get('version', '?')} at {a.server}")

    if a.list_templates:
        for t in api.call("GET", "/templates"):
            print(f"  {t['template_type']:<16} {t['name']}")
        return

    server_host = re.sub(r"^https?://", "", a.server).split(":")[0].split("/")[0]

    tpl = pick_templates(api)
    if a.project:
        proj = next((x for x in api.call("GET", "/projects") if x["name"] == a.project), None)
        if not proj:
            sys.exit(f'No project named "{a.project}"')
        pid = proj["project_id"]
        api.call("POST", f"/projects/{pid}/open", {}, soft=True)
        nodes = {n["name"]: n for n in api.call("GET", f"/projects/{pid}/nodes")}
        fresh = False
    else:
        for k, t in tpl.items():
            print(f"  {k:<7} template: {t['name']}")
        if any(x["name"] == a.name for x in api.call("GET", "/projects")):
            sys.exit(f'Project "{a.name}" already exists. Delete it in GNS3 or pass --project to update it.')
        pid = api.call("POST", "/projects", {"name": a.name})["project_id"]
        print(f"Created project {a.name}")
        nodes, fresh = {}, True

    added = []
    for name, (kind, x, y) in NODES.items():
        if name in nodes:
            continue
        t = tpl[kind]
        compute = t.get("compute_id") or "local"
        if kind == "nat":   # the NAT cloud must live on the GNS3 VM, next to the qemu nodes
            compute = tpl["router"].get("compute_id") or "vm"
        node = api.call("POST", f"/projects/{pid}/templates/{t['template_id']}",
                        {"x": x, "y": y, "compute_id": compute})
        update = {"name": name}
        if kind == "switch":
            update["properties"] = {"ports_mapping": [
                {"name": f"Ethernet{n}", "port_number": n, "type": typ,
                 "vlan": vlan, "ethertype": "0x8100" if typ == "dot1q" else ""}
                for n, (typ, vlan) in sorted(SWITCH_PORTS[name].items())]}
        if kind == "router" and t.get("template_type") == "qemu":
            update["properties"] = {"adapters": max(3, t.get("adapters") or 0)}
        if kind == "ids" and t.get("template_type") == "qemu":
            update["properties"] = {"adapters": max(2, t.get("adapters") or 0)}
        node = api.call("PUT", f"/projects/{pid}/nodes/{node['node_id']}", update)
        nodes[name] = node
        added.append(name)
        print(f"  node  {name:<13} {kind}")

    if not fresh:
        wanted_ends = set()
        for an, ap, bn, bp in LINKS:
            if an in nodes and bn in nodes:
                wanted_ends.add(frozenset([(an, find_port(nodes[an], ap)), (bn, find_port(nodes[bn], bp))]))
        by_id = {n["node_id"]: name for name, n in nodes.items()}
        existing = set()
        for link in api.call("GET", f"/projects/{pid}/links"):
            ends = frozenset((by_id.get(e["node_id"]), (e["adapter_number"], e["port_number"]))
                             for e in link["nodes"])
            if all(name in NODES for name, _ in ends) and ends not in wanted_ends:
                api.call("DELETE", f"/projects/{pid}/links/{link['link_id']}", soft=True)
                print("  removed link " + " <-> ".join(f"{n}" for n, _ in ends))
            else:
                existing.add(ends)

    for an, ap, bn, bp in LINKS:
        if not fresh:
            ends = frozenset([(an, find_port(nodes[an], ap)), (bn, find_port(nodes[bn], bp))])
            if ends in existing:
                continue
        aa, apn = find_port(nodes[an], ap)
        ba, bpn = find_port(nodes[bn], bp)
        api.call("POST", f"/projects/{pid}/links", {"nodes": [
            {"node_id": nodes[an]["node_id"], "adapter_number": aa, "port_number": apn,
             "label": {"text": ap}},
            {"node_id": nodes[bn]["node_id"], "adapter_number": ba, "port_number": bpn,
             "label": {"text": bp}}]})
        print(f"  link  {an} {ap} <-> {bn} {bp}")

    for name, ip in VPCS_IP.items():
        if fresh or name in added:
            api.call("POST", f"/projects/{pid}/nodes/{nodes[name]['node_id']}/files/startup.vpc",
                     raw=f"set pcname {name}\nip {ip}\n")
    for name, text in DOCKER_NET.items():
        if fresh or name in added:
            api.call("POST", f"/projects/{pid}/nodes/{nodes[name]['node_id']}/files/etc/network/interfaces",
                     raw=text, soft=True)
    if fresh:
        for label, x, y, w, h, colour in SITES:
            api.call("POST", f"/projects/{pid}/drawings", {"x": x, "y": y, "z": 0, "svg": svg_box(w, h, colour)})
            api.call("POST", f"/projects/{pid}/drawings", {"x": x + 10, "y": y + 8, "z": 1, "svg": svg_text(label, colour)})
        for x, y, text in NOTES:
            api.call("POST", f"/projects/{pid}/drawings", {"x": x, "y": y, "z": 1, "svg": svg_text(text, "#424242", 12)})
        print("  VPCS addresses and site drawings added")

    if not (a.start or a.push_configs or a.probe or a.verify):
        print("\nTopology built. Open it in GNS3 (File > Open project if it isn't shown).")
        return

    print("Starting nodes (already-running nodes are skipped)...")
    for n in api.call("GET", f"/projects/{pid}/nodes"):
        if n.get("status") != "started":
            api.call("POST", f"/projects/{pid}/nodes/{n['node_id']}/start", {}, timeout=20, soft=True)
    print("  start requests sent")

    def console_of(name):
        n = api.call("GET", f"/projects/{pid}/nodes/{nodes[name]['node_id']}")
        host = n.get("console_host") or server_host
        if host in ("0.0.0.0", "::", "0:0:0:0:0:0:0:0", ""):
            host = server_host
        return host, n["console"]

    if a.probe:
        probe_vyos(*console_of("ISP"), "ISP", a.boot_timeout)
        return
    if a.verify:
        run_verify(console_of)
        return
    if not a.push_configs:
        print("Nodes started.")
        return

    wanted = [n for n, (k, _, _) in NODES.items() if k == "router"]
    if a.only:
        wanted = [n.strip() for n in a.only.split(",")]
    routers = [n for n in wanted if NODES.get(n, ("",))[0] == "router"]
    results = {}
    for name in routers:
        lines = load_vyos_lines(name)
        if lines is None:
            print(f"  {name}: no configs/{name}.vyos, skipped"); continue
        try:
            results[name] = push_vyos(*console_of(name), name, lines, a.boot_timeout)
        except OSError as e:
            print(f"  {name}: console error {e}"); results[name] = False
    for name, (ip, gw) in WAP_CFG.items():
        if a.only and name not in wanted:
            continue
        try:
            results[name] = push_openwrt(*console_of(name), name, ip, gw, a.boot_timeout)
        except OSError as e:
            print(f"  {name}: console error {e}"); results[name] = False
    for name, (ip, bits) in IDS_CFG.items():
        if a.only and name not in wanted:
            continue
        try:
            results[name] = push_opnsense(*console_of(name), name, ip, bits, a.boot_timeout)
        except OSError as e:
            print(f"  {name}: console error {e}"); results[name] = False
    bad = [n for n, ok in results.items() if not ok]
    print("\nDone." + (" All routers configured." if not bad else f" Check: {', '.join(bad)}"))


if __name__ == "__main__":
    main()
