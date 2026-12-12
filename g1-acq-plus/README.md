# G1 ACQ Plus (integrated)

Integrated from [Dgkncn/g1-acq-plus](https://github.com/Dgkncn/g1-acq-plus).

This directory contains the Shadowrocket module for unlocking hidden Google One / Gemini SKUs (free trials, discounts for Pro 5TB, Ultra etc.).

## iOS (Shadowrocket)

Add this module URL in Shadowrocket:

```
https://raw.githubusercontent.com/andreidevs/exabot-verify/main/g1-acq-plus/g1-acq-v8.sgmodule
```

Then follow the instructions on the original repo for certificate setup and using https://one.google.com/g1-sku-report to switch SKUs.

**Note:** Ultra methods are currently reported as blocked by the original author (as of Dec 2026). Check the original repo for latest status.

## Android

For Android (MuMu emulator + Frida), clone the original repo and use the scripts in `android-mumu-scripts/`.

## Bot integration

Use the `/g1` command in the bot to get the module link and short instructions.

Attribution: Based on crhywun/g1-acq and extended by Dgkncn.
