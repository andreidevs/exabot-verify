# -*- coding: utf-8 -*-
"""g1newdiff.py —— 全网抽出来的、PLAN_SPEC 里没有的 SKU，逐批上机验证

来源：_ghtmp 下 14 个仓库全量正则抽取，与 PLAN_SPEC 做差集，
去掉明显是扫描器猜的（g1.pro / g1.plus / g1.ultra … 这类无容量无语义的），
剩下的全部丢给 Play 服务端求证。
"""
import json, argparse
import ultra0_opt as U

# 重点：Ultra 30TB / 20TB 的新百分比档 + 12month 家族 + 订阅变体
CANDIDATES = [
    # ---- Ultra 折扣档，社区有字串但从没在真机上验过 ----
    "g1.30tb.3months_ip_90p.acq", "g1.30tb.3months_ip_80p.acq",
    "g1.30tb.3months_ip_75p.acq",
    "g1.ai.ultra.3months_ip_80p.acq", "g1.ai.ultra.3months_ip_85p.acq",
    "g1.20tb.3months_ip_80p.acq", "g1.20tb.3months_ip_85p.acq",
    "g1.play.20tb.3months_ip_90p.acq", "g1.play.20tb.3months_ip_75p.acq",
    "g1.play.ai.pro.3months_ip_90p.acq", "g1.play.ai.pro.3months_ip_75p.acq",
    # ---- 12month 家族（全部没测过）----
    "g1.play.20tb.12month", "g1.play.30tb.12month",
    "g1.play.5tb.12month", "g1.play.ai.pro.12month",
    "g1.2tb.12months_eft", "g1.20tb.12months_eft", "g1.30tb.12months_eft",
    "g1.20tb.1month_eft", "g1.30tb.1month_eft",
    # ---- ip_83p 全家族 ----
    "g1.30gb.3months_ip_83p.acq", "g1.100gb.3months_ip_83p.acq",
    "g1.200gb.3months_ip_83p.acq", "g1.helium.3months_ip_83p.acq",
    # ---- subs_variant 变体 ----
    "g1.100gb.subs_variant", "g1.200gb.subs_variant",
    "g1.2tb.ai.subs", "g1.2tb.ai.subs_variant.extra",
    "g1.play.2tb.ai.subs_variant", "g1.play.2tb.subs_variant",
    "g1.5tb.ai.subs_variant", "g1.30tb.ai.subs_variant",
    "g1.20tb.ai.subs_variant", "g1.ai.plus.subs_variant",
    "g1.ai.pro.subs_variant", "g1.ai.ultra.subs_variant",
    # ---- play 前缀家族 ----
    "g1.play", "g1.play.ai", "g1.play.pro", "g1.play.plus",
    "g1.play.home", "g1.play.health", "g1.play.ai.plus", "g1.play.ai.ultra",
    "g1.play.2tb", "g1.play.5tb", "g1.play.30tb", "g1.play.10tb",
    "g1.play.30gb", "g1.play.100gb", "g1.play.200gb",
    # ---- addon / 其他产品线 ----
    "g1.home_premium", "g1.health_premium",
    "g1.youtube_premium_family_add_on",
    "g1.30gb.lite", "g1.lite", "g1.student", "g1.trial",
    "g1.standard", "g1.promo", "g1.web", "g1.second", "g1.test",
    # ---- 顶层猜测 ----
    "g1.ultra", "g1.ultra.20tb", "g1.ultra.30tb",
    "g1.pro", "g1.plus", "g1.premium", "g1.ai.plus",
    "g1.ai.pro.annual", "g1.ai.ultra.annual",
    # ---- 基础存储（确认上架用）----
    "g1.30gb", "g1.100gb", "g1.200gb", "g1.2tb", "g1.5tb", "g1.10tb",
    "g1.2tb.ai", "g1.20tb.ai", "g1.30tb.ai", "g1.5tb.ai",
]


def chunks(s, n):
    for i in range(0, len(s), n):
        yield s[i:i + n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=24)
    ap.add_argument("--wait", type=int, default=18)
    ap.add_argument("--serial", default="")
    ap.add_argument("--out", default="g1newdiff_result.json")
    a = ap.parse_args()

    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()
    # 把可能挡在前面的 Play 收银台关掉
    U.sh("shell", "am force-stop com.android.vending")
    U.sh("shell", "input keyevent KEYCODE_HOME")

    skus = list(dict.fromkeys(CANDIDATES))
    nb = (len(skus) + a.batch - 1) // a.batch
    print(f"账号={U.current_account()}  候选={len(skus)}  {nb} 批", flush=True)
    pid = U.launch_app()
    if not pid:
        print("!! app 没起来"); return

    found = {}
    for bi, part in enumerate(chunks(skus, a.batch), 1):
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps(part) + ';'
        try:
            r = U.run_trial(pid, wait=a.wait, plan="20x", list_only=True)
        except Exception as e:
            print(f"[{bi}] 异常 {e}", flush=True); continue
        got = r.get("offers", [])
        print(f"[{bi}/{nb}] {len(part)}个 → 命中{len({o.get('product') for o in got})}", flush=True)
        for o in got:
            found.setdefault(o.get("product"), []).append(o)
        if bi % 3 == 0:
            pid = U.launch_app() or pid

    print("\n########## 上架 ##########")
    if not found:
        print("  0 个")
    for p in sorted(found):
        for o in found[p]:
            print(f"  {p:44s} offer={str(o.get('id')):18s} " +
                  " → ".join(f"{x.get('fmt')}({x.get('period')})" for x in o.get("phases", [])))
    json.dump(found, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n{len(found)} 个 SKU 上架 → {a.out}")


if __name__ == "__main__":
    main()
