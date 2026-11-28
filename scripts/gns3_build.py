#!/usr/bin/env python3
"""Build the Pruhart Health lab in GNS3 through the GNS3 server REST API.

Run this on the machine where the GNS3 server runs (your lab VM or workstation),
from the root of the repository. It uses the templates already installed in
your GNS3, so image file names never have to match.

What it does
  1. Finds your Cisco IOSv, Cisco IOSvL2 and VPCS templates.
  2. Creates a new project and places all 18 nodes in a three-site layout.
  3. Cables every link exactly as in docs/BUILD-GUIDE.md.
  4. Writes each VPCS startup script (hostname + IP address).
  5. Draws a labeled box around HQ, Clinic A and Clinic B.
  6. Optional (--push-configs): starts all nodes, waits for the Cisco consoles,
     and pastes the matching file from configs/ into each one.

Usage
  python3 scripts/gns3_build.py --list-templates
  python3 scripts/gns3_build.py                      # build topology only
  python3 scripts/gns3_build.py --push-configs       # build, start, configure

Options worth knowing
  --server http://127.0.0.1:3080   GNS3 server URL (default shown)
  --user / --password              only if your GNS3 server has auth enabled
  --router-template "exact name"   if auto-detection picks the wrong template
  --switch-template "exact name"
  --name "Pruhart-Health-AI-Network"

Standard library only (Python 3.8+). No installs needed.
Afterwards, open the project in the GNS3 GUI, check it, then use
File > Export portable project to share or archive it.
"""
import argparse
import base64
import json
import pathlib
import re
import socket
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIGS = ROOT / "configs"

# ---------------------------------------------------------------------------
# Topology: name -> (kind, x, y).  kind: router | switch | vpcs
# ---------------------------------------------------------------------------
NODES = {
    "ISP":          ("router",    0, -420),
    # HQ (centre)
    "HQ-EDGE":      ("router",    0, -250),
    "DMZ-PORTAL":   ("vpcs",    170, -250),
    "HQ-CORE":      ("switch",    0,  -90),
    "EHR-SRV":      ("vpcs",   -160,   40),
    "AI-COLLECTOR": ("vpcs",    160,   40),
    "HQ-ACC1":      ("switch",    0,   90),
    "STAFF-PC":     ("vpcs",   -150,  230),
    "IOT-DEV":      ("vpcs",      0,  230),
    "GUEST-PC":     ("vpcs",    150,  230),
    # Clinic A (left)
    "CLA-EDGE":     ("router", -480, -250),
    "CLA-SW":       ("switch", -480,  -60),
    "CLA-PC":       ("vpcs",   -560,  110),
    "CLA-SRV":      ("vpcs",   -400,  110),
    # Clinic B (right)
    "CLB-EDGE":     ("router",  480, -250),
    "CLB-SW":       ("switch",  480,  -60),
    "CLB-PC":       ("vpcs",    400,  110),
    "CLB-SRV":      ("vpcs",    560,  110),
}

LINKS = [
    ("ISP", "Gi0/0", "HQ-EDGE", "Gi0/0"),
    ("ISP", "Gi0/1", "CLA-EDGE", "Gi0/0"),
    ("ISP", "Gi0/2", "CLB-EDGE", "Gi0/0"),
    ("HQ-EDGE", "Gi0/1", "HQ-CORE", "Gi0/0"),
    ("HQ-EDGE", "Gi0/2", "DMZ-PORTAL", "e0"),
    ("HQ-CORE", "Gi0/1", "HQ-ACC1", "Gi0/0"),
    ("HQ-CORE", "Gi0/2", "EHR-SRV", "e0"),
    ("HQ-CORE", "Gi0/3", "AI-COLLECTOR", "e0"),
    ("HQ-ACC1", "Gi0/1", "STAFF-PC", "e0"),
    ("HQ-ACC1", "Gi0/2", "IOT-DEV", "e0"),
    ("HQ-ACC1", "Gi0/3", "GUEST-PC", "e0"),
    ("CLA-EDGE", "Gi0/1", "CLA-SW", "Gi0/0"),
    ("CLA-SW", "Gi0/1", "CLA-PC", "e0"),
    ("CLA-SW", "Gi0/2", "CLA-SRV", "e0"),
    ("CLB-EDGE", "Gi0/1", "CLB-SW", "Gi0/0"),
    ("CLB-SW", "Gi0/1", "CLB-PC", "e0"),
    ("CLB-SW", "Gi0/2", "CLB-SRV", "e0"),
]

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

