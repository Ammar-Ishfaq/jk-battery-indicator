# JK Battery Indicator

Shows your JK (Jikong) BMS battery percentage in the Ubuntu top bar, over Bluetooth.

![The menu with example readings](docs/menu.png)

- Percentage and charging state always visible
- Click for voltage, current, power, time left, temperatures and every cell
- Desktop warnings for low charge, heat, cell imbalance, BMS alarms and a lost connection
- Read-only: it only asks the BMS for readings and cannot change settings or switch anything
- Shows `--%` when there is no live reading, never an old number

## Install

```sh
./install.sh
```

Then open **JK Battery Indicator** from the applications menu and choose your battery.
It also starts at login; use `./install.sh --no-autostart` if you do not want that.

It needs a desktop that shows AppIndicator icons. Ubuntu does by default; on other
GNOME systems, add the
[AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/).
If system packages are missing, the installer tells you which ones.

To remove it: `./install.sh --uninstall`

## Using the phone app

The BMS normally accepts one Bluetooth connection at a time. Choose
**Disconnect (to use phone app)** in the menu first, and **Connect to battery** afterwards.

## Tested with

| BMS | Hardware / software | Battery | System |
|---|---|---|---|
| JK_B1A8S10P | 15H / 15.41 | 8 cells, 24 V | Ubuntu 22.04, GNOME 42, X11 |

Other models using the same Bluetooth format (JK02) may work but are untested. If the
readings do not add up, the menu says the model is not supported instead of showing them.

## Warning limits

Optional, in `~/.config/jk-battery-indicator/config.json`. Keep the `address` line and add:

```json
"limits": {"low_percent": 20, "critical_percent": 10, "hot_c": 55, "cell_gap_v": 0.15}
```

Restart the app afterwards. These are convenience warnings. They do not replace the
protection settings in the BMS.

## Development

```sh
python3 tests/test_jk.py
```

## Credits

The BMS data format was worked out by
[syssi/esphome-jk-bms](https://github.com/syssi/esphome-jk-bms) (Apache-2.0).

This is an independent project, not affiliated with Jikong. Licensed under [MIT](LICENSE).
