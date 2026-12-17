# Ally X20 RGB Control

Focused Decky Loader RGB controls for the ASUS ROG Xbox Ally X RC74XA's
joystick rings. The plugin controls USB VID:PID `0B05:1B4C` through the
hidraw-backed LampArray endpoint without root access, kernel modules, or
system-wide changes.

The backend discovers interface 0 by VID, PID, usage page, and usage. It reads
the LampArray attributes report dynamically and supports:

- 4-lamp firmware with identity mapping
- 8-lamp RC74XA firmware with the verified pairs:
  - Left bottom: lamps 0 and 3
  - Left top: lamps 1 and 2
  - Right top: lamps 5 and 6
  - Right bottom: lamps 4 and 7
- No other lamp counts (the plugin reports a clear error instead of guessing)

## Decky integration

The frontend follows the current Decky 4 plugin pattern used by established
ROG Ally plugins: `@decky/api` callable methods, `@decky/ui` components,
`api_version: 1`, and the standard plugin `name`/`titleView` export shape. The
Decky integration was modeled on [Decky Ally RGB by Dragonk](https://github.com/Dragonk/decky-ally-rgb).
Its device protocol is not copied: this RC74XA build intentionally keeps the
hardware-verified LampArray HID path and does not add root flags, sysfs writes,
or Dynamic Lighting replacement.

The compact rainbow-track and brightness controls are inspired by
[HueSync](https://github.com/honjow/HueSync)'s Decky interaction pattern. The
implementation and rendering are native to this plugin.

## Features

- Quick Access with six effects: No LED, Solid, Breathing, Rainbow, Flash, and
  Circle
- Continuous brightness control from 0% to 100%
- Smooth animated effects rendered at 60 fps through one persistent HID session
- Conditional 0–100% speed control for animated effects
- Full color spectrum for single-color effects
- Live hardware availability and error feedback
- Settings persisted in Decky's plugin settings directory
- Best-effort restore from plugin load and Decky resume lifecycle hooks
- Rootless HID FEATURE report control
- Portable discovery; no usernames or device paths are hard-coded

## Prerequisites

**Runtime:** Decky Loader and Python 3. The plugin uses Python's standard
library to access Linux hidraw directly when hidapi is unavailable. No Python
packages are installed system-wide.

**Build:** Node.js 18+ and npm. Building happens on the machine creating the
release; an end user does not need Node.js.

## Build

```bash
npm install
npm run lint
npm run typecheck
npm test
npm run build
npm run package
```

`npm run build` produces `dist/index.js`, the bundle Decky loads.

## Create an installable zip

After a successful frontend and backend build, `npm run package` creates
`ally-x20-rgb-control.zip` with the required top-level plugin directory:

```bash
bash scripts/package.sh
```

Install the zip with the Decky Loader plugin browser, or unpack it into a new
plugin directory under Decky's `homebrew/plugins` directory. Restart Decky
Loader after copying files manually. The `package/` staging directory is not
needed at runtime.

## Test on hardware

1. Confirm the endpoint appears as `0B05:1B4C`, interface 0, usage page
   `FF59` (or `59`), usage 1.
2. Open the plugin in Quick Access and choose a mode. Each selection applies
   immediately.
3. For Solid, Breathing, Flash, or Circle, choose the base color from the
   spectrum control.
4. Adjust brightness from 0% to 100% and confirm it tracks smoothly.
5. Choose **No LED** to send black/RGBI-off colors.

## Troubleshooting

### Device or permissions error

The plugin does not use `sudo`. First verify the current user's ACL grants
access to the LampArray hidraw device:

```bash
getfacl /dev/hidraw0
```

The actual hidraw number can differ; identify it by VID/PID and interface:

```bash
for node in /dev/hidraw*; do
  udevadm info -q property -n "$node" |
    grep -q 'ID_VENDOR_ID=0b05' || continue
  udevadm info -q property -n "$node" |
    grep 'ID_MODEL_ID=1b4c' && printf '%s\n' "$node"
done
```

The tested RC74XA was already ACL-accessible as its login user, so an ACL rule
is optional and should not normally be installed. If a distribution is missing
the session-device ACL, an administrator may install this optional local rule:

```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1b4c", MODE="0660", TAG+="uaccess"
```

Save it as `/etc/udev/rules.d/60-rog-ally-lamparray.rules`, reload udev rules,
and reconnect/reboot. This grants user-session access to hidraw endpoints only;
it does not grant broad root privileges to the plugin. Do not add setuid
permissions or make Decky run as root.

### Unsupported LampCount

Only 4 and 8 are intentionally accepted. New firmware with a different count
must be mapped and tested before it can be enabled safely.

### Settings restored but colors do not change

Check the Quick Access status for the backend error. This plugin intentionally
does not use sysfs packed-color or the HHD zone-sync path, and it never replaces
or modifies `hid_asus_ally` or other kernel modules.

## Development

Backend behavior and report construction can be tested without hardware:

```bash
npm test
```

The tests cover exact FEATURE report bytes, 4/8-lamp mappings, strict color
validation, endpoint selection, and unknown-count rejection.
