# -*- coding: utf-8 -*-
"""真机冒烟：确认脚本在真实登录页上「只等跳转、不乱点」，且元素探针不报错。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk
from playwright.sync_api import sync_playwright

cfg = {
    "结束时间": None, "模式": "列表循环", "轮询间隔秒": 2, "实验班可替换": True,
    "标签": "推荐课程", "入口": xk.入口, "重新登录等待秒": 20,
    "课程": [{"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"}],
}

with sync_playwright() as p:
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()
    bot = xk.抢课(cfg)
    bot.page = page
    page.goto(xk.入口, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)

    st = bot.页面状态()
    print("页面状态:", {k: v for k, v in st.items() if k != "bodyText"})
    print("  hasLoginForm =", st["hasLoginForm"], "(期望 True)")
    print("  loggedIn     =", st["loggedIn"], "(期望 False)")

    ok = bot.等到登录页跳转(超时秒=6)
    print("等到登录页跳转() =>", ok, "(期望 False：没人登录)")

    bot.关公告()
    print("关公告() 未报错")
    print("搜索框:", bot.搜索框(), "(期望 None)")
    print("查询按钮:", bot.查询按钮(), "(期望 None)")

    os.makedirs(xk.调试目录, exist_ok=True)
    page.screenshot(path=os.path.join(xk.调试目录, "real_login.png"), full_page=True)
    ctx.close()

断言 = (st["hasLoginForm"] is True and st["loggedIn"] is False and ok is False)
print("\n真机冒烟:", "通过 ✔" if 断言 else "失败 ✘")
sys.exit(0 if 断言 else 1)
