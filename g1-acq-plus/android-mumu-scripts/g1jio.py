# -*- coding: utf-8 -*-
"""g1jio.py —— 从印度 Jio 号码取 Google One 18 个月激活链接

结论先说：18 个月**不是 Play 的 SKU**，没有 offerId、没有 offerToken 可注入。
它是 Jio 的运营商促销（offer code Z0241），链路是：

    Jio 号码 → 过 OTP → Jio 后端签发激活链接
      → https://serviceactivation.google.com/subscription/new/XXXX
      → 在 Google 账号上打开 → 18 个月到账 → Play 收银台才显示「免费试用 18 个月」

所以「注入 SKU」这条路物理上不存在，能做的是把这条链接取出来。

用法:
    # 1. 发 OTP
    py g1jio.py --number 91XXXXXXXXXX --send

    # 2. 收 OTP 后验证并取链接
    py g1jio.py --number 91XXXXXXXXXX --otp 123456

    # 3. 取到链接后直接在模拟器上打开
    py g1jio.py --number 91XXXXXXXXXX --otp 123456 --redeem

号码格式：印度号 10 位，前面可带 91。不带 91 会自动补。
"""
import argparse, json, re, sys, time

JIO = "https://www.jio.com"
SEND_OTP = JIO + "/api/jio-login-service/login/sendOtp"
VERIFY_OTP = JIO + "/api/jio-login-service/login/validateOtp"
NAVIGATE = JIO + "/api/jio-ott-service/ott/subscription/navigate/Z0241"
ACTIVATE = JIO + "/api/jio-ott-service/ott/subscription/activate/Z0241?source=JIO"
GOOGLE_AI = JIO + "/api/jio-ott-service/ott/subscription/google-ai"
SUBMIT = JIO + "/api/jio-ott-service/ott/submission/submit"
GOOGLE_PAGE = JIO + "/selfcare/googleai/?header=no&type=Z0241&source=JIO"

# 激活链接形态
ACT_PAT = re.compile(
    r"serviceactivation[.]google[.]com/subscription/new/[A-Za-z0-9_\-%.]+", re.I)

HDRS = {
    "User-Agent": ("Mozilla/5.0 (Linux; Android 15; Pixel 9a) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-IN,en;q=0.9",
    "Origin": JIO,
    "Referer": GOOGLE_PAGE,
}


def norm_number(n: str) -> str:
    d = re.sub(r"\D", "", n or "")
    if len(d) == 10:
        d = "91" + d
    if not d.startswith("91") or len(d) != 12:
        print(f"!! 号码格式不对：{n}（要 10 位印度号，可带 91）")
        sys.exit(1)
    return d


def jload(r):
    try:
        return r.json()
    except Exception:
        try:
            return {"_text": r.text[:400]}
        except Exception:
            return {}


def is_err(r):
    if r.status_code >= 400:
        return True
    d = jload(r)
    if isinstance(d, dict):
        msg = json.dumps(d, ensure_ascii=False).lower()
        if any(k in msg for k in ("error", "invalid", "fail", "not found")):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--number", required=True, help="印度 Jio 号码")
    ap.add_argument("--send", action="store_true", help="只发 OTP")
    ap.add_argument("--otp", help="收到的 OTP")
    ap.add_argument("--redeem", action="store_true", help="取到链接后直接在模拟器上打开")
    ap.add_argument("--save", default="jio_link.txt")
    a = ap.parse_args()

    try:
        import requests
    except ImportError:
        print("!! 缺 requests：pip install requests"); sys.exit(1)

    num = norm_number(a.number)
    s = requests.Session()
    s.headers.update(HDRS)

    # ---- 1. 发 OTP ----
    print(f"\n号码: {num}")
    print("[1/4] 发 OTP …")
    r = s.post(SEND_OTP, json={"mobileNumber": num, "loginFlowType": "MOBILE",
                               "alternateNumber": ""}, timeout=25)
    print(f"      HTTP {r.status_code}  {r.text[:200]}")
    if is_err(r):
        print("      发 OTP 失败（号码不是 Jio、或已被限流）")
        return
    if a.send and not a.otp:
        print("\nOTP 已发。收到后跑：")
        print(f'  py g1jio.py --number {a.number} --otp <6位码>')
        return
    if not a.otp:
        print("\n没给 --otp，停在这一步"); return

    # ---- 2. 验 OTP ----
    print("[2/4] 验 OTP …")
    r = s.post(VERIFY_OTP, json={"mobileNumber": num, "otp": a.otp}, timeout=25)
    print(f"      HTTP {r.status_code}  {r.text[:200]}")
    if is_err(r):
        print("      OTP 不对或已过期"); return

    # ---- 3. 走 Jio 订阅链 ----
    print("[3/4] 调 Jio OTT 订阅接口 …")
    for name, url in (("navigate", NAVIGATE), ("activate", ACTIVATE)):
        try:
            rr = s.get(url, timeout=25)
            print(f"      {name:9s} HTTP {rr.status_code}  {rr.text[:160]}")
        except Exception as e:
            print(f"      {name:9s} 异常 {e}")

    link = None
    try:
        g = s.get(GOOGLE_AI, timeout=25)
        print(f"      google-ai HTTP {g.status_code}  {g.text[:300]}")
        d = jload(g)
        raw = json.dumps(d, ensure_ascii=False) if isinstance(d, (dict, list)) else str(d)
        m = ACT_PAT.search(raw)
        if m:
            link = "https://" + m.group(0)
        elif isinstance(d, dict) and d.get("redirectionURL"):
            m2 = ACT_PAT.search(str(d["redirectionURL"]))
            if m2:
                link = "https://" + m2.group(0)
    except Exception as e:
        print(f"      google-ai 异常 {e}")

    if link:
        # 收尾：提交
        try:
            sub = s.get(SUBMIT, timeout=25)
            print(f"      submit    HTTP {sub.status_code}")
        except Exception:
            pass
        print(f"\n[4/4] ✅ 拿到激活链接：\n  {link}")
        with open(a.save, "w", encoding="utf-8") as f:
            f.write(link + "\n")
        print(f"  已存 {a.save}")
        if a.redeem:
            redeem(link)
    else:
        print("\n[4/4] ❌ 没拿到激活链接。")
        print("  常见原因：这个号码已经领过（Jio 一个号只能领一次）、")
        print("  或者该号不是 Jio 网络、或者促销已结束。")


def redeem(link):
    """把链接在模拟器上打开，并读出结果"""
    import ultra0_opt as U
    print("\n在模拟器上打开激活链接 …")
    U.ensure_adb(); U.ensure_device()
    U.sh("shell", "am force-stop com.android.chrome")
    U.sh("shell", "am start -n com.android.chrome/com.google.android.apps.chrome.Main "
                  f"-a android.intent.action.VIEW -d '{link}'")
    seen = set()
    for i in range(20):
        time.sleep(3)
        t = " | ".join(n["text"].strip() for n in U.nodes(U.ui_xml()) if n["text"].strip())
        if not t or t[:100] in seen:
            continue
        seen.add(t[:100])
        print(f"  +{(i+1)*3}s {t[:260]}")
        if any(k in t for k in ("已激活", "激活成功", "已领取", "成功", "恭喜")):
            print("  ✅ 激活成功")
            return
        if any(k in t for k in ("已使用", "已领取过", "无效", "过期", "不符合")):
            print("  ❌ 这个号或这个账号不能领")
            return
    print("  页面没给出明确结果，去 Play 收银台看实际试用时长")


if __name__ == "__main__":
    main()
