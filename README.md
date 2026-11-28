# Pruhart Network Lab

A GNS3 lab of a multi-site healthcare network: one headquarters and two
acquired clinics joined by encrypted tunnels, with segmented VLANs and
telemetry exported for AI-driven monitoring. The repo holds every device
configuration, a template-driven config generator for adding sites, and a
script that builds the whole topology in GNS3 through its REST API.

## Layout

| Path | Contents |
| --- | --- |
| `configs/` | Startup configuration for every router and switch |
| `vpcs/` | Addressing for the VPCS end hosts |
| `scripts/gns3_build.py` | Builds the topology in GNS3 and can push the configs to each console |
| `scripts/new_clinic.py` | Generates the edge-router and switch configs for a new clinic site |
| `scripts/templates/` | Templates used by `new_clinic.py` |
| `docs/BUILD-GUIDE.md` | Manual and scripted build steps, plus verification checks |
| `docs/diagram-prompt.md` | Prompt used to draft the architecture diagram with Lucid AI |

## Design at a glance

- **HQ keeps its legacy addressing** (192.168.10/20/30.0/24) so production servers are not disrupted. Added segments: Guest VLAN 40, Management VLAN 99, Security/AI VLAN 100, DMZ 192.168.3.0/24.
- **Each clinic gets its own /16**: Clinic A 10.10.0.0/16 (renumbered, because its old ranges overlapped HQ) and Clinic B 10.20.0.0/16. Future sites follow the same pattern.
- **IPsec VTI tunnels to HQ** (IKEv1, AES-256, SHA-256, DH group 14) carry OSPF. Each clinic is its own OSPF area, summarized to HQ as one route.
- **Segmentation**: guest networks reach only the internet, IoT reaches only the EHR server and the telemetry collector, and the DMZ cannot open sessions inward.
- **Local internet breakout** with NAT at every site; WAN ACLs allow only IPsec from the known peers plus return traffic.
- **Telemetry**: every router exports NetFlow v9, syslog and SNMPv3 to a collector at 192.168.100.10.
- ISP-facing addresses use the RFC 5737 documentation ranges.

## GNS3 topology

| Device | Image | Connects to |
| --- | --- | --- |
| ISP | Cisco IOSv | HQ-EDGE, CLA-EDGE, CLB-EDGE |
| HQ-EDGE | Cisco IOSv | ISP, HQ-CORE, DMZ-PORTAL |
| HQ-CORE | Cisco IOSvL2 (layer 3) | HQ-EDGE, HQ-ACC1, EHR-SRV, AI-COLLECTOR |
| HQ-ACC1 | Cisco IOSvL2 | HQ-CORE, STAFF-PC, IOT-DEV, GUEST-PC |
| CLA-EDGE / CLB-EDGE | Cisco IOSv | ISP, clinic switch |
| CLA-SW / CLB-SW | Cisco IOSvL2 | clinic edge, clinic PC, clinic server |
| 10 x VPCS | VPCS | end hosts listed in `vpcs/vpcs-hosts.txt` |

## Quick start

On the machine running the GNS3 server (Python 3.8+, standard library only):

```bash
python3 scripts/gns3_build.py --list-templates   # confirm IOSv, IOSvL2 and VPCS templates exist
python3 scripts/gns3_build.py --push-configs     # build, boot and configure everything
```

See `docs/BUILD-GUIDE.md` for options, the manual build and the verification checks.

## Adding a clinic

```bash
python3 scripts/new_clinic.py --name CLC --label "Clinic C" --site 30 \
    --wan-ip 198.18.0.2 --wan-gw 198.18.0.1 --router-id 4.4.4.4
```

This writes `configs/CLC-EDGE.txt` and `configs/CLC-SW.txt` and prints the
lines to add to HQ-EDGE. `python3 scripts/new_clinic.py --all` regenerates
Clinic A and Clinic B from the templates.

## Credentials

All passwords and the IPsec pre-shared key in `configs/` are lab-only
placeholders. Replace them before using any of this outside a lab.
