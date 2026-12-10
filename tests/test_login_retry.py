# -*- coding: utf-8 -*-
"""登录重试：连续失败达阈值后整页重载，从登录页重新开始。"""
import os
import sys
import time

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


def 配置(阈值=10, 间隔=0.02):
    return {
        "结束时间": None, "开始时间": None, "模式": "列表循环", "轮询间隔秒": 0,
        "实验班可替换": True, "提交模式": 2, "每分钟提交次数": 0,
        "单课程查询间隔秒": 0.5, "标签": "",
        "入口": MOCK, "重新登录等待秒": 30, "自动登录": True,
        "账号": "demo", "密码": "demo", "验证码重试次数": 5,
        "登录重试间隔秒": 间隔, "登录失败重载阈值": 阈值,
        "课程": [{"课程号": "000000000005", "课序号": "01",
                  "实验班课序号": "01", "名称": "示例课程E"}],
    }


with sync_playwright() as p:
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()
    page.goto(MOCK, wait_until="load")

    # 场景 1：阈值 10，一直失败 -> 至少一次整页重载
    print("\n[1] 连续失败达到阈值 -> 重载登录页")
    cfg = 配置(阈值=10, 间隔=0.02)
    bot = xk.抢课(cfg)
    bot.page = page
    bot.页面状态 = lambda: {"loggedIn": False, "hasLoginForm": True, "url": MOCK}
    次 = []

    def 假登录():
        次.append(1)
        return False, "temp", "读不到验证码图片"

    bot.登录一次 = 假登录
    跳转 = []
    page.on("framenavigated", lambda f: 跳转.append(f.url))
    t0 = time.time()
    ok = bot.确保登录(秒=1.0)
    用时 = time.time() - t0
    print(f"   结果={ok} 尝试={len(次)} 重载={len(跳转)} 用时={用时:.1f}s")
    断言(ok is False, "超时后返回 False", str(ok))
    断言(len(次) >= 10, "确实跑满 10 次以上", f"{len(次)} 次")
    断言(len(跳转) >= 1, "触发了整页重载", f"{len(跳转)} 次")

    # 场景 2：阈值 3，重载更早
    print("\n[2] 阈值 3 -> 更早重载")
    cfg2 = 配置(阈值=3, 间隔=0.02)
    bot2 = xk.抢课(cfg2)
    bot2.page = page
    bot2.页面状态 = lambda: {"loggedIn": False, "hasLoginForm": True, "url": MOCK}
    次2 = []
    bot2.登录一次 = lambda: (次2.append(1), (False, "temp", "读不到验证码图片"))[1]
    跳转2 = []
    page.on("framenavigated", lambda f: 跳转2.append(f.url))
    bot2.确保登录(秒=0.5)
    print(f"   尝试={len(次2)} 重载={len(跳转2)}")
    断言(len(跳转2) >= 1, "阈值 3 也会重载", f"{len(跳转2)} 次")

    # 场景 3：中途成功 -> 立即返回，不再重载
    print("\n[3] 中途登录成功 -> 立即返回")
    cfg3 = 配置(阈值=10, 间隔=0.02)
    bot3 = xk.抢课(cfg3)
    bot3.page = page
    bot3.页面状态 = lambda: {"loggedIn": False, "hasLoginForm": True, "url": MOCK}
    次3 = []

    def 前两次失败():
        次3.append(1)
        if len(次3) < 2:
            return False, "captcha", "验证码不对"
        return True, "ok", "验证码 ok"

    bot3.登录一次 = 前两次失败
    bot3.清障 = lambda *a, **k: 0
    bot3.有遮挡 = lambda: False
    t0 = time.time()
    ok3 = bot3.确保登录(秒=5)
    print(f"   结果={ok3} 尝试={len(次3)} 用时={time.time()-t0:.2f}s")
    断言(ok3 is True and len(次3) == 2, "第 2 次成功即返回", f"{len(次3)} 次")

    ctx.close()

print("\n" + "=" * 50)
print(f"登录重试：{通过} 通过 / {失败} 失败")
print("=" * 50)
sys.exit(0 if 失败 == 0 else 1)
