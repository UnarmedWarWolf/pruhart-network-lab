# Architecture diagram prompt (Lucid AI)

Open Lucidchart, start a blank document, open the **Lucid AI** panel
("Generate diagram"), and paste the prompt below. Lucid AI builds a first
draft of the architecture diagram; tidy the layout by hand, then export it
as PDF and PNG.

---

Create a network architecture diagram for "Pruhart Health AI-Enhanced Network". Use Cisco network shapes. Show three sites as separate labeled containers connected through an "Internet / ISP" cloud, plus a "Microsoft Azure" cloud and a "Cisco Cloud Services" cloud.

Site 1, "Headquarters": Two internet circuits (Broadband and LTE/5G) enter a "Catalyst 8000 SD-WAN Edge Router" (WAN 203.0.113.2). Behind it is a "Secure Firewall Threat Defense HA Pair (Snort 3, SnortML, Encrypted Visibility Engine)". The firewall connects to a "DMZ 192.168.3.0/24" zone holding "Patient Portal" and "Telehealth Gateway", and to a "Catalyst 9500 Core Switch Stack" over transit 192.168.2.0/24. The core switch connects to "Catalyst 9300 Access Switches" and a "Catalyst 9800 Wireless Controller" with "Catalyst 9100 Access Points". Draw the HQ VLANs as colored zones off the core: VLAN 10 Staff 192.168.10.0/24 (workstations); VLAN 20 Servers 192.168.20.0/24 (EHR Server .10, File Server .20, Backup Server .30); VLAN 30 IoT 192.168.30.0/24 (medical devices); VLAN 40 Guest Wi-Fi 192.168.40.0/24; VLAN 99 Management 192.168.99.0/24; VLAN 100 Security and AI 192.168.100.0/24 holding "Cisco Catalyst Center (AI Network Analytics)", "Splunk SIEM", "Cisco ISE", "Secure Firewall Management Center" and "Telemetry Collector 192.168.100.10".

Site 2, "Clinic A - 10.10.0.0/16": "Catalyst 8000 SD-WAN Edge Router" with dual circuits, then "Secure Firewall", then "Catalyst 9300 Access Switch", with VLAN 10 Staff 10.10.10.0/24 (PCs), VLAN 20 Server 10.10.20.0/24 (clinic file server), VLAN 30 Wireless 10.10.30.0/24 (access point), VLAN 40 Guest 10.10.40.0/24, VLAN 99 Management 10.10.99.0/24.

Site 3, "Clinic B - 10.20.0.0/16": the same layout as Clinic A using 10.20.10.0/24, 10.20.20.0/24, 10.20.30.0/24, 10.20.40.0/24 and 10.20.99.0/24.

Connections: Draw dashed lines labeled "IPsec SD-WAN tunnel" from each clinic edge router to the HQ edge router (172.31.10.0/30 for Clinic A, 172.31.20.0/30 for Clinic B). Draw a dashed line labeled "IPsec tunnel - off-site backup and DR" from HQ to "Microsoft Azure (Immutable Backup, DR, AI/ML workloads)". Inside "Cisco Cloud Services" show "SD-WAN Manager + SD-WAN Analytics (Predictive Path Recommendations)", "Cisco XDR (automated response)", "Cisco Talos Threat Intelligence", "Secure Malware Analytics (sandbox)" and "ThousandEyes". Draw dotted lines labeled "Telemetry: NetFlow, syslog, SNMPv3" from every router and switch to the Telemetry Collector, and a dotted line from the collector to Catalyst Center and Splunk. Draw a line from each clinic server to the HQ Backup Server labeled "Replication". Add a legend explaining solid = physical link, dashed = encrypted tunnel, dotted = telemetry, and a small note: "AI functions: anomaly baselining, predictive path selection, ML-based IPS, automated incident response".

---

## If the AI output needs fixing

Lucid AI rarely draws a large diagram perfectly on the first pass. Use
follow-up prompts in the same panel, for example:

- "Group the HQ VLAN zones under the core switch and make each VLAN a different color."
- "Make the three sites the same size and line them up left to right, with the clouds across the top."
- "Add the missing Secure Firewall between the Clinic B edge router and its switch."
