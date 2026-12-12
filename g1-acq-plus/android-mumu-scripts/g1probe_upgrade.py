# -*- coding: utf-8 -*-
"""g1probe_upgrade.py —— 用现有订阅做「叠加探针」：逐个 SKU 拉升级收银台

只拉起、只看、**绝不点订阅**。每次看完按 BACK 关掉。
结果分类：
  PULLED  收银台真的开了（能看到价格 / 开始日期）
  REFUSED Play 回「我们无法更改您的订阅方案」
  NOPROD  商品查询为空（该 SKU 不存在）
  SILENT  拉起 code=0 但页面没变化
"""
import argparse, json, time, re
import ultra0_opt as U

CANDIDATES = [
    # 原价 Ultra 各写法
    "g1.20tb", "g1.20tb.v2", "g1.play.20tb",
    "g1.ai.pro", "g1.play.ai.pro", "g1.ai.ultra", "g1.30tb",
    # Ultra 20TB 折扣档
    "g1.20tb.3months_ip_75p.acq", "g1.20tb.3months_ip_80p.acq",
    "g1.20tb.3months_ip_90p.acq",
    "g1.20tb.3months_ip_75p", "g1.20tb.3months_ip_80p",
    "g1.20tb.3months_ip_90p",
    # Ultra 30TB 折扣档
    "g1.ai.ultra.3months_ip_75p.acq", "g1.ai.ultra.3months_ip_90p.acq",
    "g1.30tb.3months_ip_75p.acq", "g1.30tb.3months_ip_90p.acq",
    # .ai 变体
    "g1.20tb.ai", "g1.30tb.ai",
    # 12month / eft 扩展
    "g1.play.20tb.12month", "g1.play.30tb.12month", "g1.play.ai.pro.12month",
    "g1.20tb.12months_eft", "g1.30tb.12months_eft",
    "g1.20tb.1month_eft", "g1.30tb.1month_eft",
    # 其他大容量（对照组）
    "g1.5tb", "g1.10tb", "g1.2tb.ai", "g1.2tb",
]


def classify(txt):
    if not txt:
        return "SILENT", ""
    if "无法更改" in txt or "无法变更" in txt:
        return "REFUSED", txt[:80]
    if ("开始日期" in txt and ("¥" in txt or "US$" in txt or "TRY" in txt
                               or "₹" in txt or "HK$" in txt or "£" in txt)):
        m = re.search(r"((?:US\$|JP¥|HK\$|TRY|₹|£)?\s?[\d,]+)\s*/?\s*(?:month|个月)?", txt)
        return "PULLED", txt[:120]
    if "错误" in txt:
        return "ERROR", txt[:80]
    return "SILENT", txt[:80]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="")
    ap.add_argument("--wait", type=int, default=16)
    ap.add_argument("--mode", type=int, default=5,
                    help="折算模式，默认 5=CHARGE_FULL_PRICE（1/2/3/4 会被 Play 拒）")
    ap.add_argument("--out", default="g1probe_upgrade_result.json")
    a = ap.parse_args()

    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()

    info = U.read_purchase_token()
    if not info:
        print("!! 没有活跃订阅，无法做叠加探针"); return
    print(f"账号={U.current_account()}  当前订阅={info['productId']}  "
          f"订单={info['orderId']}", flush=True)

    results = {}
    pid = U.launch_app()
    if not pid:
        print("!! app 起不来"); return

    for i, sku in enumerate(CANDIDATES, 1):
        print(f"\n[{i}/{len(CANDIDATES)}] {sku}", flush=True)

        # 关键：每次都要保证 Google One 在前台，否则 getActivity() 拿不到
        # Activity，注入会直接 no_activity
        U.sh("shell", "am force-stop com.android.vending")
        U.sh("shell", f"monkey -p {U.PKG} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1")
        time.sleep(4)
        live = U.sh("shell", f"pidof {U.PKG}").strip()
        if not live.isdigit():
            pid = U.launch_app()
            if not pid:
                results[sku] = ("NOAPP", "Google One 起不来")
                print("   NOAPP", flush=True)
                continue
        else:
            pid = int(live.split()[0])

        try:
            r = U.run_upgrade(pid, sku, info["token"], mode=a.mode,
                              offer_id="", wait=a.wait)
        except Exception as e:
            print(f"   注入异常 {e}", flush=True)
            results[sku] = ("EXC", str(e)[:60])
            continue

        lc = r.get("launched") or {}
        errs = r.get("errors", [])
        if lc.get("code") != 0:
            if any(e.get("ev") == "no_activity" for e in errs):
                kind = "NOACT"
            elif any(e.get("ev") == "no_prod" for e in errs):
                kind = "NOPROD"
            else:
                kind = "NOLAUNCH"
            results[sku] = (kind, str(lc or errs)[:80])
            print(f"   {kind}", flush=True)
        else:
            time.sleep(4)
            kind, txt = classify(U.screen_text())
            results[sku] = (kind, txt)
            print(f"   {kind}  {txt[:90]}", flush=True)
            # 绝不点订阅：收银台直接 force-stop 掉
            U.sh("shell", "am force-stop com.android.vending")
            time.sleep(1)

    print("\n########## 汇总 ##########")
    for kind in ("PULLED", "REFUSED", "NOPROD", "SILENT", "ERROR", "NOLAUNCH", "EXC"):
        items = [k for k, v in results.items() if v[0] == kind]
        if not items:
            continue
        print(f"\n--- {kind} ({len(items)}) ---")
        for k in items:
            print(f"  {k:46s} {results[k][1][:70]}")
    json.dump(results, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n已存 {a.out}")


if __name__ == "__main__":
    main()
