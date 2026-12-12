# -*- coding: utf-8 -*-
"""g1v2proration.py —— 测 g1.20tb.v2 用现有 Pro 订阅能折出多久

只拉起收银台、只读页面文字，绝不点「订阅」。
mode 1 = TIME_PRORATION（按剩余时间折算，新到期日 = 现在 + 旧订阅残值 ÷ 新档月价 × 30）

用法:
    py g1v2proration.py                 # 默认 g1.20tb.v2, mode 1
    py g1v2proration.py --sku g1.30tb   # 换目标
    py g1v2proration.py --mode 5        # 换折算模式
"""
import argparse, json, time, re
import ultra0_opt as U


def sheet_text():
    ns = [n["text"] for n in U.nodes(U.ui_xml()) if n["text"].strip()]
    return " | ".join(ns)


def parse(txt):
    out = {"raw": txt}
    CUR = r"(US\$|JP\$|JP¥|NT\$|HK\$|TRY|₺|₹|£|€)"
    m = re.search(r"今天[^|]{0,40}?" + CUR + r"\s?([\d,]+\.?\d*)", txt)
    if not m:
        m = re.search(CUR + r"\s?([\d,]+\.?\d*)\s*\|?\s*\d+\s*天", txt)
    if m:
        out["first_price"] = m.group(0).strip().rstrip("|").strip()
    else:
        c = re.findall(CUR + r"\s?([\d,]+\.?\d*)", txt)
        if c:
            out["first_price"] = min(c, key=lambda x: float(x[1].replace(",", "")))[0] + \
                                 min(c, key=lambda x: float(x[1].replace(",", "")))[1]
    m = re.search(r"(\d+)\s*天（包含[^）]*?折算出的\s*(\d+)\s*天", txt)
    if m:
        out["total_days"] = int(m.group(1))
        out["prorated_days"] = int(m.group(2))
    else:
        m = re.search(r"(\d+)\s*天", txt)
        if m:
            out["total_days"] = int(m.group(1))
    out["dates"] = re.findall(r"开始日期：(\d{4}年\d{1,2}月\d{1,2}日)", txt)
    out["prices"] = re.findall(CUR + r"\s?[\d,]+\.?\d*/month", txt)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sku", default="g1.20tb.v2")
    ap.add_argument("--mode", type=int, default=1)
    ap.add_argument("--serial", default="")
    ap.add_argument("--wait", type=int, default=45)
    a = ap.parse_args()

    U.ensure_adb(); U.ensure_device(a.serial); U.ensure_root()
    U.ensure_network(); U.ensure_frida_server(); U.ensure_module_apk()

    info = U.read_purchase_token()
    if not info:
        print("!! 没读到 purchaseToken，这个号没有活跃订阅"); return
    print()
    print(f"  当前订阅 : {info.get('productId')}")
    print(f"  订单号   : {info.get('orderId')}")
    print(f"  token    : {(info.get('token') or '')[:36]}… ({len(info.get('token') or '')}B)")
    print(f"  目标商品 : {a.sku}")
    print(f"  折算模式 : {a.mode} " +
          {1: "TIME_PRORATION 按时间折算", 2: "CHARGE_PRORATED_PRICE 补差价",
           3: "WITHOUT_PRORATION 不折算", 4: "DEFERRED 旧订阅结束后生效",
           5: "CHARGE_FULL_PRICE 全额立即扣"}.get(a.mode, "?"))
    print()

    pid = U.launch_app()
    if not pid:
        print("!! Google One 没起来"); return

    res = U.run_upgrade(pid, a.sku, info["token"], mode=a.mode, offer_id="", wait=a.wait)
    lc = res.get("launched") or {}
    print()
    if lc.get("code") != 0:
        print(f"!! 收银台没拉起来 code={lc.get('code')} msg={lc.get('msg')}")
        for e in res.get("errors", [])[:6]:
            print("   ", e)
        return

    q = {}
    for _ in range(5):
        time.sleep(2)
        q = parse(sheet_text())
        if q.get("first_price"):
            break

    print("── 收银台解读 ──")
    if not q.get("first_price"):
        print("  没读到价格，页面可能还没渲染完")
    else:
        print(f"  首期扣款 : {q['first_price']}")
    if q.get("total_days"):
        t = q["total_days"]; p = q.get("prorated_days", 0)
        print(f"  有效期   : {t} 天")
        if p:
            print(f"  折算     : 其中 {p} 天来自当前 Pro 订阅")
            print(f"  新周期   : {t - p} 天（{a.sku} 本身）")
            print(f"  净增     : {p} 天")
    for i, d in enumerate(q.get("dates") or [], 1):
        pr = (q.get("prices") or [""] * 9)[i - 1] if q.get("prices") else ""
        print(f"  第{i}个节点 : {d}  {pr}")
    print()
    print("── 收银台原文 ──")
    print("  " + (q.get("raw") or "")[:900])
    print()
    print("脚本不会点「订阅」。确认无误后你自己点。")
    json.dump(q, open("g1v2proration_result.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
