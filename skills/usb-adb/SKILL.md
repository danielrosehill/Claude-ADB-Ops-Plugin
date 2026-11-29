---
name: usb-adb
description: Connect adb to an Android phone over a USB cable - turn on Developer options and USB debugging, authorise the computer's key, fix "unauthorized", "no permissions" and "device not listed", and use the cable to hand the phone over to Wi-Fi (`adb tcpip 5555`). Use for "connect my phone by USB", "USB debugging", "adb doesn't see my phone", "phone shows unauthorized", or when wireless debugging keeps switching itself off.
---

# adb-ops: usb-adb

USB is the fallback that always works: no pairing code, no port to find, and it survives
Wi-Fi drops. It is also the way to get a phone onto a **fixed Wi-Fi port** (step 5), which is
the cure for wireless debugging that keeps switching itself off.

## 1. On the phone (once)

1. Settings → About phone → Software information (Samsung) or About phone (Pixel, OnePlus):
   tap **Build number** seven times. Enter the PIN if asked.
2. Settings → Developer options → **USB debugging** on.
3. Samsung, One UI 6+: if Developer options will not stay on or USB debugging is greyed out,
   Settings → Security and privacy → **Auto Blocker** off (it blocks USB commands).
4. Plug in with a **data** cable (many charging cables have no data lines). If the phone asks
   what the USB connection is for, "File transfer" or "No data transfer" both work for adb.

## 2. On the computer

```bash
adb devices -l
```

| State shown | Meaning | Fix |
|---|---|---|
| `<serial> device` | Ready | Go on. |
| `<serial> unauthorized` | Phone has not accepted this computer's key | Unlock the phone: an "Allow USB debugging?" dialog shows the key fingerprint. Tick "Always allow from this computer", tap Allow. No dialog: Developer options → **Revoke USB debugging authorisations**, unplug, replug. |
| `no permissions (user in plugdev group; are your udev rules wrong?)` | Linux: the USB node is root-only | Install the rules: Debian/Ubuntu `sudo apt install android-sdk-platform-tools-common`, Fedora `android-tools`; then `sudo udevadm control --reload && sudo udevadm trigger`, replug. Make sure the user is in `plugdev`. |
| nothing listed | Cable, port or mode | Check `lsusb` shows the phone (Samsung `04e8:`, Google `18d1:`, OnePlus `2a70:`/`22d9:`). Not there: try another cable/port. There but no adb: toggle USB debugging off and on, `adb kill-server`, replug. |
| `offline` | adb server and phone disagree | `adb kill-server && adb devices`; replug. |

With several phones attached, address one: `adb -s <serial> ...`. The serial is the first
column of `adb devices`.

## 3. Identify the phone

```bash
adb -s <serial> shell 'getprop ro.product.manufacturer; getprop ro.product.model; getprop ro.build.version.release; getprop ro.serialno'
```

Run `device-status` or `onboard` next if this phone is new to the workspace.

## 4. Its Wi-Fi details (for a DHCP reservation)

```bash
adb -s <serial> shell 'ip -4 addr show wlan0 | grep inet; cat /sys/class/net/wlan0/address'
adb -s <serial> shell 'dumpsys wifi | grep -m3 -E "macRandomizationSetting|mRandomizedMacAddress|factory_mac"'
```

`wlan0` shows the MAC the router sees on this network (randomised on Android 10+ unless the
network's privacy setting is "Phone MAC"/"Device MAC"). `wifi_sta_factory_mac_address` is the
hardware MAC. A reservation that lists **both** keeps working if the privacy setting is later
changed (dnsmasq/OPNsense accepts a comma-separated `hwaddr`).

## 5. Hand over to Wi-Fi on a fixed port

```bash
adb -s <serial> tcpip 5555
adb connect <phone-ip>:5555
adb devices          # the phone now shows twice: <serial> (USB) and <ip>:5555
```

Then the cable can come out. Port 5555 keeps working when Wireless debugging is switched off,
because it is adbd's legacy TCP mode, not the wireless-debugging service. It is lost at reboot
(redo this step, or let `wireless-adb`'s auto-pin do it after a wireless-debugging connect).

Each other host that connects to `:5555` needs its own key accepted: the phone shows the
"Allow USB debugging?" dialog again when that host first connects (`unauthorized` until then).

## Why wireless debugging keeps switching itself off

Read the phone's log while it is on USB:

```bash
adb -s <serial> logcat -d -b all | grep -E "AdbDebuggingManager|adbwifi" | tail -20
adb -s <serial> shell 'dumpsys wifi | grep ASSOCIATED_BSSID_EVENT | tail -5'
```

`AdbDebuggingManager: Detected wifi network change. Disabling adbwifi.` means Android saw a
new BSSID. Android turns wireless debugging off on **any** BSSID change, including the phone
moving between the 2.4 GHz and 5 GHz radios of the same access point (band steering), whose
BSSIDs differ only in the last digit (e.g. `...:63` and `...:64`). Observed on a Galaxy A23 5G,
Android 14, 2026-11-29: switched off 4 s after being switched on. Fixes, best first:

- Use the fixed port from step 5: band changes do not drop it.
- Keep re-enabling it on the phone (Tasker with `WRITE_SECURE_SETTINGS`:
  `settings put global adb_wifi_enabled 1`), and let `wireless-adb`'s autoconnect find the port.
- Stop the roaming: give the phone a single-band SSID, or turn off band steering for it on the AP.