# Site boxes: (label, x, y, width, height, colour)
SITES = [
    ("Clinic A - 10.10.0.0/16", -640, -320, 330, 520, "#2e7d32"),
    ("Headquarters - 192.168.0.0/16 (VLANs 10/20/30/40/99/100, DMZ)",
     -260, -320, 520, 640, "#1565c0"),
    ("Clinic B - 10.20.0.0/16", 330, -320, 330, 520, "#6a1b9a"),
    ("Internet / ISP (RFC 5737 test ranges)", -150, -470, 300, 120, "#757575"),
]
NOTE = ("IPsec VTI tunnels: HQ-CLA 172.31.10.0/30, HQ-CLB 172.31.20.0/30 | "
        "OSPF area 0 + area 10/20 summaries | Telemetry -> 192.168.100.10")


# ---------------------------------------------------------------------------
# REST helpers
# ---------------------------------------------------------------------------
class Api:
    def __init__(self, server, user=None, password=None):
        self.base = server.rstrip("/") + "/v2"
        self.auth = None
        if user:
            token = base64.b64encode(f"{user}:{password or ''}".encode()).decode()
            self.auth = f"Basic {token}"

    def call(self, method, path, body=None, raw=None):
        data = None
        headers = {}
        if raw is not None:
            data = raw.encode()
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.auth:
            headers["Authorization"] = self.auth
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode() or "null"
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            sys.exit(f"GNS3 API error {e.code} on {method} {path}: {detail}")
        except urllib.error.URLError as e:
            sys.exit(f"Cannot reach the GNS3 server at {self.base}: {e.reason}\n"
                     "Is GNS3 running? Check the URL with --server.")


def pick_templates(api, router_name, switch_name):
    templates = api.call("GET", "/templates")

    def exact(name):
        for t in templates:
            if t["name"] == name:
                return t
        sys.exit(f'No template named "{name}". Run with --list-templates.')

    def auto(test, label):
        hits = [t for t in templates if test(t)]
        if not hits:
            sys.exit(f"Could not find a {label} template. Run with --list-templates "
                     f"and pass its exact name.")
        if len(hits) > 1:
            print(f"  several {label} templates found, using \"{hits[0]['name']}\" "
                  f"(others: {', '.join(t['name'] for t in hits[1:])})")
        return hits[0]

    def low(t):
        return t["name"].lower().replace(" ", "")

    def is_l2(t):
        n = low(t)
        return "iosvl2" in n or "vios_l2" in n or "viosl2" in n

    def is_router(t):
        n = low(t)
        return ("iosv" in n or "vios" in n) and not is_l2(t)

    router = exact(router_name) if router_name else auto(is_router, "Cisco IOSv router")
    switch = exact(switch_name) if switch_name else auto(is_l2, "Cisco IOSvL2 switch")
    vpcs = auto(lambda t: t.get("template_type") == "vpcs", "VPCS")
    return {"router": router, "switch": switch, "vpcs": vpcs}


def port_key(name):
    """'Gi0/1', 'GigabitEthernet0/1' -> '0/1'; 'Ethernet0', 'e0' -> 'e0'."""
    m = re.search(r"(\d+)/(\d+)$", name)
    if m:
        return f"{int(m.group(1))}/{int(m.group(2))}"
    m = re.search(r"(\d+)$", name)
    return f"e{m.group(1)}" if m else name.lower()


def find_port(node, wanted):
    key = port_key(wanted)
    for p in node.get("ports", []):
        for field in ("name", "short_name"):
            if p.get(field) and port_key(p[field]) == key:
                return p["adapter_number"], p["port_number"]
    sys.exit(f"{node['name']} has no port matching {wanted}. "
             f"Ports seen: {[p.get('name') for p in node.get('ports', [])]}\n"
             "Raise the adapter count on that template (IOSv needs 4, IOSvL2 needs 8+).")


def svg_box(w, h, colour):
    return (f'<svg width="{w}" height="{h}"><rect width="{w}" height="{h}" '
            f'fill="{colour}" fill-opacity="0.06" stroke="{colour}" stroke-width="2" '
            f'stroke-dasharray="8,4" rx="12" ry="12"/></svg>')


