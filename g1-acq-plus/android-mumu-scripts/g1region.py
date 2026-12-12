#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Play 账号国家检测 / 切换 / TRY 报价验证

用法：
  python g1region.py detect        读当前账号国家 + 注入实测币种
  python g1region.py probe         用注入查全部候选 SKU 的币种与价格
  python g1region.py switch TR     执行切区（不可逆，12 个月一次）
  python g1region.py watch         轮询币种，直到变成目标区

依赖同目录 ultra0_opt.py。
"""
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ultra0_opt as core

# 30TB Ultra 的候选 SKU —— 一次全查，哪个有报价就是它
ULTRA_SKUS = [
    "g1.play.20tb", "g1.30tb", "g1.play.30tb",
    "g1.ai.ultra.30tb", "g1.play.ai.pro", "g1.ai.pro",
    "g1.2tb.ai.subs_variant",
]

PREFS_DIRS = [
    "/data/data/com.android.vending/shared_prefs",
    "/data/data/com.google.android.gms/shared_prefs",
    "/data/user/0/com.android.vending/shared_prefs",
    "/data/user/0/com.google.android.gms/shared_prefs",
]

COUNTRY_KEYS = ("country", "country_code", "play_country", "billing_country",
                "device_country", "account_country", "purchase_country")


def _su(cmd, timeout=30):
    """root 下执行；非 root 自动退回普通 shell"""
    if "uid=0" in core.sh("shell", "id"):
        return core.sh("shell", f"su -c '{cmd}'", timeout=timeout)
    return core.sh("shell", cmd, timeout=timeout)


# ---------- 本地缓存读取 ----------
def read_prefs_country():
    """从 Play / GMS 的 shared_prefs 里挖 country 键，返回 {key: value}"""
    out = {}
    for d in PREFS_DIRS:
        listing = _su(f"ls {d} 2>/dev/null")
        if not listing.strip():
            continue
        for f in listing.split():
            name = f.strip()
            if not name.endswith(".xml"):
                continue
            body = _su(f"cat {d}/{name} 2>/dev/null")
            if not body:
                continue
            for m in re.finditer(
                    r'name="([A-Za-z_]*country[A-Za-z_]*)"[^>]*>([^<]{1,24})<', body):
                key, val = m.group(1), m.group(2).strip()
                if val and val.lower() not in ("false", "true", "null"):
                    out.setdefault(key, val)
    return out


def read_props():
    """SIM / 运营商 / 语言里的国家线索"""
    keys = ("gsm.sim.operator.iso-country", "gsm.operator.iso-country",
            "ro.product.locale", "persist.sys.country", "ro.product.locale.region")
    out = {}
    for k in keys:
        v = core.sh("shell", f"getprop {k}").strip()
        if v:
            out[k] = v
    return out


def read_ip_country():
    """出口 IP 归属，用 Cloudflare trace"""
    try:
        r = core.sh("shell", "curl -s --max-time 8 https://www.cloudflare.com/cdn-cgi/trace")
        m = re.search(r"^loc=([A-Z]{2})$", r, re.M)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


# ---------- 注入实测 ----------
def probe(cur_only=False):
    """注入查全部 SKU，返回 (setup_code, [offer...])"""
    pid = core.launch_app()
    if not pid:
        core.err("Google One 启动失败")
        return None, []
    plan = "20x" if cur_only else "20x"
    res = core.run_trial(pid, wait=40, plan=plan, list_only=True)
    return res.get("setup_code"), res.get("offers", [])


def summarize(offers):
    """按币种聚合，一眼看出账号在哪个区"""
    by_cur = {}
    for o in offers:
        cur = o.get("cur") or "?"
        by_cur.setdefault(cur, []).append(o)
    for cur, items in sorted(by_cur.items()):
        print(f"\n  ── 币种 {cur}（{len(items)} 个 offer）")
        for o in items:
            micros = o.get("micros")
            try:
                amt = int(micros) / 1_000_000
            except Exception:
                amt = -1
            tag = "免费" if amt == 0 else f"{amt:,.2f}"
            print(f"     {o.get('product','?'):28s} {str(o.get('id')):24s} "
                  f"{str(o.get('period')):5s} {tag:>14s} {o.get('cur','')}")
    return by_cur


# ---------- 切区 ----------
def open_country_page():
    """打开 Play 商店的国家/地区设置页"""
    core.sh("shell", "am start -n com.android.vending/"
                     "com.google.android.finsky.activities.MainActivity")
    time.sleep(4)
    # 头像 → 设置
    for label in ("账号", "Account", "设置", "Settings"):
        if core.tap_text(label):
            time.sleep(2)
    for label in ("通用", "General", "账号和设备偏好设置",
                  "Account and device preferences"):
        if core.tap_text(label):
            time.sleep(2)
    for label in ("国家/地区", "Country/region", "国家", "Country"):
        if core.tap_text(label):
            time.sleep(2)
            return True
    return False


def list_country_options():
    """读当前页可选国家"""
    xml = core.ui_xml()
    ns = [n for n in core.nodes(xml) if n["text"].strip()]
    return [n["text"] for n in ns]


def switch_country(target="TR"):
    """执行切区。不可逆 —— 12 个月只能一次"""
    core.warn(f"即将把 Play 账号国家切到 {target}，12 个月内不能改回")
    print()
    print("  切换前必须满足：")
    print("    · 账号无活跃订阅、无余额")
    print("    · 出口 IP 已在目标国")
    print("    · 12 个月内没切过国家")
    print()
    if input("  输入 yes 继续：").strip().lower() != "yes":
        core.note("已取消")
        return False

    ipc = read_ip_country()
    core.note(f"当前出口 IP 归属：{ipc or '读不到'}")
    if ipc and ipc != target:
        core.err(f"IP 在 {ipc}，不是 {target}。先挂目标国代理再切，否则切了也会被拒")
        return False

    if not open_country_page():
        core.err("没走到国家/地区页，手动点：Play 商店 → 头像 → 设置 → 通用 → "
                 "账号和设备偏好设置 → 国家/地区")
        core.dump_screen(with_index=True) if hasattr(core, "dump_screen") else None
        return False

    opts = list_country_options()
    core.note(f"页面选项：{opts[:12]}")
    names = {"TR": ("土耳其", "Türkiye", "Turkey"),
             "JP": ("日本", "Japan"),
             "US": ("美国", "United States")}.get(target, ())
    for label in names:
        if core.tap_text(label):
            time.sleep(3)
            core.ok(f"已选 {label}")
            break
    else:
        core.err(f"页面上没找到 {names}，可能不满足切区条件")
        return False

    # 确认页
    for label in ("继续", "Continue", "确认", "Confirm"):
        if core.tap_button_exact(label) or core.tap_text(label):
            time.sleep(4)
            break

    core.note("切区提交完成，等服务端生效（通常立即，最多 48 小时）")
    core.note("接着添加土区支付方式，否则收银台会报无可用付款方式")
    return True


# ---------- 入口 ----------
def cmd_detect():
    core.step("读取账号国家线索")
    prefs = read_prefs_country()
    props = read_props()
    ipc = read_ip_country()

    print()
    core.note(f"出口 IP 归属     : {ipc or '读不到'}")
    for k, v in props.items():
        core.note(f"{k:28s}: {v}")
    if prefs:
        for k, v in prefs.items():
            core.note(f"prefs.{k:22s}: {v}")
    else:
        core.warn("prefs 里没挖到 country 键（可能需要 root，或键名不同）")

    core.step("注入实测币种（这一步才是准的）")
    setup, offers = probe()
    if setup not in (0, None):
        core.err(f"setup code={setup}（3=设备没有 Google 账号）")
        return
    if not offers:
        core.warn("没有返回 offer，SKU 可能全不对")
        return
    by_cur = summarize(offers)
    print()
    for cur in by_cur:
        hint = {"TRY": "土耳其区", "JPY": "日区", "USD": "美区",
                "EUR": "欧区", "GBP": "英区", "HKD": "港区"}.get(cur, "未知区")
        core.ok(f"账号结算币种 = {cur} → {hint}")


def cmd_probe():
    core.step("全量探测 SKU 报价")
    setup, offers = probe()
    if setup not in (0, None):
        core.err(f"setup code={setup}")
        return
    if not offers:
        core.warn("0 条 offer，候选 SKU 全不对，需要抓真实 SKU")
        return
    summarize(offers)
    zero = [o for o in offers if str(o.get("micros")) == "0"]
    print()
    core.ok(f"共 {len(offers)} 条，其中 {len(zero)} 条 0 元")
    for o in zero:
        core.note(f"  {o.get('product')} / {o.get('id')} / {o.get('period')} / "
                  f"{o.get('cur')}")


def cmd_switch(target):
    switch_country(target)


def cmd_watch(target="TR", minutes=10):
    core.step(f"轮询币种，等待变成 {target}")
    end = time.time() + minutes * 60
    while time.time() < end:
        setup, offers = probe()
        curs = {o.get("cur") for o in offers if o.get("cur")}
        core.note(f"[{time.strftime('%H:%M:%S')}] 币种={curs or '无'}")
        want = {"TR": "TRY", "JP": "JPY", "US": "USD"}.get(target, target)
        if want in curs:
            core.ok(f"已生效：{want}")
            return
        time.sleep(45)
    core.warn("超时，切区可能还在审核中（最多 48 小时）")


def main():
    core.ADB = core.find_adb()
    core.ensure_device()
    core.ensure_root()

    arg = sys.argv[1:] or ["detect"]
    cmd = arg[0].lower()
    if cmd == "detect":
        cmd_detect()
    elif cmd == "probe":
        cmd_probe()
    elif cmd == "switch":
        cmd_switch((arg[1] if len(arg) > 1 else "TR").upper())
    elif cmd == "watch":
        cmd_watch((arg[1] if len(arg) > 1 else "TR").upper(),
                  int(arg[2]) if len(arg) > 2 else 10)
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
