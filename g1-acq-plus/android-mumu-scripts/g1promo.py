# -*- coding: utf-8 -*-
"""g1promo.py -- activate device-brand Google One promos via spoof + Frida.

Xiaomi/POCO/Redmi -> 3-month free pools (g1.2tb.ai.3months_eft + .1~.30)
Pixel              -> 6-month free pools (g1.2tb.ai.6months_eft + .1~.26)
g1.2tb.ai.subs_variant is scanned too (OEM offers may hang off it, e.g.
3months-eft-xiaomi-2026 / eft-6mo-pixel).

Safety gate: purchase only through ultra0_opt.confirm_zero() -- it taps
subscribe only when the amount due is 0 or the sheet says "free trial".
The expiry is verified from Play's library.db afterwards.

Frida connectivity: the device is reached over TCP (adb forward or a
direct host:port via G1_FRIDA_REMOTE), so redroid / network ADB works.

Usage:
    py g1promo.py --check                     # env self-check
    py g1promo.py --family xiaomi --dry       # scan only, no checkout
    py g1promo.py --family xiaomi             # scan + activate a $0 offer
    py g1promo.py --serial android:5555 --family pixel --dry
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time

import g1stack as G
import ultra0_opt as U

FAMILY_POOLS = {
    "xiaomi": {
        "brands": ("xiaomi", "poco", "redmi", "blackshark", "leitz"),
        "pools": (["g1.2tb.ai.3months_eft"]
                  + ["g1.2tb.ai.3months_eft.%d" % i for i in range(1, 31)]),
        "period": "P3M",
        "fast_sku": "g1.2tb.ai.3months_eft",
        "fast_offer": "eft-3months",
        "label": "3-month (Xiaomi promo)",
    },
    "pixel": {
        "brands": ("pixel",),
        "pools": (["g1.2tb.ai.6months_eft"]
                  + ["g1.2tb.ai.6months_eft.%d" % i for i in range(1, 27)]),
        "period": "P6M",
        "fast_sku": "g1.2tb.ai.6months_eft",
        "fast_offer": "eft-6months",
        "label": "6-month (Pixel promo)",
    },
}
EXTRA_SKUS = [U.PRODUCT_PRO]
RESULT_PREFIX = "G1PROMO_RESULT="


def family_for_profile(name):
    n = (name or "").lower()
    for fam, spec in FAMILY_POOLS.items():
        if any(b in n for b in spec["brands"]):
            return fam
    return ""


def detect_family():
    blob = ""
    for prop in ("ro.product.manufacturer", "ro.product.model", "ro.product.brand"):
        try:
            blob += " " + U.sh("shell", "getprop " + prop).strip().lower()
        except Exception:
            pass
    for fam, spec in FAMILY_POOLS.items():
        if any(b in blob for b in spec["brands"]):
            return fam
    return ""


def connect_serial(serial):
    if not serial:
        return
    if serial in [d[0] for d in U.list_devices()]:
        return
    if ":" in serial:
        U.note("adb connect " + serial + "...")
        try:
            U.sh("connect", serial, timeout=15)
        except Exception as exc:
            U.warn("adb connect failed: " + str(exc))
        time.sleep(1)


def setup_frida_forward():
    if os.environ.get("G1_FRIDA_REMOTE", "").strip():
        U.ok("G1_FRIDA_REMOTE already set: " + os.environ["G1_FRIDA_REMOTE"])
        return True
    try:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        r = subprocess.run(
            [U.ADB, "-s", U.SERIAL, "forward", "tcp:%d" % port, "tcp:27042"],
            capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            os.environ["G1_FRIDA_REMOTE"] = "127.0.0.1:%d" % port
            U.ok("frida forward 127.0.0.1:%d -> device:27042" % port)
            return True
        U.warn("adb forward failed: " + ((r.stderr or r.stdout or "").strip()[:160]))
    except Exception as exc:
        U.warn("adb forward failed: " + str(exc))
    return False


def ensure_frida_module():
    try:
        import frida
        ver = str(getattr(frida, "__version__", ""))
        if not ver.startswith("16."):
            U._die(
                "frida " + ver + " is unsupported (17.x removed Java bridge); "
                "install frida==16.5.9"
            )
        U.ok("frida " + ver)
        return True
    except U.EnvError:
        raise
    except Exception:
        U.note("frida missing, trying pip install frida==16.5.9...")
        return U.ensure_pip("frida", "frida", "16.5.9")


def offer_score(o, family):
    spec = FAMILY_POOLS[family]
    pools = set(spec["pools"])
    product = (o.get("product") or "").lower()
    oid = (o.get("id") or "").lower()
    score = 0
    if product in pools:
        score += 10
    if product == U.PRODUCT_PRO:
        score += 5
    if any(b in oid for b in spec["brands"]):
        score += 100
    dur = "3month" if family == "xiaomi" else "6month"
    dur_short = "3mo" if family == "xiaomi" else "6mo"
    if dur in oid or dur_short in oid:
        score += 50
    if (o.get("period") or "").upper() == spec["period"]:
        score += 40
    return score


def pick_offer(offers, family):
    best, best_score = None, 0
    for o in offers:
        if str(o.get("micros")) != "0":
            continue
        s = offer_score(o, family)
        if s > best_score:
            best, best_score = o, s
    return best


def buy_offer(pid, sku, offer_id, wait):
    import frida
    U.step("launching checkout: " + str(sku) + (" / " + str(offer_id) if offer_id else ""))
    dev = U._frida_device()
    sess = dev.attach(pid)
    res = {"offers": [], "launched": None, "setup_code": None,
           "purchase": None, "errors": [], "events": []}

    def on_msg(m, _):
        p = m.get("payload") or {}
        if len(res["events"]) < 300:
            res["events"].append(p)
        ev = p.get("ev")
        if ev == "offer":
            res["offers"].append(p)
        elif ev == "setup":
            res["setup_code"] = p.get("code")
        elif ev == "launched":
            res["launched"] = p
            U.ok("checkout launched code=" + str(p.get("code")))
        elif ev == "purchase_cb":
            res["purchase"] = p
        elif ev and ("err" in ev or ev.startswith("no_")):
            res["errors"].append(p)
            U.warn(str(ev) + ": " + str(p.get("m") or p))

    js = U.FRIDA_JS
    js = js.replace(U.BASE_PRODUCTS, 'var PRODUCTS=["' + sku + '"];')
    js = js.replace('var FORCE_SKU="";', 'var FORCE_SKU="' + sku + '";', 1)
    if offer_id:
        js = js.replace('var PREFER="";', 'var PREFER="' + offer_id + '";', 1)
    sc = sess.create_script(js)
    sc.on("message", on_msg)
    sc.load()
    deadline = time.time() + wait
    while time.time() < deadline:
        if res["launched"] is not None:
            time.sleep(2)
            break
        if res["setup_code"] not in (None, 0):
            break
        time.sleep(1)
    try:
        sess.detach()
    except Exception:
        pass
    return res


def emit(result):
    print(RESULT_PREFIX + json.dumps(result, ensure_ascii=False), flush=True)


def main():
    ap = argparse.ArgumentParser(
        description="Activate a device-brand Google One promo ($0 gate)")
    ap.add_argument("--serial", default="", help="adb serial (e.g. android:5555)")
    ap.add_argument("--family", default="auto", choices=["auto", "xiaomi", "pixel"])
    ap.add_argument("--dry", action="store_true", help="scan only, never launch checkout")
    ap.add_argument("--fast", action="store_true", help="skip SKU pool scan and go straight to the family's base $0 offer")
    ap.add_argument("--sku", default="", help="explicit SKU to buy directly (skips pool scan)")
    ap.add_argument("--offer", default="", help="explicit offerId to prefer with --sku")
    ap.add_argument("--check", action="store_true", help="environment self-check only")
    ap.add_argument("--password", default="", help="Play purchase password/PIN if asked")
    ap.add_argument("--wait", type=int, default=90, help="seconds to wait for billing queries")
    a = ap.parse_args()

    result = {"family": a.family, "status": "error", "sku": None, "offer_id": None,
              "period": None, "confirmed": False, "zero_offers": 0,
              "expiry_before": None, "expiry_after": None}

    U.ensure_adb()
    connect_serial(a.serial)
    U.ensure_device(a.serial)
    U.ensure_root()

    if a.check:
        U.ensure_network()
        ensure_frida_module()
        U.ensure_frida_server()
        U.ensure_module_apk()
        setup_frida_forward()
        U.note("account: " + (U.current_account() or "?"))
        U.note("expiry: " + G.fmt_exp(G.expiry()))
        return 0

    U.ensure_network()
    ensure_frida_module()
    U.ensure_frida_server()
    U.ensure_module_apk()
    setup_frida_forward()

    family = a.family
    if family == "auto":
        family = detect_family()
        if not family:
            result["status"] = "unknown_family"
            emit(result)
            U._die("cannot detect device brand (getprop ro.product.*); "
                   "pass --family xiaomi|pixel")
    result["family"] = family
    spec = FAMILY_POOLS[family]
    U.step("family=" + family + " -> " + spec["label"]
           + " (" + str(len(spec["pools"])) + " pools + subs_variant)")

    cur = G.expiry()
    result["expiry_before"] = cur[2] if cur else None
    U.note("account: " + (U.current_account() or "?")
           + "   current expiry: " + G.fmt_exp(cur))

    direct_sku = (a.sku or "").strip()
    direct_offer = (a.offer or "").strip()
    if a.fast and not direct_sku:
        direct_sku = spec["fast_sku"]
        direct_offer = direct_offer or spec["fast_offer"]

    if direct_sku and not a.dry:
        best = {
            "product": direct_sku,
            "id": direct_offer or None,
            "period": spec["period"],
        }
        result["zero_offers"] = 1
        U.ok("direct checkout (skipping pool scan): " + direct_sku
             + (" / " + direct_offer if direct_offer else ""))
    else:
        skus = list(spec["pools"]) + EXTRA_SKUS
        pid = U.launch_app()
        if not pid:
            emit(result)
            U._die("Google One did not start")

        res = U.run_batch_stack(pid, skus=skus, wait=max(a.wait, 60), list_only=True)
        offers = res.get("offers") or []
        zero = [o for o in offers if str(o.get("micros")) == "0"]
        result["zero_offers"] = len(zero)
        U.note("scanned " + str(len(skus)) + " SKUs -> " + str(len(offers))
               + " offers, " + str(len(zero)) + " at $0")
        for o in offers:
            U.note("  " + str(o.get("product")) + " / " + str(o.get("id"))
                   + " -> " + str(o.get("fmt") or o.get("micros"))
                   + " (" + str(o.get("period")) + ")")

        best = pick_offer(offers, family)
        if a.dry:
            result["status"] = "dry_scan"
            if best:
                result["sku"] = best.get("product")
                result["offer_id"] = best.get("id")
                result["period"] = best.get("period")
            emit(result)
            return 0

        if not best:
            result["status"] = "no_zero_offers"
            emit(result)
            U.warn("no $0 offer matched the " + family + " family - nothing purchased")
            return 1

        U.ok("selected: " + str(best.get("product")) + " / " + str(best.get("id"))
             + " (" + str(best.get("period")) + ")")

    result["sku"] = best.get("product")
    result["offer_id"] = best.get("id")
    result["period"] = best.get("period")

    # Launch a fresh Google One process before checkout so Frida always attaches to a live PID.
    pid = U.launch_app()
    if not pid:
        result["status"] = "launch_failed"
        emit(result)
        U._die("Google One did not start before checkout")

    br = buy_offer(pid, best.get("product"), best.get("id"), max(a.wait, 60))
    launched = br.get("launched") or {}
    if launched.get("code") != 0:
        result["status"] = "launch_failed"
        emit(result)
        U._die("checkout did not launch (code=" + str(launched.get("code")) + ")")

    purchase_password = a.password or os.environ.get("G1_PURCHASE_PASSWORD", "")
    card = None
    raw_card = (os.environ.get("G1_CARD_JSON") or "").strip()
    if raw_card:
        try:
            parsed_card = json.loads(raw_card)
            if isinstance(parsed_card, dict) and parsed_card.get("number"):
                card = parsed_card
        except ValueError:
            pass

    time.sleep(5)
    z = U.confirm_zero(wait=60, password=purchase_password, card=card)
    result["confirmed"] = bool(z.get("confirmed"))
    if not z.get("confirmed"):
        if z.get("item_unavailable"):
            result["status"] = "item_unavailable"
        elif z.get("needs_payment_method"):
            result["status"] = "needs_payment_method"
        elif z.get("ineligible"):
            result["status"] = "ineligible"
        elif z.get("needs_password"):
            result["status"] = "needs_password"
        else:
            result["status"] = "not_confirmed"
        U.tap_button_exact("知道了", "OK", "Got it", "取消", "Cancel", "Отмена", "Понятно")
        emit(result)
        return 1

    time.sleep(5)
    U.handle_verify(password=purchase_password)
    new = None
    last_screen = ""
    for _ in range(4):
        time.sleep(5)
        new = G.expiry()
        if new and (not cur or new[2] != cur[2]):
            break
        last_screen = U.screen_text()
        low_scr = last_screen.lower()
        if any(k in low_scr for k in (
            "not available for purchase", "item you requested is not available",
            "无法购买您要买的商品", "товар недоступен для покупки",
        )):
            U.tap_button_exact("知道了", "OK", "Got it", "Понятно")
            result["status"] = "item_unavailable"
            emit(result)
            U.warn("Play rejected purchase: " + last_screen[:180])
            return 1
        U.handle_verify(password=purchase_password)
    result["expiry_after"] = new[2] if new else None
    if new and (not cur or new[2] != cur[2]):
        result["status"] = "subscribed"
        emit(result)
        U.ok("expiry before: " + G.fmt_exp(cur) + "  ->  after: " + G.fmt_exp(new))
        return 0
    result["status"] = "unverified"
    emit(result)
    U.warn("checkout tapped, but library.db still shows no new expiry (screen: "
           + ((last_screen or U.screen_text())[:180] or "empty") + ")")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except U.EnvError as exc:
        print(str(exc))
        sys.exit(2)