# -*- coding: utf-8 -*-
"""g1_race.py —— 抢在 Google 退款之前把订阅改成 Ultra

背景：免费试用档现在下单后 1~2 分钟就会被 Google 事后风控退款回收。
      常规流程「等 Frida 回调 → 再发升级单」经常等不到回调，白跑一趟。

做法：点完第一个「订阅」后，用 300ms 一轮直接轮询 Play 的 library.db，
      token 一出现立刻发 mode 升级单（不等任何回调），然后点第二个「订阅」。

时间预算：
    t+0.0s   点「订阅」
    t+1~5s   购买落地，library.db 出现 purchaseToken
    t+1~5s   立刻 launchBillingFlow(mode=N)  ← 关键，这里必须 <1s
    t+2~8s   升级收银台渲染完，点第二个「订阅」
    t+120s   Google 退款回收

用法:
    py g1_race.py --serial 127.0.0.1:<PORT>
    py g1_race.py --trial g1.2tb.ai.3months_eft --offer eft-3months --mode 2
    py g1_race.py --ultra g1.ai.pro --mode 5
"""
import argparse
import re
import subprocess
import sys
import time

import ultra0_opt as U

SERIAL = ""
PKG = U.PKG
LIB = U.LIBRARY_DB


def log(*a):
    print(*a, flush=True)


def raw(cmd, t=30):
    return subprocess.run(["adb", "-s", SERIAL, "shell", cmd],
                          capture_output=True, text=True, timeout=t).stdout


def tap_xy(x, y):
    """MuMu Android 15：只有 touchscreen tap 有效，且 y 要减 24"""
    raw(f"input touchscreen tap {x} {y - 24}")


def find_sub_btn():
    for n in U.nodes(U.ui_xml()):
        if n["text"].strip() in ("订阅", "Subscribe"):
            return n["x"], n["y"]
    return None


def poll_token(account, deadline_s=90):
    """轮询 library.db，返回 (token, productId, 耗时秒)"""
    t0 = time.time()
    while time.time() - t0 < deadline_s:
        q = raw(f"sqlite3 {LIB} \"select doc_id, inapp_purchase_data from ownership "
                f"where doc_id like 'subs:%' and account like '{account}%'\"", t=15)
        for line in (q or "").splitlines():
            if "|" not in line:
                continue
            doc, data = line.split("|", 1)
            m = re.search(r'"purchaseToken":"([^"]+)"', data)
            if m:
                return m.group(1), doc.split(":")[-1], time.time() - t0
        time.sleep(0.3)
    return None, None, time.time() - t0


def main():
    global SERIAL
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", default="g1.2tb.ai.3months_eft")
    ap.add_argument("--offer", default="eft-3months")
    ap.add_argument("--ultra", default="g1.20tb.v2")
    ap.add_argument("--mode", type=int, default=2)
    ap.add_argument("--serial", default="127.0.0.1:<PORT>")
    ap.add_argument("--password", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    SERIAL = a.serial
    U.ensure_adb()
    U.SERIAL = SERIAL
    U.ensure_device(SERIAL)
    U.ensure_root()
    U.ensure_frida_server()

    acct = U.current_account()
    log(f"账号   : {acct}")
    log(f"试用档 : {a.trial} / {a.offer}")
    log(f"目标   : {a.ultra}  mode={a.mode}")
    log("")

    # ── 1. 拉起试用收银台 ──
    pid = U.launch_app()
    if not pid:
        log("!! app 起不来")
        return 2
    import g1_18m_ultra as G
    js = (G.COMBO_JS
          .replace("__TRIAL_SKU__", a.trial)
          .replace("__TRIAL_OFFER__", a.offer)
          .replace("__ULTRA_SKU__", a.ultra)
          .replace("__MODE__", str(a.mode)))

    import frida
    dev = frida.get_usb_device(timeout=10)
    sess = dev.attach(pid)
    st = {"new": False, "up": False, "tok": None}

    def on_msg(m, _):
        p = m.get("payload") or {}
        ev = p.get("ev")
        if ev == "offer":
            log(f"  offer {p.get('oid')} free={p.get('free')}")
        elif ev == "launched":
            log(f"  收银台 [{p.get('tag')}] code={p.get('code')}")
            if p.get("tag") == "new":
                st["new"] = True
            if p.get("tag") == "upgrade":
                st["up"] = True
        elif ev == "trial_token":
            st["tok"] = p.get("token")
            log(f"  ★ JS 回调拿到 token {p.get('len')}B")

    sc = sess.create_script(js)
    sc.on("message", on_msg)
    sc.load()

    for _ in range(30):
        time.sleep(1)
        if st["new"]:
            break
    time.sleep(3)

    t = U.screen_text() or ""
    log(f"  收银台: {t[:110]}")
    if "验证" in t and a.password:
        U.handle_verify(a.password)
        time.sleep(6)

    btn = find_sub_btn()
    if not btn:
        log("!! 没找到「订阅」按钮")
        log((U.screen_text() or "")[:300])
        return 3

    if a.dry:
        log(f"  DRY：按钮在 {btn}，不点")
        return 0

    # ── 2. 点第一个「订阅」，同时开始轮询 ──
    log(f"\n▶ 点「订阅」 {btn}")
    tap_xy(*btn)
    t_tap = time.time()

    tok, prod, dt = poll_token(acct, 90)
    if not tok:
        log(f"!! {dt:.1f}s 内没等到 token")
        log((U.screen_text() or "")[:300])
        return 4
    log(f"★ token {len(tok)}B  产品={prod}  点完 {dt:.1f}s 拿到")

    # ── 3. 立刻发升级单（不做任何其他事）──
    log(f"▶ 立刻发 mode {a.mode} 升级单")
    pid2 = int((raw(f"pidof {PKG}").strip() or "0").split()[0] or 0) or U.launch_app()
    r = U.run_upgrade(pid2, a.ultra, tok, mode=a.mode, offer_id="", wait=15)
    code = (r.get("launched") or {}).get("code")
    log(f"  升级单 code={code}  距点订阅 {time.time() - t_tap:.1f}s")

    time.sleep(4)
    t = U.screen_text() or ""
    log(f"\n  升级收银台: {t[:420]}")

    btn2 = find_sub_btn()
    log(f"  订阅按钮2: {btn2}")
    if btn2:
        tap_xy(*btn2)
        log("  已点第二个「订阅」")
        for _ in range(14):
            time.sleep(2)
            t2 = U.screen_text() or ""
            if any(k in t2 for k in ("已订阅", "处理", "错误", "无法", "完成", "验证")):
                break
        log(f"\n  结果: {t2[:420]}")

    try:
        sess.detach()
    except Exception:
        pass

    log("\n--- library.db ---")
    log(raw(f"sqlite3 {LIB} \"select account, doc_id from ownership "
            f"where doc_id like 'subs:%'\"") or "(空)")
    log(f"\n总耗时 {time.time() - t_tap:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
