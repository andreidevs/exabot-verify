# -*- coding: utf-8 -*-
"""g1stack2.py —— 把 Pro 的四档免费 offer 依次叠满（带密码验证处理）

比 g1stack.py 强的地方：
  - 点完「订阅」之后会**盯着页面等结果**，不会一点就返回
  - 遇到 Play 的账号验证框会自动输密码（先清空输入框再输）
  - 每档做完直接读 library.db 的 subs_valid_until_time 校验
  - App 崩了会自动重启

用法:
    py g1stack2.py --password '你的密码'
    py g1stack2.py --password 'xxx' --start 2      # 从第 2 档开始
    py g1stack2.py --dry                            # 只看四档在不在
"""
import argparse, os, sqlite3, subprocess, tempfile, time, datetime, json
import ultra0_opt as U

SKU = U.PRODUCT_PRO
CHAIN = [
    ("12months-eft",        "免费 12 个月"),
    ("6months-eft",         "免费 6 个月"),
    ("6months-eft-2",       "免费 6 个月（备1）"),
    ("6months-eft-ss-2026", "免费 6 个月（备2）"),
]
DB = "/data/data/com.android.vending/databases/library.db"


def expiry(retries=1, wait=6):
    """读 library.db 的到期日。

    Play 刚改完订阅时 library.db 还没落盘，读不到是正常的 ——
    所以支持重试。retries=1 时行为和以前一样，不阻塞。
    """
    e = None
    for _ in range(max(1, retries)):
        e = _expiry_once()
        if e and e[2] != "-":
            return e
        if _ < retries - 1:
            time.sleep(wait)
    return e


def _expiry_once():
    tmp = os.path.join(tempfile.gettempdir(), "g1s2.db")
    try:
        subprocess.run([U.ADB, "-s", U.SERIAL, "pull", DB, tmp],
                       capture_output=True, timeout=60)
        con = sqlite3.connect(tmp)
        acc = (U.current_account() or "").strip().lower()
        best = None
        for a, doc, ar, vu, data in con.execute(
                "select account, doc_id, subs_auto_renewing, "
                "subs_valid_until_time, inapp_purchase_data from ownership "
                "where doc_id like 'subs:%'"):
            if acc and (a or "").strip().lower() != acc:
                continue
            try:
                j = json.loads(data or "{}")
            except Exception:
                j = {}
            try:
                d = datetime.datetime.fromtimestamp(
                    int(vu) / 1000, datetime.timezone.utc).strftime("%Y-%m-%d")
            except Exception:
                d = "-"
            best = (j.get("productId") or doc, j.get("orderId"), d, ar)
        con.close()
        return best
    except Exception:
        return None
    finally:
        try:
            os.unlink(tmp)
        except Exception:
            pass


def fmt(e):
    return f"{e[2]}（订单 {e[1]}）" if e else "未读到"


def screen():
    return U.screen_text() or ""


def tap_subscribe():
    b = [n for n in U.nodes(U.ui_xml())
         if "Button" in n["cls"] and ("订阅" in n["text"] or "Subscribe" in n["text"])]
    if b:
        U.tap(b[0]["x"], b[0]["y"])
        return True
    return False


def do_auth(password):
    """处理 Play 的账号验证框：清空输入框 → 输密码 → 点验证"""
    eds = [n for n in U.nodes(U.ui_xml()) if "EditText" in n["cls"]]
    if not eds:
        return False
    e = eds[0]
    U.tap(e["x"], e["y"]); time.sleep(0.8)
    U.sh("shell", "input keyevent KEYCODE_MOVE_END")
    for _ in range(60):
        U.sh("shell", "input keyevent KEYCODE_DEL")
    time.sleep(0.5)
    U.sh("shell", f"input text '{password}'")
    time.sleep(1.2)
    btn = [n for n in U.nodes(U.ui_xml())
           if "Button" in n["cls"] and "验证" in n["text"]]
    if btn:
        U.tap(btn[0]["x"], btn[0]["y"])
        return True
    return False


