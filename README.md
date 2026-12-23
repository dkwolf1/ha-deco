# TP-Link Deco for Home Assistant

[![Latest release](https://img.shields.io/github/v/release/dkwolf1/ha-deco)](https://github.com/dkwolf1/ha-deco/releases/latest)
[![Documentation](https://img.shields.io/badge/docs-Wiki-blue)](https://github.com/dkwolf1/ha-deco/wiki)
[![Home Assistant 2025.12+](https://img.shields.io/badge/Home%20Assistant-2025.12%2B-blue)](https://www.home-assistant.io/)
[![MIT license](https://img.shields.io/github/license/dkwolf1/ha-deco)](LICENSE)

Monitor and control your TP-Link Deco mesh locally with Home Assistant.
Maintained by [Dennis (@dkwolf1)](https://github.com/dkwolf1).

[Installation](#installation) · [Configuration](#configuration-important-please-read) · [Wiki](https://github.com/dkwolf1/ha-deco/wiki) · [Roadmap](https://github.com/users/dkwolf1/projects/2)

## What you can do

- **Monitor the mesh:** see online status, client trackers, Ethernet and
  Wi-Fi links, throughput, and diagnostics.
- **Manage nodes and clients:** reboot Decos, choose a fallback for an
  unknown wired uplink, or enable optional client blocking and renaming.
- **Manage Wi-Fi on supported firmware:** scan and optimize channels or
  control Guest and IoT Wi-Fi. Read-only Wi-Fi status also works independently.
- **Troubleshoot:** run a mesh health check, download a system log, or
  [forward logs to a syslog server](https://github.com/dkwolf1/ha-deco/wiki/Syslog).

Availability varies by model and firmware. See the [compatibility guide](https://github.com/dkwolf1/ha-deco/wiki/Supported-Devices-and-Firmware).

## Installation

Home Assistant **2025.12.0 or newer** and local access to the main Deco are
required. Sign in with `admin` and the Deco **owner** password.

<!-- ha-marketplace:exclude-start -->

### Marketplace / HACS

Add `dkwolf1/ha-deco` as a custom integration repository in Marketplace or
HACS. Install it, restart Home Assistant, then add **TP-Link Deco** under
**Settings > Devices & services**. See the [installation guide](https://github.com/dkwolf1/ha-deco/wiki/Installation)
for manual installation or migration.

[![Open the repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dkwolf1&repository=ha-deco&category=integration)

<!-- ha-marketplace:exclude-end -->

### Switch from the original repository

Both repositories use the same domain, `tplink_deco`, and cannot be installed
side by side. If Marketplace says **TP-Link Deco is in use**, cancel the
uninstall prompt rather than deleting the integration and its entities. Read
the [migration guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#switching-from-the-original-repository)
first.

## Configuration (Important! Please Read)

Open **Settings > Devices & services > TP-Link Deco** to configure your mesh.
See the [configuration guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration)
for connection settings, polling, trackers, optional controls, and logs.

### Login credentials

Use the username `admin` with the TP-Link **owner** password. The integration
uses the local Deco web login, not the email address used by the mobile app.

#### Manager account

Use a separate manager account for day-to-day use of the Deco app. Manager
credentials do not work in the integration. Owner logins in the app or browser
can interrupt the integration's session. See the [login guide](https://github.com/dkwolf1/ha-deco/wiki/Installation#recommended-account-arrangement).

### HTTPS and certificate fingerprints

Prefer standard HTTPS verification or an independently verified certificate
fingerprint. A failed pin check does not fall back to HTTP. Legacy HTTP is
unencrypted, and HTTPS without verification cannot confirm the Deco's identity.
See [HTTPS setup and fingerprint replacement](https://github.com/dkwolf1/ha-deco/wiki/Configuration#https-certificate-fingerprint).

Since **v4.9.1**, **Settings > System > Repairs** can help replace a changed
main Deco HTTPS fingerprint even when the integration cannot finish setup.
Verify the new fingerprint before confirming. The repair tests the pinned
connection before updating the existing entry; no entities are removed.

### Mesh topology

For a wired satellite with no reported uplink, you can choose its upstream Deco
under **Mesh topology**. Reported links take priority. Leave the choice blank if
the upstream Deco is unknown. See the [mesh topology guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#mesh-topology).

### DHCP address reservations

In **v4.7.0**, supported Deco meshes can expose a DHCP reservations table,
`reserved_ip` on client trackers, and the main Deco's **Operating mode**.
Reading does not require the experimental write option.

Adding a client's current IPv4 address and, since **v4.8.0**, removing a
reservation are **experimental and off by default**. Both require a
supported Deco in router mode that provides DHCP. Removing a reservation
requires explicit confirmation. **Adding or removing a reservation may
briefly interrupt Wi-Fi.** See the
[DHCP reservations guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#dhcp-reservations).

### Satellite CPU and memory

Since **v4.8.0**, supported satellites can expose their own CPU and memory
sensors. Enable them per node in **Satellite performance (experimental)**.
Home Assistant can retrieve the HTTPS fingerprints without signing in;
verify them before confirming. Since **v4.9.1**, a changed certificate can be
repaired per satellite. A login rejection is reported separately. See the
[satellite performance guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#satellite-performance).

### Deco LEDs

Since **v4.9.0**, **Show experimental LED status** under **LED control** adds a
diagnostic sensor for the configured LED mode of supported Decos. It reuses
the configured Wi-Fi optimization connection without running a scan.
Administrators can change the LED mode or off schedule of a Deco with its own
profile. This requires individual LED control in the Deco app. Nodes that
follow the main Deco reflect changes to it and cannot be changed separately.
See the [LED guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#deco-leds).

Since **v4.9.1**, a changed main Deco SSH key can be repaired under **Settings >
System > Repairs**. This affects LED controls and Wi-Fi optimization, not the
main Deco's HTTPS certificate. See the
[SSH fingerprint guide](https://github.com/dkwolf1/ha-deco/wiki/Configuration#ssh-fingerprint-changes).

## Entities

<a name="-entities"></a>

Find trackers, sensors, diagnostics, and controls on each Deco's device page.
Some entities are disabled by default. See the
[entity reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions)
or use the separate [Deco Lovelace card](https://github.com/dkwolf1/ha-tplink-card)
to display the mesh in a dashboard.

<a name="notify-on-new-entities"></a>

See the [new tracker notification example](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#notify-when-a-client-tracker-is-created)
for an automation that runs when Home Assistant registers a tracker.

## Actions

Use **Developer tools > Actions**, a script, or an automation. The
[action reference](https://github.com/dkwolf1/ha-deco/wiki/Entities-and-Actions#actions)
lists data parameters and runnable examples.

<a name="-services"></a>
<a name="-actions-services"></a>

### Schedule Wi-Fi scans and optimization

See the [Wi-Fi automation blueprint and YAML example](https://github.com/dkwolf1/ha-deco/wiki/Configuration#import-the-wi-fi-optimization-blueprint)
for scheduled scans, optional optimization, and channel-change notifications.
Optimization can briefly disconnect Wi-Fi.

### Check mesh health

**Check mesh health** reports ping replies and response times from Home
Assistant to each Deco. It does not measure internet speed or Wi-Fi
interference. The last result is restored after a restart or integration
reload; no new check runs automatically.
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
