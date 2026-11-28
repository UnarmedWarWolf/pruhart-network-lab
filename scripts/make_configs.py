#!/usr/bin/env python3
"""Generate the VyOS router configs (configs/*.vyos) for the Pruhart lab.

Each file is a list of VyOS configuration-mode commands. A line that says
`commit` ends a section: gns3_build.py commits each section on its own, so a
problem in one area (say, SNMP) can't throw away the rest of the config.

Every site follows one pattern, so a new clinic is one entry in CLINICS:
site block 10.<site>.0.0/16, VLANs 10/20/30/40/99 on a trunk, an IPsec VTI to
HQ on 172.31.<site>.0/30 and its own OSPF area summarized to HQ as one /16.

    python scripts/make_configs.py            # writes configs/*.vyos
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "configs"

HQ_WAN, HQ_GW = "203.0.113.2", "203.0.113.1"
PSK = "PruhartVPNlab2026"
COLLECTOR = "192.168.100.10"
PRIVATE = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]

CLINICS = [
    dict(name="CLA", label="Clinic A", site=10, wan="198.51.100.2", gw="198.51.100.1", rid="2.2.2.2"),
    dict(name="CLB", label="Clinic B", site=20, wan="192.0.2.2", gw="192.0.2.1", rid="3.3.3.3"),
]


def common(host, mgmt_src):
    """Host name, SSH, syslog, NetFlow and SNMPv3 telemetry (sections 1 and 2)."""
    return [
        f"set system host-name {host}",
        "set service ssh port 22",
        "commit",
        f"set system syslog host {COLLECTOR} facility all level info",   # VyOS 1.4
        f"set system syslog remote {COLLECTOR} facility all level info", # VyOS 1.5 (one of the two is rejected)
        "commit",
        "set service snmp v3 engineid '000000000000000000000001'",
        "set service snmp v3 view ALL oid 1",
        "set service snmp v3 group AIOPS mode ro",
        "set service snmp v3 group AIOPS view ALL",
        "set service snmp v3 user aiops auth type sha",
        "set service snmp v3 user aiops auth plaintext-password AuthLab2026",
        "set service snmp v3 user aiops privacy type aes",
        "set service snmp v3 user aiops privacy plaintext-password PrivLab2026",
        "set service snmp v3 user aiops group AIOPS",
        "commit",
    ]


def netflow(interfaces, source):
    lines = [f"set system flow-accounting interface {i}" for i in interfaces]
    lines += [
        f"set system flow-accounting netflow server {COLLECTOR} port 2055",
        "set system flow-accounting netflow version 9",
        f"set system flow-accounting netflow source-address {source}",
        "commit",
    ]
    return lines


def ipsec_base():
    return [
        "set vpn ipsec ike-group IKE-PRUHART key-exchange ikev2",
        "set vpn ipsec ike-group IKE-PRUHART lifetime 28800",
        "set vpn ipsec ike-group IKE-PRUHART proposal 1 encryption aes256",
        "set vpn ipsec ike-group IKE-PRUHART proposal 1 hash sha256",
        "set vpn ipsec ike-group IKE-PRUHART proposal 1 dh-group 14",
        "set vpn ipsec esp-group ESP-PRUHART lifetime 3600",
        "set vpn ipsec esp-group ESP-PRUHART mode tunnel",
        "set vpn ipsec esp-group ESP-PRUHART pfs dh-group14",
        "set vpn ipsec esp-group ESP-PRUHART proposal 1 encryption aes256",
        "set vpn ipsec esp-group ESP-PRUHART proposal 1 hash sha256",
    ]


def ipsec_peer(peer, local, remote, vti, initiate):
    return [
        f"set vpn ipsec authentication psk {peer} id {local}",
        f"set vpn ipsec authentication psk {peer} id {remote}",
        f"set vpn ipsec authentication psk {peer} secret {PSK}",
        f"set vpn ipsec site-to-site peer {peer} authentication mode pre-shared-secret",
        f"set vpn ipsec site-to-site peer {peer} ike-group IKE-PRUHART",
        f"set vpn ipsec site-to-site peer {peer} default-esp-group ESP-PRUHART",
        f"set vpn ipsec site-to-site peer {peer} local-address {local}",
        f"set vpn ipsec site-to-site peer {peer} remote-address {remote}",
        f"set vpn ipsec site-to-site peer {peer} connection-type {'initiate' if initiate else 'respond'}",
        f"set vpn ipsec site-to-site peer {peer} vti bind {vti}",
        f"set vpn ipsec site-to-site peer {peer} vti esp-group ESP-PRUHART",
    ]


def vti(name, address):
    return [
        f"set interfaces vti {name} address {address}",
        f"set interfaces vti {name} mtu 1400",
        f"set interfaces vti {name} ip adjust-mss 1360",
    ]


def private_group():
    return [f"set firewall group network-group PRIVATE network {n}" for n in PRIVATE]


def wan_input_filter(wan_if, peers):
    """Protect the router itself: from the WAN accept only IPsec, ICMP and replies."""
    lines = [
        "set firewall ipv4 input filter default-action accept",
        "set firewall ipv4 input filter rule 10 action accept",
        "set firewall ipv4 input filter rule 10 state established",
        "set firewall ipv4 input filter rule 10 state related",
    ]
    rule = 20
    for peer in peers:
        lines += [
            f"set firewall ipv4 input filter rule {rule} action accept",
            f"set firewall ipv4 input filter rule {rule} inbound-interface name {wan_if}",
            f"set firewall ipv4 input filter rule {rule} source address {peer}",
            f"set firewall ipv4 input filter rule {rule} protocol esp",
            f"set firewall ipv4 input filter rule {rule + 1} action accept",
            f"set firewall ipv4 input filter rule {rule + 1} inbound-interface name {wan_if}",
            f"set firewall ipv4 input filter rule {rule + 1} source address {peer}",
            f"set firewall ipv4 input filter rule {rule + 1} protocol udp",
            f"set firewall ipv4 input filter rule {rule + 1} destination port 500,4500",
        ]
        rule += 10
    lines += [
        "set firewall ipv4 input filter rule 90 action accept",
        f"set firewall ipv4 input filter rule 90 inbound-interface name {wan_if}",
        "set firewall ipv4 input filter rule 90 protocol icmp",
        "set firewall ipv4 input filter rule 99 action drop",
        f"set firewall ipv4 input filter rule 99 inbound-interface name {wan_if}",
    ]
    return lines


def forward_filter(rules, wan_if=None):
    lines = [
        "set firewall ipv4 forward filter default-action accept",
        "set firewall ipv4 forward filter rule 5 action accept",
        "set firewall ipv4 forward filter rule 5 state established",
        "set firewall ipv4 forward filter rule 5 state related",
    ]
    lines += rules
    if wan_if:
        lines += [
            "set firewall ipv4 forward filter rule 900 action drop",
            f"set firewall ipv4 forward filter rule 900 inbound-interface name {wan_if}",
            "set firewall ipv4 forward filter rule 900 description 'No unsolicited inbound from the internet'",
        ]
    return lines


def isolate(rule, iface, allow_hosts=()):
    """Segment `iface` from every private network except the listed hosts."""
    lines = []
    for i, host in enumerate(allow_hosts):
        lines += [
            f"set firewall ipv4 forward filter rule {rule + i} action accept",
            f"set firewall ipv4 forward filter rule {rule + i} inbound-interface name {iface}",
            f"set firewall ipv4 forward filter rule {rule + i} destination address {host}",
        ]
    r = rule + 9
    lines += [
        f"set firewall ipv4 forward filter rule {r} action drop",
        f"set firewall ipv4 forward filter rule {r} inbound-interface name {iface}",
        f"set firewall ipv4 forward filter rule {r} destination group network-group PRIVATE",
        f"set firewall ipv4 forward filter rule {r} log",
    ]
    return lines


def nat(rule, wan_if, source):
    return [
        f"set nat source rule {rule} outbound-interface name {wan_if}",
        f"set nat source rule {rule} source address {source}",
        f"set nat source rule {rule} translation address masquerade",
    ]


# ---------------------------------------------------------------------------
def isp():
    return [
        "set system host-name ISP",
        "set interfaces ethernet eth0 address 203.0.113.1/30",
        "set interfaces ethernet eth0 description 'HQ-EDGE'",
        "set interfaces ethernet eth1 address 198.51.100.1/30",
        "set interfaces ethernet eth1 description 'CLA-EDGE'",
        "set interfaces ethernet eth2 address 192.0.2.1/30",
        "set interfaces ethernet eth2 description 'CLB-EDGE'",
        "set interfaces dummy dum0 address 100.100.100.100/32",
        "set interfaces dummy dum0 description 'Simulated internet host'",
        "commit",
    ]


def hq_edge():
    lines = [
        "set interfaces ethernet eth0 address 203.0.113.2/30",
        "set interfaces ethernet eth0 description 'WAN to ISP'",
        "set interfaces ethernet eth1 address 192.168.2.1/24",
        "set interfaces ethernet eth1 description 'Transit to HQ-CORE via HQ-TAP'",
        "set interfaces ethernet eth2 address 192.168.3.1/24",
        "set interfaces ethernet eth2 description 'DMZ'",
        f"set protocols static route 0.0.0.0/0 next-hop {HQ_GW}",
        "commit",
    ]
    lines += common("HQ-EDGE", "192.168.2.1")
    lines += ipsec_base()
    for c in CLINICS:
        s = c["site"]
        lines += vti(f"vti{s}", f"172.31.{s}.1/30")
        lines += ipsec_peer(c["name"], HQ_WAN, c["wan"], f"vti{s}", initiate=False)
    lines += ["commit"]
    lines += [
        "set protocols ospf parameters router-id 1.1.1.1",
        "set protocols ospf area 0 network 192.168.2.0/24",
        "set protocols ospf area 0 network 192.168.3.0/24",
        "set protocols ospf passive-interface default",
        "set protocols ospf interface eth1 passive disable",
        "set protocols ospf default-information originate always",
    ]
    for c in CLINICS:
        s = c["site"]
        lines += [
            f"set protocols ospf area 0 network 172.31.{s}.0/30",
            f"set protocols ospf interface vti{s} network point-to-point",
            f"set protocols ospf interface vti{s} passive disable",
        ]
    lines += ["commit"]
    lines += nat(100, "eth0", "192.168.0.0/16") + ["commit"]
    lines += private_group()
    lines += forward_filter(isolate(200, "eth2"), wan_if="eth0")
    lines += wan_input_filter("eth0", [c["wan"] for c in CLINICS]) + ["commit"]
    lines += netflow(["eth1", "eth2"] + [f"vti{c['site']}" for c in CLINICS], "192.168.2.1")
    return lines


def hq_core():
    vlans = {10: "STAFF", 20: "SERVER (EHR .10, File .20, Backup .30)", 30: "IOT",
             40: "GUEST", 99: "MGMT", 100: "SECURITY-AI"}
    lines = [
        "set interfaces ethernet eth0 address 192.168.2.2/24",
        "set interfaces ethernet eth0 description 'Uplink to HQ-EDGE via HQ-TAP'",
        "set interfaces ethernet eth1 description 'Trunk to HQ-SW'",
    ]
    for v, desc in vlans.items():
        lines += [
            f"set interfaces ethernet eth1 vif {v} address 192.168.{v}.1/24",
            f"set interfaces ethernet eth1 vif {v} description '{desc}'",
        ]
    lines += ["commit"]
    lines += common("HQ-CORE", "192.168.2.2")
    lines += [
        "set protocols ospf parameters router-id 1.1.1.2",
        "set protocols ospf area 0 network 192.168.0.0/16",
        "set protocols ospf passive-interface default",
        "set protocols ospf interface eth0 passive disable",
        "commit",
    ]
    lines += private_group()
    rules = isolate(100, "eth1.40")
    rules += isolate(200, "eth1.30", allow_hosts=("192.168.20.10", COLLECTOR))
    lines += forward_filter(rules) + ["commit"]
    lines += netflow(["eth0", "eth1"], "192.168.2.2")
    return lines


def clinic_edge(c):
    s, name = c["site"], c["name"]
    vlans = {10: "STAFF", 20: "SERVER", 30: "WIRELESS-IOT", 40: "GUEST", 99: "MGMT"}
    lines = [
        f"set interfaces ethernet eth0 address {c['wan']}/30",
        "set interfaces ethernet eth0 description 'WAN to ISP'",
        f"set interfaces ethernet eth1 description 'Trunk to {name}-SW'",
    ]
    for v, desc in vlans.items():
        lines += [
            f"set interfaces ethernet eth1 vif {v} address 10.{s}.{v}.1/24",
            f"set interfaces ethernet eth1 vif {v} description '{desc}'",
        ]
    lines += [f"set protocols static route 0.0.0.0/0 next-hop {c['gw']}", "commit"]
    lines += common(f"{name}-EDGE", f"10.{s}.99.1")
    lines += ipsec_base()
    lines += vti(f"vti{s}", f"172.31.{s}.2/30")
    lines += ipsec_peer("HQ", c["wan"], HQ_WAN, f"vti{s}", initiate=True)
    lines += ["commit"]
    lines += [
        f"set protocols ospf parameters router-id {c['rid']}",
        f"set protocols ospf area 0 network 172.31.{s}.0/30",
        f"set protocols ospf area {s} network 10.{s}.0.0/16",
        f"set protocols ospf area {s} range 10.{s}.0.0/16",
        "set protocols ospf passive-interface default",
        f"set protocols ospf interface vti{s} network point-to-point",
        f"set protocols ospf interface vti{s} passive disable",
        "commit",
    ]
    lines += nat(100, "eth0", f"10.{s}.0.0/16") + ["commit"]
    lines += private_group()
    lines += forward_filter(isolate(100, "eth1.40"), wan_if="eth0")
    lines += wan_input_filter("eth0", [HQ_WAN]) + ["commit"]
    lines += netflow(["eth1", f"vti{s}"], f"10.{s}.99.1")
    return lines


def write(name, lines, header):
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{name}.vyos"
    path.write_text(f"# {name} - {header}\n# Generated by scripts/make_configs.py\n" + "\n".join(lines) + "\n")
    print(f"wrote {path.relative_to(ROOT)} ({sum(1 for l in lines if l != 'commit')} commands)")


def main():
    write("ISP", isp(), "simulated internet / service provider (RFC 5737 ranges)")
    write("HQ-EDGE", hq_edge(), "HQ WAN edge: IPsec VTI hub, OSPF, NAT, DMZ, edge firewall, NetFlow")
    write("HQ-CORE", hq_core(), "HQ core: inter-VLAN routing, guest/IoT segmentation, OSPF")
    for c in CLINICS:
        write(f"{c['name']}-EDGE", clinic_edge(c),
              f"{c['label']} edge: IPsec VTI spoke, OSPF ABR (area {c['site']}), NAT, VLANs")


if __name__ == "__main__":
    main()
