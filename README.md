# TP-Link Deco for Home Assistant

[![Latest release](https://img.shields.io/github/v/release/dkwolf1/ha-deco)](https://github.com/dkwolf1/ha-deco/releases/latest)
[![Documentation](https://img.shields.io/badge/docs-Wiki-blue)](https://github.com/dkwolf1/ha-deco/wiki)
[![Home Assistant 2025.12+](https://img.shields.io/badge/Home%20Assistant-2025.12%2B-blue)](https://www.home-assistant.io/)
[![MIT license](https://img.shields.io/github/license/dkwolf1/ha-deco)](LICENSE)

Monitor and control your TP-Link Deco mesh locally with Home Assistant.
Maintained by [Dennis (@dkwolf1)](https://github.com/dkwolf1).

[Installation](#installation) · [Settings](#configuration-important-please-read) · [Entities and actions](#entities) · [Firmware compatibility](https://github.com/dkwolf1/ha-deco/wiki/Supported-Devices-and-Firmware) · [Roadmap](https://github.com/users/dkwolf1/projects/2)

**New in v4.6.0:** [Mesh Health Check](#check-mesh-health) tests how well Home
Assistant can reach each known Deco. It shows ping replies, response time,
and the connection type last reported by each node.

## Installation

Home Assistant **2025.12.0 or newer** and local access to the main Deco are
required. Sign in with `admin` and the Deco **owner** password.

<!-- ha-marketplace:exclude-start -->

### Marketplace / HACS

Add `dkwolf1/ha-deco` as a custom integration repository in Marketplace or
HACS. Install it and restart Home Assistant. For manual installation, follow
the [complete folder installation guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#manual-installation).

[![Open the repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dkwolf1&repository=ha-deco&category=integration)

<!-- ha-marketplace:exclude-end -->

### Switch from the original repository

Both repositories use the same domain, `tplink_deco`, and cannot be installed
side by side. If Marketplace says **TP-Link Deco is in use**, cancel the
uninstall prompt rather than deleting the integration and its entities. Read
the [migration guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#switching-from-the-original-repository)
first.

## Configuration (Important! Please Read)

Go to **Settings > Devices & services > TP-Link Deco**. On first setup, choose
HTTPS or legacy HTTP, enter your credentials, and select basic polling options.
For an existing entry, open its settings and choose a section:

| Section                                                                                                      | Settings                                                                   |
| ------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------- |
| [Connection and security](https://github.com/dkwolf1/ha-deco/wiki/Configuration#connection-settings)         | Deco address, credentials, legacy HTTP and HTTPS verification              |
| [Polling and presence](https://github.com/dkwolf1/ha-deco/wiki/Configuration#polling-settings)               | Client and Deco refresh intervals, presence delay, timeouts and retries    |
| [Clients and device names](https://github.com/dkwolf1/ha-deco/wiki/Configuration#device-and-entity-settings) | Trackers, MAC matching, blocking, renaming and name prefixes or suffixes   |
| [Wi-Fi](https://github.com/dkwolf1/ha-deco/wiki/Configuration#experimental-wi-fi-optimization)               | Network name visibility, optional Wi-Fi controls and automation permission |
| [Logs](https://github.com/dkwolf1/ha-deco/wiki/Syslog#configure-the-entry)                                   | Syslog receiver, transport, log level and forwarding interval              |

For an existing entry, the connection menu shows the **stored method**.
Opening the other method does not switch the mesh. The review shows what
will change; only **Save changes** applies it. Use **Back without saving**
to discard changes.

### Login credentials

Use the username `admin` with the TP-Link **owner** password. The integration
uses the local Deco web login, not the email address used by the mobile app.

#### Manager account

Use a separate manager account for day-to-day use of the Deco app. Manager
credentials do not work in the integration. Owner logins in the app or browser
can interrupt the integration's session. See the [login guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#recommended-account-arrangement).

### HTTPS and certificate fingerprints

Use standard certificate verification when Home Assistant already trusts the
certificate. With a self-signed certificate, you can enter an independently
verified SHA-256 fingerprint, or retrieve it and review it before confirming.
Retrieval sends no credentials. It does **not** prove the Deco's identity on
the first connection: compare the reported fingerprint with a trusted value.

A mismatching pin stops the connection before login, with no automatic fallback
to HTTP. Legacy HTTP continues to be available and is unencrypted if the
connection stays on HTTP. The HTTPS fingerprint is **not** the SSH fingerprint
used for experimental Wi-Fi controls. See the
[HTTPS setup and replacement guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#https-certificate-fingerprint).

Since v4.6.1, if a Deco repeatedly regenerates its self-signed certificate and
neither standard verification nor a stable fingerprint is practical, you can
choose **No certificate verification (less secure)** in the HTTPS settings.
Traffic stays encrypted, but Home Assistant cannot verify that it is talking to
your Deco. Use this only on a trusted local network. You must confirm the risk
before login, and an existing fingerprint is removed only when you save.
The integration never switches to this mode automatically. See the
[security trade-off and setup steps](https://github.com/dkwolf1/ha-deco/wiki/Configuration#https-without-certificate-verification).

## Entities

Names and IDs can vary by language, device and config entry. Find them on the
Deco device page or in Home Assistant's entity registry.

| Where               | What is available                                                                                                                                                                           |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Controls**        | Refresh Deco status, Check mesh health and, when experimental Wi-Fi is configured, Scan Wi-Fi                                                                                               |
| **Configuration**   | Polling, polling interval, reboot selected Deco or mesh, optional client blocking and renaming, Optimize Wi-Fi and optional Guest/IoT Wi-Fi switches                                        |
| **Sensors**         | Per-node upload and download, mesh totals where applicable, and mobile data on supported firmware                                                                                           |
| **Binary sensors**  | Deco and Internet availability; read-only Main, Guest and IoT Wi-Fi status                                                                                                                  |
| **Diagnostics**     | Connected clients, IP address, BSSIDs, backhaul type and speeds, CPU and memory, Wi-Fi channels and widths, Wi-Fi advice, DHCP address reservations, coordinator health and Last mesh check |
| **Device trackers** | One per Deco and one per known client, with the reserved IP address when one is set; new client trackers can be enabled in the integration options                                          |

Some entities require supported firmware or must be enabled in the entity
registry. Main Wi-Fi status, the reboot buttons, and the optional Guest and IoT
switches are disabled by default. See the
[entity reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions).

**DHCP address reservations (v4.7.0 prerelease)** is a read-only diagnostic sensor on the main
Deco. Its state is the number of reservations; its attributes list each
reservation's MAC address, IP address and known client name, plus the maximum
the Deco allows. The table is not recorded in history. The sensor is only
created when the firmware answers the reservation request, and client trackers
pick up a changed reservation on their next poll.

In **v4.7.0-beta.2**, administrators can test **Reserve current client IP**
(`tplink_deco.reserve_current_ip`) from **Developer Tools > Actions**. It adds
one reservation for a connected client's current IPv4 address without replacing
an existing reservation. The Deco must be in router mode and provide DHCP.
In access point mode, configure the reservation on the main router instead.

For dashboards, the separate [TP-Link Deco Lovelace card](https://github.com/dkwolf1/ha-tplink-card)
shows topology, connected clients, throughput, Wi-Fi and API diagnostics.

<a name="notify-on-new-entities"></a>

See the [new tracker notification example](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#notify-when-a-client-tracker-is-created)
for an automation that runs when Home Assistant registers a tracker.

## Actions

Use **Developer tools > Actions**, a script, or an automation. The
[action reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#actions)
lists data parameters and runnable examples.

| Action                            | Purpose                                                                                                 |
| --------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `tplink_deco.pause_polling`       | Pause polling; set `config_entry_id` when more than one Deco entry is loaded                            |
| `tplink_deco.resume_polling`      | Resume polling; set `config_entry_id` when more than one Deco entry is loaded                           |
| `tplink_deco.reboot_deco`         | Restart selected Deco nodes in one mesh                                                                 |
| `tplink_deco.download_system_log` | Save the raw Deco log and optionally return its path and line count                                     |
| `tplink_deco.set_client_blocked`  | Block or unblock a client by MAC address; administrator and supported firmware required                 |
| `tplink_deco.rename_client`       | Rename a connected client without changing its entity ID; administrator and supported firmware required |
| `tplink_deco.scan_wifi`           | Request a scan and, when optimization is recommended, return a one-time scan ID                         |
| `tplink_deco.optimize_wifi`       | Apply that recommendation using a fresh scan ID from the same entry                                     |
| `tplink_deco.check_mesh_health`   | Check ICMP replies and latency from Home Assistant to the known nodes in one mesh                       |

<a name="-services"></a>
<a name="-actions-services"></a>
<a name="-entities"></a>

### Schedule Wi-Fi scans and optimization

Enable the experimental Wi-Fi controls and **Allow Wi-Fi scans and
optimization via automations** for the entry first. Start with a scan-only
test. Optimization may briefly disconnect Wi-Fi. The manual optimization
button still requires administrator confirmation. Some firmware does not
report a completed scan and will not issue an optimization ID.

```yaml
sequence:
  - action: tplink_deco.scan_wifi
    data:
      config_entry_id: YOUR_DECO_CONFIG_ENTRY_ID
    response_variable: deco_scan
  - condition: template
    value_template: "{{ deco_scan.can_optimize }}"
  - action: tplink_deco.optimize_wifi
    data:
      config_entry_id: YOUR_DECO_CONFIG_ENTRY_ID
      scan_id: "{{ deco_scan.scan_id }}"
```

See the [automation guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#wifi-scan-and-optimization-automations).
The [compatibility table](https://github.com/dkwolf1/ha-deco/wiki/Supported-Devices-and-Firmware#experimental-wi-fi-controls)
documents the X50 tests and the community's XE75 and XE75 Pro manual
optimization reports. Optional features are not guaranteed on all firmware.

### Check mesh health

On the main Deco's device page, press **Check mesh health**. Home Assistant
sends five ICMP requests to each known Deco address. The **Last mesh check**
diagnostic shows when it ran; open its attributes for the reply counts and
per-node results. The `tplink_deco.check_mesh_health` action returns the same
report. Set `config_entry_id` when more than one Deco entry is loaded.

The result includes the last connection types reported by each Deco: **LAN**
(Ethernet) or Wi-Fi bands such as **2.4 GHz** and **5 GHz**. It lists both
bands when reported, without claiming which one carried the ping. An empty
`connections` list means there was no recognized backhaul type. The original
`backhaul` value is retained when available.

No ICMP reply does not mean the Deco is offline. A missing address and an
unavailable probe are reported separately. This check is manual and measures
only the path from Home Assistant to each Deco. It does not measure internet
speed, client connectivity, or Wi-Fi interference.

Response time is the time for a ping to go from Home Assistant to the Deco and
back. The average uses only replies that arrived. Compare repeated checks
before drawing conclusions, especially across wired and Wi-Fi nodes.
See the [mesh check guide](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#mesh-health-check).

## Troubleshooting

- [Installation and migration](https://github.com/dkwolf1/ha-deco/wiki/Installation)
- [Wrong or missing clients and other common errors](https://github.com/dkwolf1/ha-deco/wiki/Troubleshooting)
- [Syslog setup, limits and troubleshooting](https://github.com/dkwolf1/ha-deco/wiki/Syslog)
- [Collect diagnostics before opening a bug](https://github.com/dkwolf1/ha-deco/wiki/Diagnostics-and-Bug-Reports)

### Timeout error

Check the main Deco address, local network reachability and whether another
owner session is open. See [timeouts and slow polling](https://github.com/dkwolf1/ha-deco/wiki/Troubleshooting#timeouts-and-slow-polling).

## Credits and support

Thanks to [Amos Yuen](https://github.com/amosyuen) for the
[original integration](https://github.com/amosyuen/ha-tplink-deco), and to
[@oncleben31](https://github.com/oncleben31) and [@Ludeeus](https://github.com/ludeeus)
for the [Cookiecutter](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component)
and [integration blueprint](https://github.com/custom-components/integration_blueprint)
templates. Thanks to [Roy (@HiDiHo01)](https://github.com/HiDiHo01) for proposing
HTTPS fingerprint verification, and to all [contributors](https://github.com/dkwolf1/ha-deco/graphs/contributors).

[Contributing guidelines](CONTRIBUTING.md) · [Report an issue](https://github.com/dkwolf1/ha-deco/issues) · [Support on Ko-fi](https://ko-fi.com/dkw1988)