def svg_text(text, colour, size=14):
    safe = text.replace("&", "&amp;").replace("<", "&lt;")
    return (f'<svg width="{max(200, len(text) * 8)}" height="{size + 8}">'
            f'<text font-family="Arial" font-size="{size}" font-weight="bold" '
            f'fill="{colour}" x="0" y="{size}">{safe}</text></svg>')


# ---------------------------------------------------------------------------
# Console push (telnet without telnetlib, which newer Pythons removed)
# ---------------------------------------------------------------------------
IAC = 255


def strip_telnet(data):
    """Drop telnet negotiation bytes (IAC sequences) from console output."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        if data[i] != IAC:
            out.append(data[i])
            i += 1
        elif i + 1 < n and data[i + 1] in (251, 252, 253, 254):   # WILL/WONT/DO/DONT x
            i += 3
        elif i + 1 < n and data[i + 1] == 250:                      # SB ... IAC SE
            end = data.find(bytes([IAC, 240]), i + 2)
            i = n if end == -1 else end + 2
        else:
            i += 2
    return bytes(out)


def read_some(sock, wait=0.3):
    sock.settimeout(wait)
    chunks = b""
    try:
        while True:
            d = sock.recv(4096)
            if not d:
                break
            chunks += d
    except (socket.timeout, BlockingIOError):
        pass
    return strip_telnet(chunks)


PROMPT = re.compile(rb"[\r\n][\w.\-]+[>#]$")


def push_config(host, port, name, cfg_text, boot_timeout):
    print(f"  {name}: connecting to console {host}:{port}")
    sock = socket.create_connection((host, port), timeout=10)
    buf = b""
    deadline = time.time() + boot_timeout
    last_cr = 0.0
    while True:
        if time.time() > deadline:
            sock.close()
            print(f"  {name}: no prompt after {boot_timeout}s - paste its config by hand")
            return False
        buf += read_some(sock, 1.0)
        tail = buf[-600:].rstrip(b" ")
        if b"initial configuration dialog" in tail and tail.endswith(b":"):
            sock.sendall(b"no\r")
            buf = b""
            continue
        if b"terminate autoinstall" in tail and tail.endswith(b":"):
            sock.sendall(b"yes\r")
            buf = b""
            continue
        if PROMPT.search(buf[-200:].rstrip()):
            break
        if time.time() - last_cr > 5:
            sock.sendall(b"\r")
            last_cr = time.time()

    print(f"  {name}: prompt found, sending {len(cfg_text.splitlines())} lines")
    output = b""
    for line in cfg_text.splitlines():
        if line.strip().startswith("!") or not line.strip():
            continue
        sock.sendall(line.encode() + b"\r")
        pause = 8.0 if "crypto key generate" in line else 0.15
        if line.strip() == "write memory":
            pause = 6.0
        output += read_some(sock, pause)
    output += read_some(sock, 2.0)
    sock.close()
    errors = [l for l in output.decode(errors="replace").splitlines()
              if l.strip().startswith("% ") and ("Invalid" in l or "Incomplete" in l
                                                 or "Ambiguous" in l)]
    if errors:
        print(f"  {name}: finished with {len(errors)} IOS error line(s):")
        for e in errors[:10]:
            print(f"      {e.strip()}")
    else:
        print(f"  {name}: configured and saved")
    return not errors


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server", default="http://127.0.0.1:3080")
    p.add_argument("--user")
    p.add_argument("--password")
    p.add_argument("--name", default="Pruhart-Health-AI-Network")
    p.add_argument("--router-template")
    p.add_argument("--switch-template")
    p.add_argument("--list-templates", action="store_true")
    p.add_argument("--push-configs", action="store_true",
                   help="start all nodes and paste configs/ into each Cisco console")
    p.add_argument("--boot-timeout", type=int, default=900,
                   help="seconds to wait for each Cisco console prompt (default 900)")
    a = p.parse_args()

    api = Api(a.server, a.user, a.password)
    version = api.call("GET", "/version")
    print(f"Connected to GNS3 server {version.get('version', '?')} at {a.server}")

    if a.list_templates:
        for t in api.call("GET", "/templates"):
            print(f"  {t['template_type']:<16} {t['name']}")
        return

    missing = [n for n, (k, _, _) in NODES.items()
               if k != "vpcs" and not (CONFIGS / f"{n}.txt").exists()]
    if missing:
        sys.exit(f"Missing config files in configs/: {missing}. "
                 "Run python3 scripts/new_clinic.py --all first.")

    tpl = pick_templates(api, a.router_template, a.switch_template)
    print(f"Router template: {tpl['router']['name']}")
    print(f"Switch template: {tpl['switch']['name']}")
    print(f"Host template:   {tpl['vpcs']['name']}")

    for existing in api.call("GET", "/projects"):
        if existing["name"] == a.name:
            sys.exit(f'A project named "{a.name}" already exists. Delete it in GNS3 '
                     f'or pass --name with a new name.')
    project = api.call("POST", "/projects", {"name": a.name})
    pid = project["project_id"]
    print(f"Created project {a.name} ({pid})")

    nodes = {}
    for name, (kind, x, y) in NODES.items():
        node = api.call("POST", f"/projects/{pid}/templates/{tpl[kind]['template_id']}",
                        {"x": x, "y": y, "compute_id": tpl[kind].get("compute_id") or "local"})
        node = api.call("PUT", f"/projects/{pid}/nodes/{node['node_id']}", {"name": name})
        nodes[name] = node
        print(f"  node  {name:<13} ({kind})")

    for a_name, a_port, b_name, b_port in LINKS:
        a_ad, a_pt = find_port(nodes[a_name], a_port)
        b_ad, b_pt = find_port(nodes[b_name], b_port)
        api.call("POST", f"/projects/{pid}/links", {"nodes": [
            {"node_id": nodes[a_name]["node_id"], "adapter_number": a_ad,
             "port_number": a_pt, "label": {"text": a_port}},
            {"node_id": nodes[b_name]["node_id"], "adapter_number": b_ad,
             "port_number": b_pt, "label": {"text": b_port}},
        ]})
        print(f"  link  {a_name} {a_port} <-> {b_name} {b_port}")

    for name, ip in VPCS_IP.items():
        script = f"set pcname {name}\nip {ip}\n"
        api.call("POST", f"/projects/{pid}/nodes/{nodes[name]['node_id']}/files/startup.vpc",
                 raw=script)
    print(f"  wrote VPCS startup scripts for {len(VPCS_IP)} hosts")

    for label, x, y, w, h, colour in SITES:
        api.call("POST", f"/projects/{pid}/drawings",
                 {"x": x, "y": y, "z": 0, "svg": svg_box(w, h, colour)})
        api.call("POST", f"/projects/{pid}/drawings",
                 {"x": x + 10, "y": y + 8, "z": 1, "svg": svg_text(label, colour)})
    api.call("POST", f"/projects/{pid}/drawings",
             {"x": -640, "y": 340, "z": 1, "svg": svg_text(NOTE, "#424242", 12)})
    print("  drew site boxes and labels")

    if not a.push_configs:
        print("\nTopology built. Open it in GNS3, start the nodes, and paste each file "
              "from configs/ into its console\n(or rerun with --push-configs on a new "
              "project name to do that automatically).")
        return

    print("\nStarting all nodes (IOSvL2 can take several minutes to boot)...")
    api.call("POST", f"/projects/{pid}/nodes/start")
    server_host = re.sub(r"^https?://", "", a.server).split(":")[0].split("/")[0]
    results = {}
    for name, (kind, _, _) in NODES.items():
        if kind == "vpcs":
            continue
        node = api.call("GET", f"/projects/{pid}/nodes/{nodes[name]['node_id']}")
        host = node.get("console_host") or server_host
        if host in ("0.0.0.0", "::", "0:0:0:0:0:0:0:0"):
            host = server_host
        cfg = (CONFIGS / f"{name}.txt").read_text()
        try:
            results[name] = push_config(host, node["console"], name, cfg, a.boot_timeout)
        except OSError as e:
            print(f"  {name}: console error ({e}) - paste its config by hand")
            results[name] = False

    bad = [n for n, ok in results.items() if not ok]
    print("\nDone.", "All Cisco nodes configured." if not bad else
          f"Check these by hand: {', '.join(bad)}")
    print("Next: run the checks in docs/BUILD-GUIDE.md section 3.4, then "
          "File > Export portable project.")


if __name__ == "__main__":
    main()
