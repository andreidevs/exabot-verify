# -*- coding: utf-8 -*-
"""g1bfmatrix.py —— 黑五 5 折横幅对应的低百分比折扣档穷举（40p~69p）

Google One 首页实测出现横幅「会员专享：Google AI 方案低至 5 折 · 黑色星期五最强特惠」。
之前的矩阵只测了 70p~100p，5 折 = ip_50p 从未测过。
"""
import json, argparse
import ultra0_opt as U

BASE = ["g1.20tb", "g1.20tb.v2", "g1.30tb", "g1.play.20tb",
        "g1.ai.pro", "g1.play.ai.pro", "g1.2tb", "g1.helium"]
PERIOD = ["1months", "3months", "6months", "12months"]
PCT = ["40p", "45p", "50p", "55p", "60p", "65p", "69p"]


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=24)
    ap.add_argument("--wait", type=int, default=20)
    ap.add_argument("--serial", default="")
    a = ap.parse_args()
    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()

    skus = candidates()
    nb = (len(skus) + a.batch - 1) // a.batch
    print(f"候选 {len(skus)} / {nb} 批", flush=True)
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
        print(f"[{bi}/{nb}] {len(part)}个 → 命中{len(got)}", flush=True)
        for o in got:
            found.setdefault(o.get("product"), []).append(o)
            ph = " → ".join(f"{x.get('fmt')}" for x in o.get("phases", []))
            print("   HIT", o.get("product"), o.get("id"), ph, flush=True)
        if bi % 4 == 0:
            pid = U.launch_app() or pid

    print("\n########## 命中 ##########")
    if not found:
        print("  全部 n=0 —— 黑五横幅对应的 ip_ 档不在 Play 计费目录里")
    for p in sorted(found):
        for o in found[p]:
            print(f"  {p:44s} offer={str(o.get('id')):14s} " +
                  " → ".join(f"{x.get('fmt')}" for x in o.get("phases", [])))
    json.dump(found, open("g1bfmatrix_result.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
