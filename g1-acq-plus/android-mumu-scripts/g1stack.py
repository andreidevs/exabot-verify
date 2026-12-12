# -*- coding: utf-8 -*-
"""g1stack.py —— 把 g1.2tb.ai.subs_variant 的四档免费 offer 依次叠满

顺序：12months-eft → 6months-eft → 6months-eft-2 → 6months-eft-ss-2026
第一档是「新订阅」，后面三档是「升级叠加」（SubscriptionUpdateParams, mode 5）。

安全闸：只用 core.confirm_zero() 点确认 —— 它只在应付金额 = 0 或
页面明确写「免费试用 N 个月」且没有「今天需要支付」时才点「订阅」，
任何非零金额一律不点。

每档做完都直接读 library.db 的 subs_valid_until_time 校验到期日。

用法:
    py g1stack.py                # 从第一档开始（逐个叠加）
    py g1stack.py --batch        # 批量模式：18 个 SKU 一次查询，全部 $0 offer 塞进同一个收银台
    py g1stack.py --batch --dry  # 批量模式只扫描，不拉起收银台
    py g1stack.py --start 2      # 从第 2 档开始（第 1 档已订好时）
    py g1stack.py --dry          # 只查不改，打印四档是否可用
"""
import argparse, os, socket, sqlite3, subprocess, tempfile, time, datetime, json
import ultra0_opt as U

SKU = U.PRODUCT_PRO          # g1.2tb.ai.subs_variant
CHAIN = [
    ("12months-eft",        "免费 12 个月"),
    ("6months-eft",         "免费 6 个月"),
    ("6months-eft-2",       "免费 6 个月（备1）"),
    ("6months-eft-ss-2026", "免费 6 个月（备2）"),
]
DB = "/data/data/com.android.vending/databases/library.db"


def expiry():
    """直接读 library.db：返回 (productId, orderId, 到期日, 续订) 或 None"""
    tmp = os.path.join(tempfile.gettempdir(), "g1stack.db")
    try:
        subprocess.run([U.ADB, "-s", U.SERIAL, "pull", DB, tmp],
                       capture_output=True, timeout=60)
        con = sqlite3.connect(tmp)
        acc = (U.current_account() or "").strip().lower()
        for a, doc, ar, vu, data in con.execute(
                "select account, doc_id, subs_auto_renewing, subs_valid_until_time, "
                "inapp_purchase_data from ownership where doc_id like 'subs:%'"):
            if acc and (a or "").strip().lower() != acc:
                continue
            try:
                j = json.loads(data or "{}")
            except Exception:
                j = {}
            d = "-"
            try:
                d = datetime.datetime.fromtimestamp(
                    int(vu) / 1000, datetime.timezone.utc).strftime("%Y-%m-%d")
            except Exception:
                pass
            con.close()
            return (j.get("productId") or doc, j.get("orderId"), d, ar)
        con.close()
    except Exception as e:
        print("   读库失败:", e)
    finally:
        try:
            os.unlink(tmp)
        except Exception:
            pass
    return None


def fmt_exp(e):
    return f"{e[2]}（{e[1]}）" if e else "未读到"


def _connect_serial(serial):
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


def _setup_frida_forward():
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


