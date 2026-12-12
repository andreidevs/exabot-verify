# -*- coding: utf-8 -*-
"""g1redeem.py —— 用 Google One 促销兑换链接开长试用（18 个月这类）

背景：18 个月免费这种档**不是 Play 的 SKU**，`queryProductDetailsAsync` 永远查不到，
也没有 offerId 可以注入。它是 Google 合作方（Jio / Pixel / Chromebook / 三星…）
发的促销，形态是一个链接：

    https://one.google.com/offer/XXXX
    https://one.google.com/redeem/XXXX

把这个链接在已登录的账号上打开 → Google 给账号挂上促销 → Play 收银台才会显示
「免费试用 18 个月」。所以流程是「先兑换，再看收银台」。

用法:
    py g1redeem.py --url "https://one.google.com/redeem/XXXX"
    py g1redeem.py --url "..." --to-cashier      # 兑换完顺便拉起收银台看时长
    py g1redeem.py --check                        # 只看当前账号有没有已挂上的促销
"""
import argparse, re, time
import ultra0_opt as U

PRO_UNITS = ["g1.2tb.ai.subs_variant", "g1.2tb.ai", "g1.5tb", "g1.5tb.ai"]
PROMO_PAT = re.compile(r"one\.google\.com/(?:offer|redeem)/[A-Za-z0-9_\-]+")


def dump(tag=""):
    ns = U.nodes(U.ui_xml())
    txt = " | ".join(n["text"].strip() for n in ns if n["text"].strip())
    if tag:
        print(f"  [{tag}] {txt[:400]}")
    return txt


def read_months(txt):
    """从页面文字里抠出试用时长"""
    out = {}
    m = re.search(r"免费试用\s*(\d+)\s*(个月|年)", txt)
    if m:
        n = int(m.group(1))
        out["months"] = n * 12 if m.group(2) == "年" else n
        out["raw"] = m.group(0)
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", txt)
    if m:
        out["end_date"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"((?:US\$|JP¥|HK\$|TRY|₹|£)\s?[\d,]+)\s*/?\s*month", txt)
    if m:
        out["renew_price"] = m.group(1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="兑换链接 one.google.com/offer/… 或 /redeem/…")
    ap.add_argument("--to-cashier", action="store_true", help="兑换后拉起收银台看试用时长")
    ap.add_argument("--check", action="store_true", help="只看当前账号有没有已挂上的促销")
    ap.add_argument("--serial", default="")
    a = ap.parse_args()

    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()

    print(f"\n账号: {U.current_account()}")

    if a.check or not a.url:
        # 把 Pro 家族所有 offer 倒出来，看有没有比 12 个月更长的
        pid = U.launch_app()
        if not pid:
            print("!! Google One 起不来"); return
        import json
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps(PRO_UNITS) + ';'
        r = U.run_trial(pid, wait=24, plan="20x", list_only=True)
        print("\n当前账号 AI Pro 家族的全部 offer：")
        best = 0
        for o in r.get("offers", []):
            ph = " → ".join(f"{p.get('fmt')}({p.get('period')})" for p in o.get("phases", []))
            print(f"  {o.get('product'):26s} {str(o.get('id')):26s} {ph}")
            for p in o.get("phases", []):
                if p.get("period") == "P1Y":
                    best = max(best, 12)
        print(f"\n最长免费期: {best} 个月" + ("（没有 18 个月的档，需要促销兑换链接）"
                                            if best < 18 else ""))
        return

    if not PROMO_PAT.search(a.url):
        print("!! 这不是 one.google.com/offer 或 /redeem 链接，格式不对")
        print("   正确形态: https://one.google.com/redeem/XXXX")
        return

    print(f"\n兑换链接: {a.url}")
    U.sh("shell", "am force-stop com.android.chrome")
    U.sh("shell", f"am start -n com.android.chrome/com.google.android.apps.chrome.Main "
                  f"-a android.intent.action.VIEW -d '{a.url}'")
    print("  已用 Chrome 打开，等页面加载…")

    seen = set()
    for i in range(20):
        time.sleep(3)
        t = dump()
        key = t[:120]
        if key and key not in seen:
            seen.add(key)
            info = read_months(t)
            if info:
                print(f"  +{(i+1)*3}s 读到: {info}")
            else:
                print(f"  +{(i+1)*3}s {t[:220]}")
        if any(k in t for k in ("已兑换", "兑换成功", "领取成功", "已加入", "激活成功")):
            print("  ✅ 兑换成功")
            break
        if any(k in t for k in ("无效", "已过期", "无法兑换", "不适用", "已使用")):
            print("  ❌ 兑换失败（见上面页面文字）")
            return

    if not a.to_cashier:
        print("\n加 --to-cashier 可以在兑换后直接拉起收银台看试用时长")
        return

    print("\n兑换流程走完，拉起收银台看实际试用时长…")
    U.sh("shell", "am force-stop com.android.chrome; am force-stop com.android.vending")
    pid = U.launch_app()
    if not pid:
        print("!! Google One 起不来"); return
    res = U.run_trial(pid, wait=28, plan="pro12", list_only=False)
    print("  launched:", (res.get("launched") or {}).get("code"))
    time.sleep(6)
    t = dump("收银台")
    info = read_months(t)
    print("\n  ── 收银台解读 ──")
    for k, v in info.items():
        print(f"    {k:12s} {v}")
    print("\n  脚本不会点订阅，确认无误后你自己点。")


if __name__ == "__main__":
    main()
