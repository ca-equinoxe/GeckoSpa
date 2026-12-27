# GeckoSpa

Local web controller for a Gecko Alliance in.touch 2 spa. The server talks to the spa on the LAN over UDP port 10022. It does not use the Gecko cloud.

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
