# GeckoSpa

Local web controller for a Gecko Alliance in.touch 2 spa. The server talks to the spa on the LAN over UDP port 10022. It does not use the Gecko cloud.

Do not install or use GeckoSpa unless you accept the [disclaimer](DISCLAIMER.md). If you do not accept those terms, you must not use this software.

## Run

```bash
cd gecksospa
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Open `http://<this-computer>:8080` from a phone or browser on the same network.

## Discovery

By default the server broadcasts for an in.touch 2 module. To pin one spa:

```bash
SPA_IP=192.168.1.50 SPA_MAC=00:11:22:33:44:55 .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
```

`SPA_MAC` is the identifier geckolib reports for the module. Either variable may be set on its own.

## What the page controls

The page reads the connected pack and shows only the pumps, blower, waterfall, lights, switches, sensors, water-care modes, and reminders that pack exposes. Setpoint changes are checked against the pack minimum and maximum. All off turns off active pumps, blowers, and lights. Each maintenance reminder can be reset to the Gecko default interval: 30 days to rinse the filter, 60 days to clean it, 90 days to change the water, and 730 days for the spa check-up.

If the Wi-Fi or RF link drops, the server reconnects with exponential backoff. Reconnect starts another discovery immediately.

## Monitor service

`python -m app.monitor` keeps a geckolib session open and alerts when live spa data has been missing for 5 minutes, or when a valid water temperature drops below 101 in the pack's unit. When the spa comes back online after that communication alert, it sends another notice with the current water temperature, setpoint, and heater state. Alerts go to the journal, `alerts.log`, Pushover when `PUSHOVER_USER` and `PUSHOVER_TOKEN` are set, and ntfy when `NTFY_TOPIC` is set. See `deploy/monitor.env.example` and `deploy/geckospa-monitor.service`.

## Android app

The Play Store build is a standalone phone app. It runs the controller on the device and talks to the spa on the local Wi-Fi network. See [ANDROID.md](ANDROID.md).

This project uses geckolib, which is GPLv3. The license text is in [LICENSE](LICENSE).

## Attribution

The GeckoSpa application code in this repository was written by Grok 4.7.

This project is an unofficial local controller. Gecko, Gecko Alliance, and in.touch are trademarks of their respective owners. GeckoSpa is not affiliated with, endorsed by, or sponsored by Gecko Alliance.

## Open source components

GeckoSpa is built on these open source projects:

- [geckolib](https://github.com/gazoodle/geckolib) by Gazoodle, GPLv3, for in.touch 2 discovery and spa communication
- [FastAPI](https://github.com/fastapi/fastapi), [Starlette](https://github.com/encode/starlette), [Uvicorn](https://uvicorn.dev/), [Pydantic](https://github.com/pydantic/pydantic), and [websockets](https://github.com/python-websockets/websockets) for the Linux web server
- [aiohttp](https://github.com/aio-libs/aiohttp) for the Android on-device server
- [Chaquopy](https://chaquo.com/chaquopy/) for running Python on Android
- [AndroidX AppCompat](https://developer.android.com/jetpack/androidx), AndroidX Activity, AndroidX WebKit, and AndroidX Core for the Android app
- Python, the Android SDK, Gradle, and the other libraries those projects depend on

Each of those projects remains under its own license. Credit for that work belongs to its authors.

## Intellectual property

This project was created to control a privately owned spa on a local network. There was no intention to violate anyone's intellectual property, trademarks, or other rights. If you believe any material in this repository infringes your rights, please open an issue so it can be reviewed and corrected.

## Disclaimer

This software can control spa equipment connected to high-voltage electrical systems, including pumps, blowers, heaters, lights, and related pack outputs. Incorrect commands, lost communication, delayed alerts, software defects, network failures, or unexpected pack behavior can cause equipment damage, water damage, fire, electric shock, scalding, freezing, injury, or death.

Use of this app is at the operator's own risk. The operator assumes full responsibility for installation, configuration, supervision, and every command sent to the spa. The operator assumes full risk for any failure of the software to perform, including failure to control equipment, failure to report status, and failure to deliver an alert.

The operator is entirely responsible for network security, including the Wi-Fi network, router, devices, remote access, and who can reach the controller. The authors, copyright holders, contributors, and publishers are not responsible for network security. No assurance of secure operation is express or implied.

The software is provided as-is, without warranty of any kind, express or implied, including merchantability, fitness for a particular purpose, and non-infringement. To the fullest extent permitted by law, the authors, copyright holders, contributors, and publishers are not liable for any claim, damage, loss, injury, death, destruction of property, or other harm arising from use of this software.

Do not rely on this software as the only safeguard for water temperature, equipment protection, freeze protection, or personal safety. Follow the spa manufacturer's instructions, keep required electrical protection and GFCI devices in place, and comply with applicable laws and codes.

The complete terms are in [DISCLAIMER.md](DISCLAIMER.md). GeckoSpa must not be used unless the operator has read that disclaimer and accepts every term in it. If the operator does not accept the disclaimer, the operator is not authorized to install, run, or distribute the software and must not allow anyone else to use it.
