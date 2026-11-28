# Build guide

## 1. Build and configure

On the machine where the GNS3 server runs, from the repo root:

```bash
python scripts/gns3_build.py --auto-auth --list-templates
python scripts/gns3_build.py --auto-auth --push-configs
```

The second command does the following:

1. Creates the project **Pruhart-Health-AI-Network** from your installed templates (VyOS, OPNsense, OpenWrt, webterm, VPCS, Ethernet switch, Ethernet hub).
2. Places and names all 23 nodes and cables every link, including the switch VLAN port plans and the VPCS addresses.
3. Starts the nodes.
4. Logs in to each VyOS router's console and applies its file from `configs/`, committing one section at a time.
5. Sets the OpenWrt access points' LAN addresses.

Each router reports `all OK`, or lists any rejected command or failed commit
section. Expect the first boot to take a few minutes.

- **Re-run on an existing project:** add `--project Pruhart-Health-AI-Network`. It adds any missing nodes and re-applies the configs; set commands are safe to repeat.
- **Configure only some devices:** add `--only HQ-EDGE,CLA-EDGE`.
- **Server not on 127.0.0.1:3080:** pass `--server`. Use `--user`/`--password` instead of `--auto-auth` if needed.
- **Change a design value** (addresses, peers, VLANs): edit `scripts/make_configs.py`, run it, then re-run the build with `--project`.

Open the project in the GNS3 GUI with **File > Open project**, then
`...\GNS3\projects\<id>\Pruhart-Health-AI-Network.gns3`.

## 2. IDS sensor (OPNsense + Suricata)

HQ-IDS sits on HQ-TAP, a hub between HQ-EDGE and HQ-CORE, so it receives a
copy of all traffic between the WAN edge and the inside network.

1. Open the **HQ-IDS** console. Log in with the image's default console account. From the menu, choose **2) Set interface IP address**, pick **LAN**, and set `192.168.2.5`, prefix `24`, no upstream gateway and no DHCP server.
2. Open the **SOC-WS** console (VNC). It's a webterm with Firefox on `192.168.2.20`. Browse to `https://192.168.2.5` and sign in to OPNsense.
3. Go to **Services > Intrusion Detection > Administration**:
   - Check **Enabled** and **Promiscuous mode**.
   - Leave **IPS mode** off. The sensor is on a tap, so it detects and alerts.
   - Set **Interfaces** to **LAN** and **Pattern matcher** to **Hyperscan** (if offered).
   - Click **Apply**.
4. On the **Download** tab, enable the ET open and Abuse.ch rule sets, then click **Download & Update Rules**. The lab has no internet access, so if the download fails, note it. The sensor runs with whatever rules are present.
5. **Alerts** lists detections. To generate test traffic, ping or scan across the tunnel, for example from CLA-PC to 192.168.20.10.

## 3. Verify

Run the checks automatically:

```bash
python scripts/gns3_build.py --auto-auth --project Pruhart-Health-AI-Network --verify
```

It logs in to HQ-EDGE for the tunnel, OSPF and IDS checks and pings from the VPCS hosts, then prints PASS or FAIL for each. The same checks by hand:

| Where | Command | Expected result |
| --- | --- | --- |
| HQ-EDGE | `show vpn ipsec sa` | Two SAs (CLA, CLB) up, with packet counters |
| HQ-EDGE | `show ip ospf neighbor` | Full adjacencies with 1.1.1.2 (HQ-CORE), 2.2.2.2 (Clinic A) and 3.3.3.3 (Clinic B) |
| HQ-EDGE | `show ip route ospf` | `10.10.0.0/16` and `10.20.0.0/16` as single inter-area routes |
| CLA-PC | `ping 192.168.20.10` | Replies (clinic reaches the HQ EHR server through the tunnel) |
| CLA-PC | `ping 10.20.10.10` | Replies (Clinic A to Clinic B through the HQ hub) |
| CLA-PC | `ping 100.100.100.100` | Replies (local internet breakout with NAT) |
| GUEST-PC | `ping 192.168.20.10` | Fails (guest isolated) |
| GUEST-PC | `ping 100.100.100.100` | Replies (guest gets internet only) |
| IOT-DEV | `ping 192.168.20.10` | Replies; `ping 192.168.10.10` fails (IoT restricted) |
| DMZ-PORTAL | `ping 192.168.10.10` | Fails (the DMZ can't reach inside) |
| HQ-EDGE | `show flow-accounting` | Flows counted on eth1, eth2 and the VTIs |
| HQ-EDGE | `ping 192.168.2.5 count 2` | Replies (IDS sensor on the monitoring segment; it is managed only from SOC-WS) |
| HQ-IDS GUI | Intrusion Detection > Alerts | Alerts for test traffic once rules are loaded |

If a tunnel is down, compare the two ends with `show vpn ike sa` and check
that the ISP pings work (`ping 198.51.100.2` from HQ-EDGE).

## 4. Export

Save each router (the build already runs `save`), then use **File > Export
portable project** in GNS3. Leave the base images out.
