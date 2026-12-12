# G1 ACQ Plus (integrated)

Integrated from [Dgkncn/g1-acq-plus](https://github.com/Dgkncn/g1-acq-plus).

This directory contains tools for unlocking hidden Google One / Gemini SKUs (free trials, discounts for Pro 5TB, Ultra etc.).

## iOS (Shadowrocket)

Add this module URL in Shadowrocket:

```
https://raw.githubusercontent.com/andreidevs/exabot-verify/main/g1-acq-plus/g1-acq-v8.sgmodule
```

Then follow the instructions on the original repo for certificate setup and using https://one.google.com/g1-sku-report to switch SKUs.

**Note:** Ultra methods are currently reported as blocked by the original author (as of Dec 2026). Check the original repo for latest status.

## Android (MuMu emulator + Frida)

All scripts are in `android-mumu-scripts/`.

### Requirements
- MuMu emulator 12 (with Root enabled)
- Google Play + Google One app installed
- Frida 16.x (recommended 16.7.19) — frida-server must match
- adb connected to the emulator

### Quick start
1. Run `0_环境自检.bat` or `python setup_env.py` to check the environment.
2. Use `启动菜单.bat` or `python g1menu.py` for the interactive menu.
3. Or run specific scripts like `python g1stack.py --batch` for Pro free trial stacking.

See `android-mumu-scripts/使用说明.txt` for full Chinese instructions.

## Bot integration

Use the `/g1` command in the bot to get the module link and short instructions.

Attribution: Based on crhywun/g1-acq and extended by Dgkncn.
