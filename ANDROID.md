# GeckoSpa for Android

The Android app runs the same local spa controller on the phone. It talks to the in.touch 2 module on the current Wi-Fi network over UDP 10022. It does not need the Linux server and it does not use the Gecko cloud.

## What you can install now

After a successful build:

- Sideload APK: `android/app/build/outputs/apk/debug/app-debug.apk`
- Play upload bundle: `android/app/build/outputs/bundle/release/app-release.aab`

The phone must be on the same Wi-Fi as the spa. Enable USB debugging or copy the APK to the phone and open it.

```bash
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

## Rebuild

```bash
cd gecksospa/android
./build.sh
```

The build uses JDK 17, Android SDK 36, Python 3.13, and Chaquopy. `local.properties` points at this machine's SDK.

## Play Store

This project can produce a Play-ready Android App Bundle. Publishing still needs your Play Console account:

1. Create an app in [Google Play Console](https://play.google.com/console).
2. Host `PRIVACY.md` at a public HTTPS URL and paste that URL into the store listing. Play requires a privacy policy for this app because it uses local network and notification permissions.
3. Upload `app-release.aab`.
4. Use Play App Signing. Keep `android/keystore/geckospa-upload.jks` and `android/keystore.properties` private. They are the upload key for this machine.
5. Complete the content rating, target audience, and Data safety forms. Declare that the app does not collect or share user data. Declare local network use.
6. Provide a short description, full description, 512×512 icon (`android/play/icon-512.png`), feature graphic, and phone screenshots.
7. Because geckolib is GPLv3, the store listing and the app must offer the corresponding source. Keep this repository available to anyone who receives the app, and leave `LICENSE` in the project.

Suggested listing text:

- Title: GeckoSpa
- Short description: Unofficial local control for a Gecko in.touch 2 spa
- Full description: Unofficial local controller for a Gecko Alliance in.touch 2 spa. Control water temperature, pumps, lights, water care, and maintenance reminders. The phone talks to the spa on your Wi-Fi network. No cloud account is required. This app is not affiliated with, endorsed by, or sponsored by Gecko Alliance. Gecko, Gecko Alliance, and in.touch are trademarks of their respective owners. Spa communication uses geckolib by Gazoodle, licensed under GPLv3. Source code: https://github.com/ca-equinoxe/GeckoSpa. This app can control high-voltage spa equipment. Use is at the operator's own risk. The operator is entirely responsible for network security. No assurance of secure operation is express or implied.

Package name: `org.geckospa.controller`

The app is not published until you upload it in Play Console.

## Safety

The Android app can control high-voltage spa equipment, including pumps, heaters, blowers, and lights. Use is at the operator's own risk. The operator assumes full risk for any failure to perform, damage, loss of life, injury, or destruction of property.

The operator is entirely responsible for network security, including the Wi-Fi network, phone, and who can reach the spa or the app. The authors are not responsible for network security. No assurance of secure operation is express or implied.

The app must not be installed or used unless the operator has read [DISCLAIMER.md](DISCLAIMER.md) and accepts every term in it. If the operator does not accept the disclaimer, the operator must not install or use the app.

The in-app page credits geckolib by Gazoodle, states that the app is unofficial, and points to the GPLv3 source at https://github.com/ca-equinoxe/GeckoSpa.
