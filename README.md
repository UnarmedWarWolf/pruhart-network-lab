# Pruhart Network Lab

A GNS3 lab of a multi-site healthcare network: one headquarters and two
acquired clinics joined by IPsec tunnels, with segmented VLANs, an
OPNsense/Suricata IDS sensor, and telemetry exported for AI-driven
monitoring. One script builds the whole topology through the GNS3 REST API
and configures every router over its console.

## Layout

| Path | Contents |
| --- | --- |
| `gns3/Pruhart-Health-AI-Network.gns3project` | GNS3 portable project exported from the running lab (import with File > Import portable project; base images not included) |
| `scripts/gns3_build.py` | Builds the topology in GNS3, starts it, and configures the VyOS routers and OpenWrt APs |
| `scripts/make_configs.py` | Generates the VyOS router configs in `configs/` |
| `configs/*.vyos` | VyOS configuration commands per router, split into commit sections |
| `vpcs/vpcs-hosts.txt` | Addressing for every end host and appliance |
| `docs/BUILD-GUIDE.md` | Build steps, the IDS setup, and verification checks |
| `docs/diagram-prompt.md` | Prompt used to draft the architecture diagram with Lucid AI |

## Topology

| Device | GNS3 template | Role |
| --- | --- | --- |
| ISP | VyOS | Simulated internet (RFC 5737 ranges, test host 100.100.100.100) |
| HQ-EDGE | VyOS | WAN edge: IPsec hub, OSPF, NAT, DMZ, edge firewall |
| HQ-TAP | Ethernet hub | Copies all HQ WAN traffic to the IDS |
| HQ-IDS | OPNsense | Suricata IDS sensor on the tap (192.168.2.5) |
| SOC-WS | webterm | Analyst workstation (Firefox) for the IDS dashboard |
| HQ-CORE | VyOS | Inter-VLAN routing for VLANs 10/20/30/40/99/100, guest and IoT segmentation |
| HQ-SW, CLA-SW, CLB-SW | Ethernet switch | VLAN access ports plus an 802.1Q trunk to the site router |
| CLA-EDGE, CLB-EDGE | VyOS | Clinic edge: IPsec spoke, OSPF area border router, NAT, VLANs |
| CLA-WAP, CLB-WAP | OpenWrt | Clinic wireless access points on VLAN 30 |
| 10 x VPCS | VPCS | Staff, server, IoT, guest, collector and DMZ hosts |

## Design at a glance

- **HQ keeps its legacy addressing** (192.168.10/20/30.0/24). Added segments: Guest VLAN 40, Management VLAN 99, Security/AI VLAN 100, DMZ 192.168.3.0/24, and the 192.168.2.0/24 transit/monitoring segment.
- **Each clinic gets its own /16**: Clinic A 10.10.0.0/16 (renumbered, because its old ranges overlapped HQ) and Clinic B 10.20.0.0/16.
- **IPsec VTI tunnels to HQ** (IKEv2, AES-256, SHA-256, DH group 14) carry OSPF. Each clinic is its own OSPF area, summarized to HQ as one /16.
- **Segmentation**: guest VLANs reach only the internet, IoT reaches only the EHR server and the collector, and the DMZ can't open sessions inward. WAN interfaces accept only IPsec from known peers, ICMP and return traffic.
- **IDS**: HQ-EDGE and HQ-CORE connect through a hub, so the OPNsense Suricata sensor sees every packet between the WAN edge and the inside network without being in the forwarding path.
- **Telemetry**: routers export NetFlow v9, syslog and SNMPv3 to the collector at 192.168.100.10.

## Quick start

On the machine running the GNS3 server (Python 3.8+, standard library only):

```bash
python scripts/gns3_build.py --auto-auth --list-templates   # needs VyOS, OPNsense, OpenWrt, webterm, VPCS
python scripts/gns3_build.py --auto-auth --push-configs     # build, boot and configure
```

`--auto-auth` reads the local GNS3 server login from `gns3_server.ini` without
printing it. Re-running with `--project Pruhart-Health-AI-Network` updates an
existing project: it adds any missing nodes and re-applies the router configs.

## Adding a clinic

Add an entry to `CLINICS` in `scripts/make_configs.py`, then run it. It writes
the new edge router's config and adds the matching tunnel and OSPF lines to
HQ-EDGE. Add the clinic's nodes to `NODES`/`LINKS` in `gns3_build.py` and run
it with `--project` to place them.

## Credentials

The VyOS and OpenWrt images use their default console logins. Passwords and
the IPsec pre-shared key in `configs/` are lab-only placeholders. Replace
them before using any of this outside a lab.
