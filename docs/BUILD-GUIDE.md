# Build guide

Two ways to build the lab: let the script do it, or build it by hand in
the GNS3 GUI. Either way, finish with the verification checks.

## Option 1: Scripted build

On the machine where the GNS3 server runs, from the repo root:

```bash
# See which templates your GNS3 has (look for Cisco IOSv, Cisco IOSvL2, VPCS)
python3 scripts/gns3_build.py --list-templates

# Build the topology, start it and paste every config
python3 scripts/gns3_build.py --push-configs
```

The script creates the project **Pruhart-Health-AI-Network** from your
installed templates. It places and names all 18 nodes, cables every link
in the table below, and writes the VPCS addresses. It also draws labeled
boxes around HQ, Clinic A and Clinic B. With `--push-configs` it starts the
nodes, waits for each Cisco console, and pastes the matching file from
`configs/`. IOSvL2 can take several minutes to boot.

- Leave out `--push-configs` to paste the configs yourself.
- If it picks the wrong template, pass `--router-template "exact name"` and/or `--switch-template "exact name"`.
- If the GNS3 server isn't at `http://127.0.0.1:3080`, pass `--server`. If it has auth enabled, add `--user` and `--password`.
- If a device reports IOS errors at the end, open its console and paste that file by hand.

Then open the project in the GNS3 GUI and go to **Verify**.

## Option 2: Manual build

### Nodes

| Node name | Template | RAM (suggested) |
| --- | --- | --- |
| ISP, HQ-EDGE, CLA-EDGE, CLB-EDGE | Cisco IOSv | 512 MB |
| HQ-CORE, HQ-ACC1, CLA-SW, CLB-SW | Cisco IOSvL2 | 768 MB |
| STAFF-PC, EHR-SRV, IOT-DEV, GUEST-PC, AI-COLLECTOR, DMZ-PORTAL, CLA-PC, CLA-SRV, CLB-PC, CLB-SRV | VPCS | n/a |

With a different router image (for example a c7200), the commands still
work, but interface names change (such as `FastEthernet0/0` or
`GigabitEthernet1/0`). Rename the interfaces in each config to match.

### Cabling

| From | To |
| --- | --- |
| ISP Gi0/0 | HQ-EDGE Gi0/0 |
| ISP Gi0/1 | CLA-EDGE Gi0/0 |
| ISP Gi0/2 | CLB-EDGE Gi0/0 |
| HQ-EDGE Gi0/1 | HQ-CORE Gi0/0 |
| HQ-EDGE Gi0/2 | DMZ-PORTAL e0 |
| HQ-CORE Gi0/1 | HQ-ACC1 Gi0/0 |
| HQ-CORE Gi0/2 | EHR-SRV e0 |
| HQ-CORE Gi0/3 | AI-COLLECTOR e0 |
| HQ-ACC1 Gi0/1 | STAFF-PC e0 |
| HQ-ACC1 Gi0/2 | IOT-DEV e0 |
| HQ-ACC1 Gi0/3 | GUEST-PC e0 |
| CLA-EDGE Gi0/1 | CLA-SW Gi0/0 |
| CLA-SW Gi0/1 | CLA-PC e0 |
| CLA-SW Gi0/2 | CLA-SRV e0 |
| CLB-EDGE Gi0/1 | CLB-SW Gi0/0 |
| CLB-SW Gi0/1 | CLB-PC e0 |
| CLB-SW Gi0/2 | CLB-SRV e0 |

### Configs

1. Start all nodes and wait for each IOSv/IOSvL2 console prompt.
2. Answer **no** to the initial configuration dialog, then paste the matching file from `configs/`. Each file starts with `enable` and `configure terminal` and ends with `write memory`. Paste in chunks if the console drops characters.
3. In each VPCS, paste its `ip ...` line from `vpcs/vpcs-hosts.txt`, then type `save`.

## Verify

| Where | Command | Expected result |
| --- | --- | --- |
| HQ-EDGE | `show crypto ipsec sa \| include peer\|encaps\|decaps` | Both clinic peers listed, counters increasing |
| HQ-EDGE | `show ip ospf neighbor` | FULL with 1.1.1.2 (core), 2.2.2.2 (Clinic A), 3.3.3.3 (Clinic B) |
| HQ-EDGE | `show ip route ospf` | `O IA 10.10.0.0/16` and `O IA 10.20.0.0/16`, one summary per clinic |
| CLA-PC | `ping 192.168.20.10` | Replies (clinic reaches the HQ EHR server through the tunnel) |
| CLA-PC | `ping 10.20.10.10` | Replies (Clinic A to Clinic B through the HQ hub) |
| CLA-PC | `ping 100.100.100.100` | Replies (local internet breakout with NAT) |
| GUEST-PC | `ping 192.168.20.10` | Fails; HQ-CORE logs a GUEST-IN deny |
| GUEST-PC | `ping 100.100.100.100` | Replies (guest gets internet only) |
| IOT-DEV | `ping 192.168.20.10` | Replies; `ping 192.168.10.10` fails (IoT restricted) |
| HQ-EDGE | `show ip flow export` | Exporting to 192.168.100.10 port 2055 |
| HQ-EDGE | `show ip nat translations` | Entries for internet-bound traffic only |

If the tunnels don't come up, check `show crypto isakmp sa` (expect
`QM_IDLE`), confirm both ends use the same key, and confirm the WAN works
(`ping 198.51.100.2 source Gi0/0` from HQ-EDGE).

## Export

Save every IOS node (`write memory`, already at the end of each config),
then use **File > Export portable project**. Leave the base images out;
they're large and licensed.
