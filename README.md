# TP-Link Deco

[![GitHub Release](https://img.shields.io/github/v/release/dkwolf1/ha-deco?style=for-the-badge)](https://github.com/dkwolf1/ha-deco/releases)
[![GitHub Activity](https://img.shields.io/github/commit-activity/y/dkwolf1/ha-deco?style=for-the-badge)](https://github.com/dkwolf1/ha-deco/commits/main)
[![Wiki](https://img.shields.io/badge/docs-wiki-blue?style=for-the-badge)](https://github.com/dkwolf1/ha-deco/wiki)
[![License](https://img.shields.io/github/license/dkwolf1/ha-deco?style=for-the-badge)](LICENSE)

[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?style=for-the-badge)](https://github.com/pre-commit/pre-commit)
[![Black](https://img.shields.io/badge/code%20style-black-000000.svg?style=for-the-badge)](https://github.com/psf/black)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge)](https://hacs.xyz)

[![Maintained](https://img.shields.io/badge/maintained-yes-brightgreen?style=for-the-badge)]()
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.12%2B-blue?style=for-the-badge)](https://www.home-assistant.io/)

---

## 🚀 Overview

Independently maintained by [Dennis (@dkwolf1)](https://github.com/dkwolf1).

This integration provides local polling control and diagnostics for TP-Link Deco systems within Home Assistant.

For installation, configuration, troubleshooting, diagnostics, and firmware notes, see the [TP-Link Deco Wiki](https://github.com/dkwolf1/ha-deco/wiki).

**Switching from `amosyuen/ha-tplink-deco`?** If Marketplace shows **TP-Link Deco is in use**, cancel the uninstall prompt. To keep your existing Deco configuration, devices, and entity IDs, stay on the original installation for now. See the [migration guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#switching-from-the-original-repository) for details.

For a dashboard view of your mesh, see the optional [TP-Link Deco Lovelace card (ha-tplink-card)](https://github.com/dkwolf1/ha-tplink-card). It shows mesh topology, connected clients, throughput, Wi-Fi status, and API diagnostics. Install the card separately after configuring the integration.

See the [public ha-deco roadmap](https://github.com/users/dkwolf1/projects/2) for ideas, work in progress, and shipped features.

> **New in v4.2.0:** On-demand Wi-Fi scanning and optimization, plus **Guest Wi-Fi**
> and **IoT Wi-Fi 2.4 GHz** switches. These optional controls are off by default.
> Scanning, optimization, and both switches were tested on a Deco X50
> (hardware 1.0, firmware 1.11.1 Build 26081714 Rel. 32981). A
> [mixed Deco XE75 mesh and a Deco XE75 Pro](https://github.com/dkwolf1/ha-deco/discussions/29)
> were community-tested for manual optimization only. See the
> [reported hardware and firmware](https://github.com/dkwolf1/ha-deco/wiki/Supported-Devices-and-Firmware#experimental-wi-fi-controls).
> There is no guarantee on other models, hardware
> revisions, or firmware. See the [Wi-Fi setup guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#experimental-wi-fi-switches).
>
> **Device page change in v4.2.0:** Polling and client management controls
> appear under **Configuration** instead of **Controls**. Existing entity IDs
> and automations are unchanged.

> **New in v4.4.0:** Wi-Fi scan and optimization actions for automations.
> They are off by default and do not replace the manual buttons.
> See the [automation setup and safety notes](https://github.com/dkwolf1/ha-deco/wiki/Configuration#wifi-scan-and-optimization-automations).

See the [syslog setup and troubleshooting guide](https://github.com/dkwolf1/ha-deco/wiki/Syslog) for the optional forwarding feature introduced in v3.15.0. Existing installations do not need to enable forwarding or recreate the integration after upgrading.

---

## ✨ Features

### Diagnostics

- CPU usage (raw + smoothed)
- Memory usage (raw + smoothed)
- Backhaul and network diagnostics
- Monthly mobile data usage on supported 5G Deco firmware
- Coordinator health (last successful update, response time, timeouts, query mode,
  and last error)

### Session recovery

- Keeps the current Deco session during temporary connection drops to avoid
  unnecessary logins and session exhaustion.
- Automatically establishes a new session when the Deco rejects a stale session
  with HTTP 401/403.
- Recovers encrypted legacy sessions when a rebooted Deco returns an empty or
  invalid encrypted response.

### CPU / Memory sensors

Two types of sensors are available:

- **Raw** → direct values from the Deco (real-time, can fluctuate)
- **Smoothed** → averaged values over time (stable, ideal for dashboards)

**Use raw for:**

- debugging
- real-time monitoring

**Use smoothed for:**

- dashboards
- automations
- trend analysis

---

### Polling Control

#### Runtime control

- Pause / resume polling:

  - `tplink_deco.pause_polling`
  - `tplink_deco.resume_polling`

- Switch entity:
  - `switch.deco_polling`

Each config entry has its own polling switch. Since v3.15.0, the switch's
unique ID is scoped to that entry; the existing entity ID is preserved during
migration. Entity IDs can differ between installations. With multiple entries,
use each entry's switch rather than relying on the pause/resume actions to
select a particular mesh.

---

#### Polling interval control

Adjustable polling interval:

- 10 sec
- 30 sec (default)
- 60 sec
- 120 sec

Configurable:

- during setup
- via Home Assistant UI (select entity)

#### Deco status polling

`device_list` polling can be configured independently from client and
performance polling in the integration options. Enter an interval of at least
10 seconds, or use `0` to run `device_list` only during integration startup.

When automatic Deco status polling is disabled, client tracking and performance
updates continue normally. Deco online state, topology changes, and newly added
Deco nodes are refreshed only after reloading the integration or pressing the
`Refresh Deco status` button.

Some Deco firmware, including reported X20 firmware, may briefly interrupt
wireless-backhaul traffic while processing `device_list`. A longer interval or
startup-only mode can mitigate this firmware behavior.

---

#### Benefits

- Reduces API load
- Prevents session conflicts
- Improves stability
- Better control over performance

---

### WiFi network status

Read-only binary sensors show whether the main, guest and IoT WiFi networks are
enabled. Only networks exposed by the Deco firmware are created. The main WiFi
sensor is disabled by default because most models do not allow that network to
be switched off.

Network names (SSIDs) are not exposed by default. Enable **Show WiFi network
names on the WiFi status sensors** in the integration options to add them as
attributes. A sensor shows a single `ssid` attribute when all bands use the same
name, or one attribute per band (for example `ssid_band2_4` and `ssid_band5_1`)
when the names differ. The attribute is omitted when no name is reported.
Wireless passwords are not stored or exposed by the integration.

Wireless status uses the configured integration polling interval and does not
delay integration setup when the optional endpoint is slow or unavailable.
These status sensors remain read-only.

### Wi-Fi channel monitor

The main Deco's **Diagnostics** section shows the current channel and a separate
channel-width sensor in MHz for each band where the firmware reports those
values. The channel sensor retains width and the backhaul channel as attributes
when available. Use Home Assistant history to see when a reported value changed.

The monitor reuses the existing wireless update. It does not scan for
interference or change channels. If firmware only reports `auto` or omits the
channel, no numeric channel is shown for that band.

### Experimental Wi-Fi optimization

Enable it in the options for your Deco entry and enter the TP-Link owner email.
Home Assistant retrieves the public SSH host key from the main Deco. Check the
address and confirm the displayed fingerprint once on your trusted local
network. The integration reuses its stored owner password; no terminal or
second password is required. Initial setup can require internet access to
download the pinned dependency.

Open the main Deco device. Use **Scan Wi-Fi** under **Controls**, then
check the advice and current channels under **Diagnostics**. When optimization
is recommended, press **Optimize Wi-Fi** under **Configuration** twice
within 30 seconds as the same administrator. This may briefly disconnect Wi-Fi.
The advice comes from the Deco; it is not a list of nearby networks or an
independent interference measurement. The integration never optimizes automatically.

### Schedule Wi-Fi scans and optimization

After confirming the main Deco's SSH fingerprint, you can optionally enable
**Allow Wi-Fi scans and optimization via automations** for that Deco entry.
This option is off by default. Optimization can change channels and interrupt
Wi-Fi without a second confirmation. The manual buttons retain their existing
administrator checks and confirmation.

Use the same Deco config entry for both actions. A scan that is merely
acknowledged, or whose active and idle states are not observed, does not
permit automatic optimization. Some firmware may never expose that transition;
manual operation is still available.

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

Automated scan requests are limited to one every five minutes per entry. A
scan ID expires after five minutes and cannot be reused. The Deco's advice
is rechecked before optimization, and an unconfirmed write is not retried.

### Experimental Guest and IoT Wi-Fi switches

Enable **experimental Wi-Fi optimization** in the integration options to set
up local TMP access with the owner email and confirmed SSH fingerprint. Then
enable the switch entities from the Home Assistant entity registry.
The switches appear under **Configuration** on the main Deco and require a
Home Assistant administrator to operate.

**Guest Wi-Fi** controls the tested 2.4 GHz and 5 GHz guest bands together.
**IoT Wi-Fi 2.4 GHz** changes only that band's IoT enable flag; there is no
5 GHz IoT control, and the switch refuses to write while 5 GHz IoT is active.
Keep the IoT network set to **2.4 GHz only** in the Deco app.
Neither switch changes the main network, SSID, password, or security mode.
Switching a network off disconnects its clients. A separate Deco IoT SSID does
not by itself isolate devices from the main LAN. You can disable each switch
entity separately or turn off the experimental Wi-Fi option to remove the
optional Wi-Fi controls without affecting regular polling.

### Restart a Deco or mesh

Since v4.3.0, the Deco device page offers **Reboot Deco** under
**Configuration** once you enable the entity. A multi-node entry also offers
**Reboot mesh** on its main Deco. Both entities
are disabled by default and require a signed-in Home Assistant administrator.
The first press only shows a confirmation. Press the same button again within
30 seconds to send one reboot request. **Reboot mesh** targets only the online
nodes of that Deco entry and is unavailable when fewer than two are online.
Connectivity may drop during a reboot. If the request is not confirmed, wait
for the Deco to reconnect before trying again. The existing
`tplink_deco.reboot_deco` action is unchanged.

See the [reboot setup and recovery guide](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#reboot-buttons-v430).

### Client blocking and unblocking

Starting with v4.0.0, Home Assistant administrators can manage the Deco block
list for individual clients on supported firmware. Open **Settings > Devices &
services > TP-Link Deco**, then the options for the intended Deco entry. Enable
**Show experimental client blocking controls** and save. Open the **main Deco**
device (not the client device) and look for **Client access** under **Controls**
on stable v4.1.x or **Configuration** in the v4.2.0 prereleases.
In v4.1.0 and later, choose a client in step 1, then press **Block** or **Unblock**.
Use **Refresh block list** after changes in the Deco app.

The controls are off by default and were tested on a Deco X50. Updating an
existing installation of this repository to v4.0.0 requires no migration. Block list
membership describes the Deco rule, not whether a local service on that client
is reachable. Start with a device you can safely disconnect. See the
[client access guide](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#client-access-experimental)
for supported behavior and the administrator-only action.

### Client renaming

Starting with v4.1.0, administrators can rename connected clients on supported
Deco firmware. Enable **Show experimental client renaming controls** for the
intended Deco entry. On the main Deco device, use the **Client rename** controls
in order: select a client, enter and confirm a new name, then press **Apply**.
The controls move from **Controls** to **Configuration** in the v4.2.0 prereleases.
The name field holds a draft; it does not send a change on its own.

Renaming is off by default on the device page and independent of blocking.
The Deco name changes, not the Home Assistant entity ID. The integration
verifies the new name and existing client type before reporting success. See
the [client renaming guide](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#client-renaming-experimental).

### Syslog forwarding

Forwarding sends new Deco system log lines to a syslog server as RFC 5424
messages. It's off by default. To turn it on, enable **Forward the Deco system
log to a syslog server** in the integration options and enter the server's
host. Each config entry forwards its own Deco's log.

The port defaults to 514. UDP sends one datagram per line, and TCP ends each
line with a newline (RFC 6587).

If your receiver rejects startup logs because the Deco clock has not synced
yet, enable **Use Home Assistant time for syslog entries over 24 hours old**.
The forwarder then uses the time Home Assistant processes the batch for those
messages and includes the original Deco timestamp in the message. This changes
the timestamp of any forwarded entry more than 24 hours old, including valid
older entries. It is off by default and does not affect manual log downloads.

Each run downloads the whole log at the chosen level. A download can take
several seconds, and other polling waits until it finishes. The interval
defaults to 300 seconds, with a minimum of 60.

Which lines are sent:

- Lines already in the log when forwarding is enabled or the level changes
  are not sent.
- After a restart, forwarding resumes from the saved position if it can be
  matched in the Deco's retained log, subject to the per-poll limit.
- A reported send failure keeps the saved position for a later retry. UDP
  does not acknowledge delivery, so a successful send is not proof of receipt.
- The Deco sometimes returns an empty or stale log, so a run that gets an
  empty log or can't find the last lines seen sends nothing.
- If two non-empty downloads in succession cannot find the saved position,
  for example after the Deco reboots, the downloaded log is treated as new,
  subject to the same time budget and checkpointed batch handling.
- Since v3.15.3, new lines are sent oldest first in batches of up to 1000,
  without discarding the beginning of a burst. Each completed batch saves
  progress. A failed, interrupted or paused run can resume from that position
  on a later poll, provided the remaining lines are still in the Deco log.
- A line without a Deco timestamp, such as the rest of a command's output, is
  sent with the timestamp and priority of the last timestamped line before it.

The log can contain client names, MAC/IP addresses and authentication-related
protocol data. It is not automatically redacted. Syslog sends it unencrypted,
so use a server on a trusted local network and review logs before sharing.
TCP retries after a partial send can duplicate lines.

Versions v3.15.0 through v3.15.2 discarded older excess lines at the 1000-line
poll cap. Update to v3.15.3 or newer to preserve the start of fetched bursts.
Sending/checkpointing has a 30-second budget per run, with the existing
per-batch network timeouts and UDP pacing retained. Unsent lines are retried
from the saved position; there is no separate durable queue of their content.
Router log rotation, failed delivery and partial-send retries can still cause
loss or duplication. This is not a guaranteed lossless archive. Avoid
shortening the polling interval on a slow mesh merely to reduce burst size.

See [Syslog in the wiki](https://github.com/dkwolf1/ha-deco/wiki/Syslog)
for receiver configuration, UDP/TCP tests and cleanup instructions.

Forwarding isn't available on firmware that uses the legacy encrypted web
session, such as the Deco S7 firmware listed under
[Tested Devices](#tested-devices). On that firmware, the integration logs one
warning and stops forwarding until it's reloaded.

---

<a name="-services"></a>

## 🔧 Actions (services)

Use the `tplink_deco` actions in **Developer tools > Actions**, scripts, or
automations. See the [complete action reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#actions)
for parameters and examples.

| Action                            | What it does                                                                                                                                 |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `tplink_deco.pause_polling`       | Pause polling. For a specific Deco entry, use its **Polling** switch.                                                                        |
| `tplink_deco.resume_polling`      | Resume polling. For a specific Deco entry, use its **Polling** switch.                                                                       |
| `tplink_deco.reboot_deco`         | Restart the selected Deco devices using their Home Assistant device IDs. Do not select client devices.                                       |
| `tplink_deco.download_system_log` | Write the Deco system log to Home Assistant; the optional response contains the path and line count.                                         |
| `tplink_deco.set_client_blocked`  | Block or unblock a client by MAC address (experimental, administrator only).                                                                 |
| `tplink_deco.rename_client`       | Rename a connected client by MAC address without changing its entity ID (experimental, administrator only).                                  |
| `tplink_deco.scan_wifi`           | Scan the selected Deco entry. Returns `can_optimize` and, when ready, a scan ID. Requires per-entry opt-in.                                  |
| `tplink_deco.optimize_wifi`       | Apply the Deco's recommendation using a fresh, one-time scan ID for the same entry. Requires per-entry opt-in; Wi-Fi may briefly disconnect. |

---

## 🔌 Entities

Names and entity IDs can vary by language, device, and config entry. Find them
under **Settings > Devices & services > TP-Link Deco**. Some entities require
supported firmware, an integration option, or enabling in the entity registry.
See the [entity reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions).

| Where / entity type                   | Available entities                                                                                                                                                                                                                                                                           |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Controls**                          | **Refresh Deco status** and, with experimental Wi-Fi configured, **Scan Wi-Fi** on the main Deco.                                                                                                                                                                                            |
| **Configuration: polling**            | **Polling** switch and **Polling interval** selector (10, 30, 60, or 120 seconds).                                                                                                                                                                                                           |
| **Configuration: reboot**             | **Reboot Deco** per node and **Reboot mesh** on the main Deco of a multi-node entry; both disabled by default.                                                                                                                                                                               |
| **Configuration: client management**  | Optional client selectors, block and unblock buttons, block-list refresh, new-name field, and rename button.                                                                                                                                                                                 |
| **Configuration: experimental Wi-Fi** | **Optimize Wi-Fi** on the main Deco. Optional **Guest Wi-Fi** and **IoT Wi-Fi 2.4 GHz** switches are separate from the read-only status sensors and are disabled by default.                                                                                                                 |
| **Sensors**                           | Per-node upload and download, mesh totals where applicable, and mobile data usage when reported by the firmware.                                                                                                                                                                             |
| **Binary sensors**                    | **Deco online**, **Internet online**, and read-only **Main WiFi**, **Guest WiFi**, and **IoT WiFi** status. Main WiFi status is disabled by default.                                                                                                                                         |
| **Diagnostics**                       | Connected client count, IP address, BSSIDs, backhaul type and speeds, raw and smoothed CPU and memory usage, available Wi-Fi channels and widths, and optional Wi-Fi advice. Coordinator health shows response times, last successful updates, last errors, client timeouts, and query mode. |
| **Device trackers**                   | One per Deco and one per known client; enable new client trackers in the options or existing ones in the entity registry.                                                                                                                                                                    |

## Device Tracking and Topology

The integration uses the local Deco web API for node and client tracking,
throughput, diagnostics, runtime polling controls and optional firmware-specific
endpoints. Some features are unavailable on particular models or firmware.

### Device Trackers

Device trackers report whether a Deco or client is connected. Client trackers can
retain their last descriptive attributes after disconnecting. Since v4.4.0, an
online Wi-Fi report takes precedence over a competing wired report for the same
client. If multiple Deco nodes are equally plausible, the tracker does not
report a specific connected Deco.

Turn on **Enable trackers for new clients** in the integration options to enable newly registered client trackers by default. The option is off by default and does not change existing entities or override Home Assistant's **Disable new entities** setting.

By default, Home Assistant may link a client tracker to a device from another integration when both report the same MAC address. Disable **Link client trackers to devices by MAC address** in the integration options to prevent this. The tracker keeps its entity ID and exposes the MAC as a state attribute, but no longer participates in MAC-based device matching or DHCP discovery. Existing client devices can then be removed manually; Deco devices remain protected.

#### Common Attributes

| Attribute       | Example Values (comma separated) |
| --------------- | -------------------------------- |
| mac             | 1A-B2-C3-4D-56-EF                |
| ip_address      | 192.168.0.100                    |
| device_type     | client, deco                     |
| connection_type | wired, band5, band2_4            |

#### Client Attributes

| Attribute            | Example Values (comma separated) |
| -------------------- | -------------------------------- |
| interface            | main, guest                      |
| down_kilobytes_per_s | 10.25                            |
| up_kilobytes_per_s   | 11.75                            |
| deco_device          | living_room                      |
| deco_mac             | 1A-B2-C3-4D-56-EF                |

#### Deco Attributes

| Attribute              | Example Values (comma separated) |
| ---------------------- | -------------------------------- |
| hw_version             | 2.0                              |
| sw_version             | 1.5.1 Build 20210204 Rel. 50164  |
| device_model           | x60                              |
| internet_online        | false, true                      |
| master                 | false, true                      |
| bssid_band2_4          | A1:B2:C3:D4:E5:F6                |
| bssid_band5            | A1:B2:C3:D4:E5:F6                |
| backhaul_bssid_band2_4 | A1:B2:C3:D4:E5:F6                |
| backhaul_bssid_band5   | A1:B2:C3:D4:E5:F6                |
| signal_band2_4         | 3                                |
| signal_band5           | 4                                |
| deco_device            | living_room                      |
| deco_mac               | 1A-B2-C3-4D-56-EF                |

For Deco trackers, `deco_device` and `deco_mac` are only reported when the
integration can resolve a non-master node's uplink.

### Devices

Each Deco node has its own Home Assistant device. Client trackers are separate
entities and can be linked by MAC address to an existing Home Assistant
device. Use the tracker attributes to see which Deco a client is connected to
when the integration can determine it.

## Action Examples

### Reboot Deco

Reboots the specified decos. Example yaml:

```yaml
action: tplink_deco.reboot_deco
data:
  device_id:
    - ef41562be18e5e3057e232ffb26de9bb
    - d7f96b1f312d83f195b35ecdfbb3b02b
```

### Download System Log

Saves the Deco system log to `<config>/tplink_deco_logs/<filename>` and returns
the file path and line count. The file is the one the web UI's Save Log button
produces under Advanced > System > System Log.

```yaml
action: tplink_deco.download_system_log
data:
  config_entry_id: 01JABCDEF0123456789ABCDEFG # required with more than one Deco entry
  filename: deco.log # optional, defaults to deco-<timestamp>.log
  log_level: WARNING # optional, defaults to ALL
response_variable: system_log
```

Use **Developer tools > Actions** to run the action interactively. Select the
Deco entry there when more than one is loaded. `response_variable` is for a
script or automation; omit it in the interactive action editor. The response
contains the saved `path` and `line_count`. An existing file with the same name
is overwritten; omit `filename` to use a timestamped name.

Downloaded router logs are not automatically redacted and can contain
authentication-related data as well as network/client identifiers. This is
different from the integration's redacted Home Assistant diagnostics file.

The action isn't available on firmware that uses the legacy encrypted web
session, such as the Deco S7 firmware listed under
[Tested Devices](#tested-devices).

Since v3.15.2, plain-text, gzip-compressed and tar-packaged log snapshots are
decoded automatically, including compressed responses without a correct
`Content-Encoding` header. This applies to both manual downloads and syslog
forwarding, including the reported BE65 and BE9300 firmware variants. Only
the selected regular log file is read from an archive; nothing is extracted
to disk. No configuration changes are required.

<!-- ha-marketplace:exclude-start -->

{% if not installed %}

## Installation

### Marketplace / HACS

Use the button below to add `dkwolf1/ha-deco` as a custom integration repository in Marketplace or HACS, then install it and restart Home Assistant. This repository is not yet in the default catalog.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dkwolf1&repository=ha-deco&category=integration)

### Manual

1. Using the tool of choice open the directory (folder) for your [HA configuration](https://www.home-assistant.io/docs/configuration/) (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `tplink_deco`.
4. Download _all_ the files from the `custom_components/tplink_deco/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant

When updating manually, back up the existing integration directory, use all
files from the same published release (including new modules and translation
files), and restart Home Assistant fully. Do not delete the configured
integration or its entity registry to update the files. Do not mix files from
different releases or copy an extra nested `tplink_deco` directory.

{% endif %}

<!-- ha-marketplace:exclude-end -->

## Configuration (Important! Please Read)

Config is done in the HA integrations UI.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tplink_deco)

### Host

The IP address of the main deco which you visit in the browser to see the web admin page. Example: `http://192.168.0.1`. Some decos use https, so if you have trouble connection, try using `https` e.g. `https://192.168.0.1`.

### Login Credentials

The login credentials **MUST** be the deco **owner** credentials and the username should be left as **admin**. Manager credentials will **NOT** work.

Also whenever the owner logs in, all other sessions for the owner will be logged out. So if you log in with the owner credentials in the mobile app, it will cause the integration to be logged out, sometimes resulting in 403 errors. Since the integration has built in retry on auth errors, the integration will re-login, but that will logout your mobile app login session.

Recommend that you create a separate manager account with full permissions to manage the router manually in the mobile app and use the owner credentials only for this integration. If you need to use the owner account to do some manual management, recommend disabling this integration temporarily. Steps to create a manager account:

1. Log out of the deco app
2. Sign up for a new account with a different email address
3. Log out of the deco app
4. Login to original admin account
5. Go to the "More" section and look for "Managers"
6. Add the email address of the new account
7. Log out of the app
8. Login using the new manager account you've just created

### Timeout Seconds

How many seconds to wait until request times out. You can increase this if you get a lot of timeout errors from your router.

Note: The router also has its own timeout so increasing this may not help.

### Timeout Error Retry Count

How many times to retry timeout errors for one request. You can increase this if you get a lot of timeout errors from your router.

### Verify SSL Certificate

Turn off this config option if your browser gives you a warning that the SSL certificate is self-signed when you visit the router host IP in your browser.

### Client Name Prefix

Prefix to prepend to client name. Example: Value of "Client" for "Laptop" client will result in "Client Laptop".

### Client Name Postfix

Postfix to append to client name. Example: Value of "Client" for "Laptop" client will result in "Laptop Client".

### Deco Name Prefix

Prefix to prepend to deco name. Example: Value of "Deco" for "Living Room" deco will result in "Deco Living Room".

### Deco Name Postfix

Postfix to append to deco name. Example: Value of "Deco" for "Living Room" deco will result in "Living Room Deco".

### Disable new entities

If you prefer new entities to be disabled by default:

1. In the Home Assistant (HA) UI go to "Configuration"
2. Click "Integrations"
3. Click the three dots in the bottom right corner fo the TP-Link Deco integration
4. Click "System options"
5. Disable "Enable newly added entities"

## Notify on new entities

You can get notified by new entities by listening to the `entity_registry_updated` event. Here's an example automation:

```yaml
- alias: Notify New Wifi Device
  mode: parallel
  max: 100
  trigger:
    - platform: event
      event_type: entity_registry_updated
      event_data:
        action: create
  variables:
    id: "{{ trigger.event.data.entity_id }}"
  condition:
    - condition: template
      value_template: "{{ id.split('.')[0] == 'device_tracker' }}"
    - condition: template
      value_template: "{{ id in integration_entities('tplink_deco') }}"
  action:
    - alias: Wait a little while to make sure the entity has updated with new state
      wait_template: "{{ states(id) not in ['unknown', 'unavailable'] }}"
      timeout:
        minutes: 1
    - service: notify.mobile_app_phone
      data:
        title: "{{ state_attr(id, 'friendly_name') or id }} connected to WiFi"
        message: >-
          {{ id }} connected to
          {{ state_attr(id, 'interface') }}
          {{
            state_attr(id, 'connection_type')
              | regex_replace('band', '')
              | regex_replace('_', '.')
              | regex_replace('$', 'G')
          }}
          through
          {{ state_attr(id, 'deco_device') }}
        data:
          group: wifi-new-device
          clickAction: "entityId:{{ id }}"
```

Resulting notification looks like:

```yaml
title: "Amos Phone connected to WiFi"
message: "device_tracker.amos_phone_wifi connected to main 5G through Guest Room"
```

## Tested Devices

- Deco M4
- Deco M5
- Deco M9 Plus
- Deco P7
- Deco P9
- Deco PX50
- Deco S4
- Deco S7 (1.3.0 Build 20220609 Rel. 64814)
- Deco X20
- Deco X50
- Deco X60
- Deco X68
- Deco X73-DSL(1.0)
- Deco XE75
- Deco X90
- Mercusys Halo H70X
- Mercusys Halo H80X

The Deco S7 firmware listed above uses a legacy encrypted local-web session over
HTTP. The integration detects and handles this authentication and request format,
including numeric values returned as strings by the legacy API.

## Known Issues

### Syslog sends nothing or reports the 1000-line cap

The receiver must listen on the exact host, port and UDP/TCP protocol configured
in the integration. Inbound firewall rules must match that protocol, and a VPN
or network isolation can prevent delivery. The first successful download after
enabling forwarding only records a starting point; allow a later poll to send
new lines. The default interval is five minutes.

A successful UDP send does not confirm receipt. On v3.15.0 through v3.15.2,
cap warnings mean older excess lines were skipped; update to v3.15.3 or newer
for chronological, checkpointed batches. See the
[syslog guide](https://github.com/dkwolf1/ha-deco/wiki/Syslog) for details.

### Deprecated connection-class warning

The `CONN_CLASS_CLOUD_POLL` warning from this integration is resolved in
v3.15.0. Update all integration files and fully restart Home Assistant. An old
log entry can remain visible after the fix; check its timestamp. Warnings
from other integrations require fixes in those integrations.

### Timeout Error

Some routers give a lot of timeout errors like `Timeout fetching tplink_deco`, which cause the devices to be unavailable. This is a problem with the router. Potential mitigations:

- Rebooting the router
- Increasing [timeout seconds](#timeout-seconds) in integration config
- Increasing [timeout error retry count](#timeout-error-retry-count) in integration config

### Extra Devices

You may see extra devices show up under the Tp-Link deco integration as per https://github.com/amosyuen/ha-tplink-deco/issues/73. This is expected because the entities use macs for their unique ID. If there is another integration that exposes the same device using their mac, Home Assistant will combine the info from devices that have the same unique ID. This is working as intended since they represent the same device.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](https://github.com/dkwolf1/ha-deco/blob/main/CONTRIBUTING.md)

## Credits

Thanks to [Amos Yuen](https://github.com/amosyuen) for creating the [original integration](https://github.com/amosyuen/ha-tplink-deco).

Thank you to all contributors. The v3.15.0 system-log and compatibility work
includes contributions from [@alunduil](https://github.com/alunduil),
[@gappleby](https://github.com/gappleby), [@rjullien](https://github.com/rjullien),
[@SJRepos](https://github.com/SJRepos), [@misa1515](https://github.com/misa1515)
and [@dkwolf1](https://github.com/dkwolf1). See the release notes and commit
history for individual contributions.

[![Community Forum][forum-shield]][forum]

This project was generated from [@oncleben31](https://github.com/oncleben31)'s [Home Assistant Custom Component Cookiecutter](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component) template.

Code template was mainly taken from [@Ludeeus](https://github.com/ludeeus)'s [integration_blueprint][integration_blueprint] template

---

[integration_blueprint]: https://github.com/custom-components/integration_blueprint
[black]: https://github.com/psf/black
[black-shield]: https://img.shields.io/badge/code%20style-black-000000.svg?style=for-the-badge
[commits-shield]: https://img.shields.io/github/commit-activity/y/dkwolf1/ha-deco.svg?style=for-the-badge
[commits]: https://github.com/dkwolf1/ha-deco/commits/main
[hacs]: https://hacs.xyz
[hacsbadge]: https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge
[exampleimg]: example.png
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/dkwolf1/ha-deco.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40dkwolf1-blue.svg?style=for-the-badge
[pre-commit]: https://github.com/pre-commit/pre-commit
[pre-commit-shield]: https://img.shields.io/badge/pre--commit-enabled-brightgreen?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/dkwolf1/ha-deco.svg?style=for-the-badge
[releases]: https://github.com/dkwolf1/ha-deco/releases
[user_profile]: https://github.com/dkwolf1

## Support

If you find ha-deco useful, you can [support its maintenance on Ko-fi](https://ko-fi.com/dkw1988).