def drive(password, timeout=150):
    """点订阅 → 处理验证 → 等结果。返回 (状态, 页面文字)"""
    t0txt = screen()
    # 收银台没开起来时 Play 会先弹错误框，这时根本没有「订阅」按钮，
    # 以前会笼统报 no_button，看不出真实原因。先分类再点。
    if "无法更改" in t0txt:
        return "refused", t0txt[:200]
    if "无法购买" in t0txt:
        return "refused", t0txt[:200]
    if "出了点问题" in t0txt or ("错误" in t0txt and "知道了" in t0txt):
        return "error", t0txt[:200]
    if not tap_subscribe():
        return "no_button", t0txt[:200]
    t0 = time.time()
    authed = 0
    while time.time() - t0 < timeout:
        time.sleep(2.5)
        t = screen()
        if not t:
            continue
        if any(k in t for k in ("订阅成功", "已订阅", "感谢您", "以后再说", "Play 积分")):
            if "以后再说" in t:
                U.tap_text("以后再说", "Not now"); time.sleep(2); continue
            return "ok", t[:200]
        if "验证" in t and "忘记" in t:
            if not password:
                return "need_password", t[:200]
            if authed < 3:
                authed += 1
                do_auth(password)
                time.sleep(6)
                continue
            return "auth_failed", t[:200]
        if "无法购买" in t or "无法更改" in t:
            return "refused", t[:200]
        if "错误" in t and "知道了" in t:
            return "error", t[:200]
        # 还停在收银台 → 再点一次
        if "免费试用" in t and "订阅" in t:
            if time.time() - t0 > 25:
                tap_subscribe()
    return "timeout", screen()[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", default="")
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--serial", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()

    print(f"\n账号 : {U.current_account()}")
    cur = expiry(retries=3, wait=5)
    print(f"当前 : {fmt(cur)}")

    if a.dry:
        pid = U.launch_app()
        U.SCAN_PRODUCTS = 'var PRODUCTS=["' + SKU + '"];'
        r = U.run_trial(pid, wait=22, plan="20x", list_only=True)
        seen = {o.get("id") for o in r.get("offers", [])}
        print("\n四档可用性：")
        for off, desc in CHAIN:
            print(f"  {'✅' if off in seen else '❌'} {off:24s} {desc}")
        return

    for i, (off, desc) in enumerate(CHAIN, 1):
        if i < a.start:
            print(f"[{i}] {off} —— 跳过"); continue
        cur = expiry(retries=3, wait=5)
        print(f"\n{'='*58}\n[{i}/4] {off} · {desc}\n{'='*58}")
        print(f"  执行前 : {fmt(cur)}")

        U.sh("shell", "am force-stop com.android.vending; "
                      "am force-stop com.google.android.apps.subscriptions.red")
        U.sh("shell", "input keyevent KEYCODE_HOME"); time.sleep(3)
        pid = U.launch_app()
        if not pid:
            print("  !! Google One 起不来，跳过"); continue

        if i == 1:
            # 第 1 档永远是「新订阅」，不走升级
            res = U.run_trial(pid, wait=26, plan="pro12" if off == "12months-eft" else "auto",
                              list_only=False)
        else:
            # 第 2 档起必须走升级叠加。
            # 坑：以前这里写的是 `if i == 1 or not cur`，而 cur 来自 library.db，
            # Play 刚改完订阅时库还没落盘 → cur 是 None → 第 2~4 档全部退化成
            # run_trial，查的是 BASE_PRODUCTS 那几个原价档，必然 no_trial 失败。
            # 现在改成：只看档位序号，并且 token 读不到就多重试几次，真读不到才跳过。
            tok = None
            for attempt in range(4):
                tok = U.read_purchase_token()
                if tok:
                    break
                print(f"  读不到 token，第 {attempt+1}/4 次重试…")
                time.sleep(8)
            if not tok:
                print("  !! 四档里读不到 token，这一档跳过")
                continue
            res = U.run_upgrade(pid, SKU, tok["token"], mode=5, offer_id=off, wait=18)

        lc = res.get("launched") or {}
        if lc.get("code") != 0:
            print(f"  收银台没拉起来 code={lc.get('code')}  {res.get('errors')}")
            continue

        time.sleep(5)
        status, txt = drive(a.password)
        print(f"  结果   : {status}   {txt[:120]}")

        if status in ("ok", "refused", "error", "auth_failed"):
            U.tap_button_exact("知道了", "OK", "Got it")
            U.sh("shell", "am force-stop com.android.vending")
            time.sleep(2)

        if status != "ok":
            print("  这一档没成，继续下一档")
            continue

        time.sleep(6)
        new = expiry(retries=5, wait=6)
        print(f"  执行后 : {fmt(new)}")
        if new and cur and new[2] != cur[2]:
            print(f"  ✅ {cur[2]} → {new[2]}")
        elif new and not cur:
            print(f"  ✅ 已建立订阅，到期 {new[2]}")
        else:
            print("  ⚠ 到期日没变化，可能没生效")

    print(f"\n{'='*58}")
    print(f"最终 : {fmt(expiry(retries=3, wait=5))}")
    print("=" * 58)


if __name__ == "__main__":
    main()