def run_batch(serial, dry, wait, password):
    """批量模式：18 个 SKU 一次查询，全部 $0 offer 塞进同一个收银台"""
    U.ensure_adb(); _connect_serial(serial); U.ensure_device(serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()
    _setup_frida_forward()

    acc = U.current_account()
    print(f"\n账号 : {acc}")
    cur = expiry()
    print(f"当前 : {fmt_exp(cur)}")
    print(f"\n{'='*60}")
    print(f"  批量叠加模式：查询 {len(U.BATCH_STACK_SKUS)} 个候选 SKU")
    print(f"  候选池：")
    for s in U.BATCH_STACK_SKUS:
        print(f"    · {s}")
    print(f"{'='*60}\n")

    pid = U.launch_app()
    if not pid:
        print("!! Google One 起不来"); return

    res = U.run_batch_stack(pid, wait=wait, list_only=dry)
    bc = res.get("batch_collected") or {}
    count = bc.get("count", 0)

    if dry:
        print(f"\n{'='*60}")
        print(f"扫描完成：找到 {count} 个 $0 免费 offer")
        if count:
            print(f"\n可叠加的免费试用：")
            for it in (bc.get("items") or []):
                print(f"  ✅ {it.get('product'):36s} {it.get('id'):20s} {it.get('period')}")
        print(f"\n（--dry 模式，不拉起收银台）")
        print(f"{'='*60}")
        return

    launched = res.get("launched") or {}
    if launched.get("code") != 0:
        print(f"\n收银台没拉起来 code={launched.get('code')} msg={launched.get('msg')}")
        return

    time.sleep(5)
    z = U.confirm_zero(wait=60, password=password)
    print(f"\n确认结果 : confirmed={z.get('confirmed')} price={z.get('price')}")

    if not z.get("confirmed"):
        print("没确认（金额非 0 或不符条件）")
        U.tap_button_exact("知道了", "OK", "Got it", "取消", "Cancel")
        return

    time.sleep(10)
    U.handle_verify(password)
    time.sleep(5)
    new = expiry()
    print(f"\n{'='*60}")
    print(f"执行前 : {fmt_exp(cur)}")
    print(f"执行后 : {fmt_exp(new)}")
    if new and cur and new[2] != cur[2]:
        print(f"✅ 生效，到期日 {cur[2]} → {new[2]}")
    else:
        print("⚠ 到期日没变化，可能需要等 Play 同步")
    print(f"{'='*60}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--serial", default="")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--batch", action="store_true",
                    help="批量模式：18 个 SKU 全部 $0 offer 一次性塞进同一个收银台")
    ap.add_argument("--wait", type=int, default=35)
    ap.add_argument("--password", default="", help="账号密码，Play 要求重新验证时用")
    a = ap.parse_args()

    purchase_password = a.password or os.environ.get("G1_PURCHASE_PASSWORD", "")

    if a.batch:
        run_batch(a.serial, a.dry, max(a.wait, 60), purchase_password)
        return

    U.ensure_adb(); _connect_serial(a.serial); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()
    _setup_frida_forward()

    acc = U.current_account()
    print(f"\n账号 : {acc}")
    cur = expiry()
    print(f"当前 : {fmt_exp(cur)}")
    if cur and cur[2] == "-":
        print("（没有活跃订阅，第 1 档走新订阅）")
    print()

    if a.dry:
        pid = U.launch_app()
        U.SCAN_PRODUCTS = 'var PRODUCTS=["' + SKU + '"];'
        r = U.run_trial(pid, wait=a.wait, plan="20x", list_only=True)
        seen = {o.get("id") for o in r.get("offers", [])}
        print("该 SKU 上架的 offer：")
        for o in r.get("offers", []):
            ph = " → ".join(f"{x.get('fmt')}({x.get('period')})" for x in o.get("phases", []))
            print(f"  {str(o.get('id')):24s} {ph}")
        print("\n四档可用性：")
        for off, desc in CHAIN:
            print(f"  {'✅' if off in seen else '❌'} {off:24s} {desc}")
        return

    for i, (off, desc) in enumerate(CHAIN, 1):
        if i < a.start:
            print(f"[{i}] {off} —— 跳过")
            continue
        cur = expiry()
        print(f"\n{'='*56}\n[{i}/4] {off} · {desc}\n{'='*56}")
        print(f"  执行前到期 : {fmt_exp(cur)}")

        pid = U.launch_app()
        if not pid:
            print("  !! Google One 起不来"); return

        if i == 1 or not cur:
            # 第一档：新订阅
            res = U.run_trial(pid, wait=a.wait, plan="pro12" if off == "12months-eft" else "auto",
                              list_only=False)
            # run_trial 按 PLAN_SPEC 挑 offer，这里强制用指定 offer
            if off != "12months-eft":
                res = U.run_upgrade(pid, SKU, (cur and cur[1]) or "", mode=5, offer_id=off)
        else:
            tok = U.read_purchase_token()
            if not tok:
                print("  !! 没读到 token，无法叠加"); return
            res = U.run_upgrade(pid, SKU, tok["token"], mode=5, offer_id=off)

        lc = res.get("launched") or {}
        if lc.get("code") != 0:
            print(f"  收银台没拉起来 code={lc.get('code')} msg={lc.get('msg')}")
            print("  跳过这一档")
            continue

        time.sleep(5)
        z = U.confirm_zero(wait=45, password=purchase_password)
        print(f"  确认结果 : confirmed={z.get('confirmed')} price={z.get('price')}")
        if not z.get("confirmed"):
            print("  没确认（金额非 0 或不符条件），这一档不做")
            U.tap_button_exact("知道了", "OK", "Got it", "取消", "Cancel", "Отмена", "Понятно")
            continue

        time.sleep(8)
        U.handle_verify(purchase_password)
        time.sleep(4)
        new = expiry()
        print(f"  执行后到期 : {fmt_exp(new)}")
        if new and cur and new[2] != cur[2]:
            print(f"  ✅ 生效，到期日 {cur[2]} → {new[2]}")
        else:
            print("  ⚠ 到期日没变化，可能没生效")

    print(f"\n{'='*56}")
    final = expiry()
    print(f"最终状态 : {final[0] if final else '?'}  到期 {fmt_exp(final)}")
    print("=" * 56)


if __name__ == "__main__":
    main()
