# -*- coding: utf-8 -*-
"""g1ipmatrix.py —— Ultra 折扣档百分比矩阵穷举

社区已知：ip_75p / ip_80p / ip_83p / ip_85p / ip_90p 五档存在。
ip_100p 理论上 = 100% off = 0 元，从未在任何仓库出现，本脚本直接对 Play 服务端求证。

组合：BASE × PERIOD × PCT × (带/不带 .acq)
只查询，不下单。命中 0 元档时高亮。
"""
import json, argparse
import ultra0_opt as U

BASE = [
    "g1.20tb", "g1.20tb.v2", "g1.30tb", "g1.ai.ultra", "g1.ai.pro",
    "g1.play.20tb", "g1.play.ai.pro", "g1.30tb.ai", "g1.20tb.ai",
]
PERIOD = ["1months", "3months", "6months", "12months"]
PCT = ["70p", "75p", "80p", "83p", "85p", "88p", "90p", "95p", "97p", "98p", "99p", "100p"]


def candidates():
    out = []
    for b in BASE:
        for p in PERIOD:
            for pct in PCT:
                out.append(f"{b}.{p}_ip_{pct}.acq")
                out.append(f"{b}.{p}_ip_{pct}")
    return list(dict.fromkeys(out))


def chunks(s, n):
    for i in range(0, len(s), n):
        yield s[i:i + n]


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
    ap.add_argument("--batch", type=int, default=24)
    ap.add_argument("--wait", type=int, default=22)
    ap.add_argument("--serial", default="")
    ap.add_argument("--no-boot", action="store_true")
    ap.add_argument("--out", default="g1ipmatrix_result.json")
    a = ap.parse_args()
    if not a.no_boot:
        bootstrap(a.serial)

    skus = candidates()
    nb = (len(skus) + a.batch - 1) // a.batch
    print(f"候选 {len(skus)} 个 / {nb} 批 / 账号={U.current_account()}", flush=True)
    pid = U.launch_app()
    if not pid:
        print("!! app 没起来"); return

    found, free = {}, []
    for bi, part in enumerate(chunks(skus, a.batch), 1):
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps(part) + ';'
        try:
            r = U.run_trial(pid, wait=a.wait, plan="20x", list_only=True)
        except Exception as e:
            print(f"[{bi}] 异常 {e}", flush=True); continue
        got = r.get("offers", [])
        print(f"[{bi}/{nb}] {len(part)}个 → 命中{len(got)}", flush=True)
        for o in got:
            found.setdefault(o.get("product"), []).append(o)
            if is_free(o):
                free.append(o)
                print("   *** 0元:", o.get("product"), o.get("id"),
                      [p.get("fmt") for p in o.get("phases", [])], flush=True)
        if bi % 4 == 0:
            pid = U.launch_app() or pid

    print("\n########## 命中 ##########")
    for p in sorted(found):
        for o in found[p]:
            ph = " → ".join(f"{x.get('fmt')}({x.get('period')})" for x in o.get("phases", []))
            print(f"  {p:52s} offer={str(o.get('id')):14s} {ph}")
    if not found:
        print("  全部 n=0 —— Ultra 折扣档在本账号已全部消耗，或该百分比档不存在")
    json.dump(found, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("已存", a.out)


if __name__ == "__main__":
    main()
