#!/usr/bin/env python3
"""Generate the edge-router and switch configs for a Pruhart Health clinic.

Every clinic follows one pattern: site block 10.<site>.0.0/16, the same five
VLANs, an IPsec VTI to HQ on 172.31.<site>.0/30 and its own OSPF area that is
summarized to HQ as a single /16. This script is the "template-driven
provisioning" used for horizontal scaling: adding a clinic is one command.

Examples
    # Rebuild the two acquired clinics
    python3 scripts/new_clinic.py --all

    # Add a future third clinic
    python3 scripts/new_clinic.py --name CLC --label "Clinic C" --site 30 \
        --wan-ip 198.18.0.2 --wan-gw 198.18.0.1 --router-id 4.4.4.4

The script also prints the block to paste into HQ-EDGE for any new clinic.
Standard library only, no installs needed.
"""
import argparse
import ipaddress
import pathlib
import sys
from string import Template

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "scripts" / "templates"
OUT = ROOT / "configs"

HQ_WAN = "203.0.113.2"
PSK = "PruhartVPNlab2026"

# The two acquired clinics, renumbered out of the ranges that clashed with HQ.
CLINICS = [
    dict(name="CLA", label="Clinic A", site=10, wan_ip="198.51.100.2",
         wan_gw="198.51.100.1", router_id="2.2.2.2",
         legacy="192.168.10.x / 20.x / 30.x - overlapped HQ VLANs 10, 20, 30"),
    dict(name="CLB", label="Clinic B", site=20, wan_ip="192.0.2.2",
         wan_gw="192.0.2.1", router_id="3.3.3.3",
         legacy="192.168.11.x / 21.x / 31.x"),
]

HQ_SNIPPET = Template("""\
! ---- Paste into HQ-EDGE (configure terminal) for ${label} ----
crypto isakmp key ${psk} address ${wan_ip}
ip access-list extended WAN-IN
 15 permit udp host ${wan_ip} host ${hq_wan} eq isakmp
 25 permit udp host ${wan_ip} host ${hq_wan} eq non500-isakmp
 35 permit esp host ${wan_ip} host ${hq_wan}
interface Tunnel${tun}
 description IPsec VTI to ${label} (${name}-EDGE)
 ip address 172.31.${tun}.1 255.255.255.252
 ip mtu 1400
 ip tcp adjust-mss 1360
 ip flow ingress
 ip ospf network point-to-point
 tunnel source GigabitEthernet0/0
 tunnel mode ipsec ipv4
 tunnel destination ${wan_ip}
 tunnel protection ipsec profile PRUHART-IPSEC
router ospf 1
 no passive-interface Tunnel${tun}
 network 172.31.${tun}.0 0.0.0.3 area 0
""")


def validate(c):
    if not 1 <= c["site"] <= 254:
        sys.exit(f"site must be 1-254, got {c['site']}")
    for key in ("wan_ip", "wan_gw", "router_id"):
        ipaddress.IPv4Address(c[key])  # raises on a typo
    wan = ipaddress.IPv4Network(f"{c['wan_ip']}/30", strict=False)
    if ipaddress.IPv4Address(c["wan_gw"]) not in wan:
        sys.exit(f"{c['name']}: gateway {c['wan_gw']} is not in {wan}")


def render(c):
    validate(c)
    values = dict(
        name=c["name"], site_label=c["label"], label=c["label"],
        site=c["site"], tun=c["site"], area=c["site"],
        wan_ip=c["wan_ip"], wan_gw=c["wan_gw"], router_id=c["router_id"],
        legacy=c.get("legacy", "n/a - new site"), hq_wan=HQ_WAN, psk=PSK,
    )
    OUT.mkdir(exist_ok=True)
    for tmpl, suffix in (("clinic-edge.txt", "EDGE"), ("clinic-switch.txt", "SW")):
        text = Template((TEMPLATES / tmpl).read_text()).substitute(values)
        path = OUT / f"{c['name']}-{suffix}.txt"
        path.write_text(text)
        print(f"wrote {path.relative_to(ROOT)}")
    return HQ_SNIPPET.substitute(values)


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--all", action="store_true", help="build Clinic A and Clinic B")
    p.add_argument("--name", help="short device prefix, e.g. CLC")
    p.add_argument("--label", help='display name, e.g. "Clinic C"')
    p.add_argument("--site", type=int, help="second octet of the site block")
    p.add_argument("--wan-ip")
    p.add_argument("--wan-gw")
    p.add_argument("--router-id")
    a = p.parse_args()

    if a.all:
        for c in CLINICS:
            render(c)
        print("HQ-EDGE.txt already contains the tunnels for Clinic A and Clinic B.")
        return
    needed = [a.name, a.label, a.site, a.wan_ip, a.wan_gw, a.router_id]
    if any(v is None for v in needed):
        p.error("give --all, or every one of --name --label --site --wan-ip --wan-gw --router-id")
    snippet = render(dict(name=a.name, label=a.label, site=a.site, wan_ip=a.wan_ip,
                          wan_gw=a.wan_gw, router_id=a.router_id))
    print()
    print(snippet)


if __name__ == "__main__":
    main()
