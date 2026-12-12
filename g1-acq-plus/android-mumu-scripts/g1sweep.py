# -*- coding: utf-8 -*-
"""g1sweep.py —— 全量穷举扫描：只查询、不下单

候选空间取自 scan_everything.py 的容量×后缀组合 + play/ai 家族 + addon，
外加 2026-11-21 GitHub 检索到的新档位（ip_83p、g1.ios.*、.v2、subs_variant 家族）。

输出：g1sweep_result.json（只记有 offer 的 SKU）+ 控制台高亮 0 元档。
"""
import sys, json, time, argparse
import ultra0_opt as U

SIZES = ["30gb", "100gb", "200gb", "2tb", "5tb", "10tb", "20tb", "30tb", "helium"]
SUFFIXES = ["", ".annual", ".v2", ".ai", ".ai.annual", ".ai.subs_variant", ".subs_variant",
            ".1month_eft", ".3months_eft", ".6months_eft", ".12months_eft",
            ".3months_ip_90p", ".3months_ip_85p", ".3months_ip_80p", ".3months_ip_75p",
            ".3months_ip_90p.acq", ".3months_ip_85p.acq", ".3months_ip_83p.acq",
            ".3months_ip_75p.acq"]
PLAY_EXTRA = ["g1.play", "g1.play.ai", "g1.play.ai.pro", "g1.play.ai.plus", "g1.play.ai.ultra",
              "g1.play.pro", "g1.play.plus", "g1.play.home", "g1.play.health", "g1.play.helium",
              "g1.play.30gb", "g1.play.100gb", "g1.play.200gb",
              "g1.play.2tb", "g1.play.5tb", "g1.play.10tb", "g1.play.20tb", "g1.play.30tb"]
PLAY_MONTHS = [f"g1.play.{s}.{m}" for s in ("2tb", "5tb", "10tb", "20tb", "30tb")
               for m in ("1month", "3month", "6month", "12month")]
AI_EXTRA = ["g1.ai", "g1.ai.pro", "g1.ai.plus", "g1.ai.ultra",
            "g1.ai.pro.annual", "g1.ai.ultra.annual", "g1.ai.pro.subs_variant",
            "g1.ai.ultra.subs_variant", "g1.ai.plus.subs_variant",
            "g1.ai.ultra.3months_ip_90p.acq", "g1.ai.ultra.3months_ip_75p.acq",
            "g1.30tb.ai", "g1.30tb.ai.subs_variant", "g1.20tb.ai", "g1.20tb.ai.subs_variant",
            "g1.5tb.ai", "g1.5tb.ai.subs_variant"]
IOS_EXTRA = ["g1.ios.30gb.m", "g1.ios.100gb.m", "g1.ios.12tb.m", "g1.ios.20tb.m",
             "g1.ios.20tb.m.v2", "g1.ios.30tb.m", "g1.ios.30tb.ai.pro.m"]
ADDONS = ["g1.youtube_premium_individual_add_on", "g1.youtube_premium_family_add_on",
          "g1.home_premium", "g1.health_premium", "g1.pro", "g1.plus", "g1.premium",
          "g1.ultra", "g1.ultra.20tb", "g1.ultra.30tb", "g1.30gb.lite"]


def all_candidates():
    out = []
    for s in SIZES:
        for suf in SUFFIXES:
            out.append("g1." + s + suf)
    out += PLAY_EXTRA + PLAY_MONTHS + AI_EXTRA + IOS_EXTRA + ADDONS
    return list(dict.fromkeys(out))


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def bootstrap(serial):
    U.ensure_adb(); U.ensure_device(serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()


def is_free(o):
    for ph in o.get("phases", []):
        try:
            if int(ph.get("micros") or -1) == 0:
                return True
        except Exception:
            pass
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--wait", type=int, default=22)
    ap.add_argument("--serial", default="")
    ap.add_argument("--no-boot", action="store_true")
    ap.add_argument("--out", default="g1sweep_result.json")
    a = ap.parse_args()
    if not a.no_boot:
        bootstrap(a.serial)

    skus = all_candidates()
    print(f"候选 {len(skus)} 个 / 账号={U.current_account()}", flush=True)
    pid = U.launch_app()
    if not pid:
        print("!! Google One 没起来"); return

    found, free, okcnt = {}, [], 0
    for bi, part in enumerate(chunks(skus, a.batch), 1):
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps(part) + ';'
        try:
            r = U.run_trial(pid, wait=a.wait, plan="20x", list_only=True)
        except Exception as e:
            print(f"[{bi}] 异常 {e}", flush=True); continue
        got = r.get("offers", [])
        okcnt += 1
        tag = "".join("*" if any(is_free(o) for o in got) else "." for _ in [0])
        print(f"[{bi}/{(len(skus)+a.batch-1)//a.batch}] 查询{len(part)}个 → 命中{len(got)} {tag}", flush=True)
        for o in got:
            found.setdefault(o.get("product"), []).append(o)
            if is_free(o):
                free.append(o)
                print("   *** 0元档:", o.get("product"), o.get("id"),
                      [p.get("fmt") for p in o.get("phases", [])], flush=True)
        if bi % 3 == 0:
            pid = U.launch_app() or pid      # 防进程被回收

    print("\n########## 上架 SKU ##########")
    for p in sorted(found):
        for o in found[p]:
            ph = " → ".join(f"{x.get('fmt')}({x.get('period')})" for x in o.get("phases", []))
            print(f"  {p:46s} offer={str(o.get('id')):28s} {ph}")
    print(f"\n合计：{len(found)} 个 SKU 有 offer，其中 {len({o.get('product') for o in free})} 个含 0 元档")
    json.dump(found, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("已存", a.out)


if __name__ == "__main__":
    main()
