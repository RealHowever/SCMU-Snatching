# -*- coding: utf-8 -*-
"""v1.5 行为验证：未开放拦截框 / 倒计时校准 / 25 秒刷新。"""
import os
import sys
import time
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk
from playwright.sync_api import sync_playwright

MOCK = "file:///" + os.path.join(ROOT, "tests", "mock.html").replace("\\", "/")
通过 = 失败 = 0


def 断言(条件, 名称, 细节=""):
    global 通过, 失败
    if 条件:
        通过 += 1
        print(f"  PASS  {名称}")
    else:
        失败 += 1
        print(f"  FAIL  {名称}  {细节}")


def 配置(标签="", 课程=None):
    return {
        "结束时间": None, "开始时间": None, "模式": "列表循环", "轮询间隔秒": 0.3,
        "实验班可替换": True, "提交模式": 1, "每分钟提交次数": 0, "单课程查询间隔秒": 0.5,
        "标签": 标签, "入口": MOCK, "重新登录等待秒": 30,
        "课程": 课程 or [{"课程号": "000000000005", "课序号": "01",
                          "实验班课序号": "01", "名称": "示例课程E"}],
    }


with sync_playwright() as p:
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()

    # 场景 A：未开放时点选择 -> 拦截框被关掉 + 开始时间按页面校准
    print("\n[场景A] 未开放时点「选择」-> 关掉拦截框并按倒计时校准开始时间")
    page.goto(MOCK + "?closed=45", wait_until="load")
    page.wait_for_timeout(300)
    cfg = 配置()
    cfg["开始时间"] = datetime.now() + timedelta(minutes=30)   # 故意设晚
    bot = xk.抢课(cfg)
    bot.page = page
    倒计时 = bot.页面倒计时()
    print(f"   页面倒计时: {倒计时}")
    ok, 原因 = bot.抢一次(cfg["课程"][0])
    page.wait_for_timeout(200)
    框可见 = page.evaluate("() => getComputedStyle(document.getElementById('errBox')).display")
    校准 = bot.cfg.get("开始时间")
    偏差 = abs((校准 - datetime.now()).total_seconds() - 45) if 校准 else 999
    print(f"   结果={ok} 原因={原因} 拦截框={框可见} 校准后={校准}")
    断言(倒计时.get("kind") == "start", "能读出页面开始倒计时", str(倒计时))
    断言(ok is False and "不在轮次开放" in 原因, "识别为未开放", str(原因))
    断言(框可见 == "none", "拦截框被点掉了", 框可见)
    断言(校准 is not None and 偏差 < 10, "开始时间按页面校准到 ~45 秒后", f"偏差 {偏差:.0f}s")

    # 场景 B：等开始时间会按页面倒计时走，且每 N 秒刷新页面
    print("\n[场景B] 等待期间用页面倒计时 + 定时刷新")
    page.goto(MOCK + "?closed=3", wait_until="load")
    page.wait_for_timeout(300)
    cfg2 = 配置()
    cfg2["开始时间"] = datetime.now() + timedelta(minutes=30)   # 配置错得离谱
    cfg2["等待刷新间隔秒"] = 1
    bot2 = xk.抢课(cfg2)
    bot2.page = page
    刷新次数 = {"n": 0}
    原刷新 = bot2.刷新页面状态

    def 计数刷新():
        刷新次数["n"] += 1
        return 原刷新()

    bot2.刷新页面状态 = 计数刷新
    t0 = time.time()
    bot2.等开始时间(cfg2["开始时间"])
    用时 = time.time() - t0
    print(f"   等待 {用时:.1f}s，刷新 {刷新次数['n']} 次")
    断言(用时 < 10, "按页面倒计时（3 秒）而不是配置的 30 分钟", f"{用时:.1f}s")
    断言(刷新次数["n"] >= 1, "等待期间有刷新页面", f"{刷新次数['n']} 次")

    # 场景 C：配置正确时不报警、不等
    print("\n[场景C] 开始时间配置正确 -> 不等待")
    page.goto(MOCK, wait_until="load")
    cfg3 = 配置()
    cfg3["开始时间"] = datetime.now() - timedelta(seconds=5)
    bot3 = xk.抢课(cfg3)
    bot3.page = page
    t0 = time.time()
    bot3.等开始时间(cfg3["开始时间"])
    断言(time.time() - t0 < 0.3, "已过开始时间 -> 立即开抢", f"{time.time() - t0:.2f}s")

    ctx.close()

print("\n" + "=" * 50)
print(f"v1.5 验证：{通过} 通过 / {失败} 失败")
print("=" * 50)
sys.exit(0 if 失败 == 0 else 1)
