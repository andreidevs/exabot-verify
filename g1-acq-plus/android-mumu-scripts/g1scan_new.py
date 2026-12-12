# -*- coding: utf-8 -*-
"""g1scan_new.py —— 只查询、不下单：验证全网新发现的 SKU 在当前账号/地区是否上架

用法:
    py g1scan_new.py              # 扫 NEW_SKUS
    py g1scan_new.py --all        # 扫 NEW_SKUS + 已有 PLAN_SPEC 全量
    py g1scan_new.py --batch 12   # 每批 12 个（默认 15）
"""
import sys, json, time, argparse
import ultra0_opt as U

# ---- 全网新发现（2026-11-21 GitHub 检索）----
NEW_SKUS = [
    # Ultra 20TB 另一条定价线 / 新 SKU
    "g1.20tb.v2",
    "g1.play.10tb",
    # Ultra 30TB 的 ai / subs_variant 家族
    "g1.30tb.ai",
    "g1.30tb.ai.subs_variant",
    "g1.20tb.ai",
    "g1.20tb.ai.subs_variant",
    "g1.5tb.ai",
    "g1.5tb.ai.subs_variant",
    # Ultra 顶层
    "g1.ai.ultra",
    "g1.ai.ultra.annual",
    "g1.ai.ultra.subs_variant",
    "g1.ai.pro.annual",
    "g1.ai.pro.subs_variant",
    "g1.ai.plus.subs_variant",
    # 年付 / 试用专用
    "g1.20tb.12months_eft",
    "g1.30tb.12months_eft",
    "g1.20tb.1month_eft",
    "g1.30tb.1month_eft",
    # 新折扣档位 ip_83p（社区新发现）
    "g1.30gb.3months_ip_83p.acq",
    "g1.100gb.3months_ip_83p.acq",
    "g1.200gb.3months_ip_83p.acq",
    "g1.helium.3months_ip_83p.acq",
    # 已消耗档位复查
    "g1.20tb.3months_ip_90p.acq",
    "g1.20tb.3months_ip_75p.acq",
    "g1.ai.ultra.3months_ip_90p.acq",
    "g1.ai.ultra.3months_ip_75p.acq",
    # 存储 subs_variant
    "g1.100gb.subs_variant",
    "g1.200gb.subs_variant",
    "g1.30gb.lite",
    # play 前缀家族
    "g1.play.100gb",
    "g1.play.200gb",
    "g1.play.30gb",
    "g1.play.2tb.ai.subs_variant",
    "g1.play.2tb.subs_variant",
]


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def scan(skus, batch=15, wait=30):
    pid = U.launch_app()
    if not pid:
        print("!! Google One 没起来")
        return {}
    found = {}
    total = 0
    for bi, part in enumerate(chunks(skus, batch), 1):
        total += 1
        print(f"\n===== 批次 {bi} ({len(part)} 个) =====")
        print("  " + ", ".join(part))
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps(part) + ';'
        try:
            r = U.run_trial(pid, wait=wait, plan="20x", list_only=True)
        except Exception as e:
            print("  批次异常:", e)
            continue
        for o in r.get("offers", []):
            p = o.get("product")
            found.setdefault(p, []).append(o)
        codes = [e for e in r.get("events", []) if e.get("ev") == "pd"]
        print("  pd:", codes)
    return found


def bootstrap(serial=""):
    """装好 ADB 路径、选中设备、确保 root / frida-server / 模块 / 网络"""
    U.ensure_adb()
    U.ensure_device(serial)
    U.ensure_root()
    U.ensure_network()
    U.ensure_frida_server()
    U.ensure_module_apk()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="连带 PLAN_SPEC 全量")
    ap.add_argument("--batch", type=int, default=15)
    ap.add_argument("--wait", type=int, default=30)
    ap.add_argument("--serial", default="")
    ap.add_argument("--no-boot", action="store_true", help="跳过环境自检")
    a = ap.parse_args()
    if not a.no_boot:
        bootstrap(a.serial)

    skus = list(dict.fromkeys(NEW_SKUS))
    if a.all:
        for spec in U.PLAN_SPEC.values():
            if spec[0] not in skus:
                skus.append(spec[0])

    print(f"候选 {len(skus)} 个，账号={U.current_account()}，地区={U.current_play_account()}")
    found = scan(skus, a.batch, a.wait)

    print("\n\n########## 结果 ##########")
    if not found:
        print("全部 n=0 —— 这批 SKU 在当前账号/地区都没上架")
        return
    for p, offs in sorted(found.items()):
        print(f"\n{p}")
        for o in offs:
            ph = " → ".join(f"{x.get('fmt')}({x.get('period')})" for x in o.get("phases", []))
            print(f"   offer={o.get('id')}  {ph}")
    out = "g1scan_new_result.json"
    json.dump(found, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n已存 {out}：{len(found)} 个 SKU 有 offer")


if __name__ == "__main__":
    main()
