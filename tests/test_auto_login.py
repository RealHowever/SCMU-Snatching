# -*- coding: utf-8 -*-
"""
真机验证「自动登录」整条链路（用假账号，不需要真密码）。

能验证到：
  1. 能定位并填写 用户名/密码/验证码 三个输入框
  2. 能从 #vcodeImg 取到验证码图并用 ddddocr 识别
  3. 点「登录」后服务端确实收到请求并给出响应
  4. 验证码被判错时会自动换图重试；账号类错误则立刻停下（不试锁账号）
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk
from playwright.sync_api import sync_playwright

cfg = {
    "结束时间": None, "模式": "列表循环", "轮询间隔秒": 0, "实验班可替换": True,
    "标签": "推荐课程", "入口": xk.入口, "重新登录等待秒": 20,
    "自动登录": True, "账号": "auto_login_probe_not_exist", "密码": "definitely_wrong_pw",
    "验证码重试次数": 3,
    "课程": [{"课程号": "000000000001", "课序号": "03", "实验班课序号": None, "名称": ""}],
}

with sync_playwright() as p:
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()
    page.goto(xk.入口, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)

    bot = xk.抢课(cfg)
    bot.page = page

    可用 = xk.取OCR() is not None
    print("OCR 可用:", 可用)

    结果 = bot.自动登录()
    print("自动登录返回:", 结果, "(期望 False：账号是假的)")
    st = bot.页面状态()
    print("仍在登录页:", st.get("hasLoginForm"), "(期望 True)")
    消息 = page.evaluate(xk.JS_登录消息)
    print("页面提示:", 消息.get("msg"))

    msg = 消息.get("msg") or ""
    通过 = (
        可用
        and 结果 is False
        and st.get("hasLoginForm") is True
        and msg            # 服务端确实回了话，说明请求链路通了
    )
    ctx.close()

print("\n自动登录链路:", "通过 ✔" if 通过 else "失败 ✘", "|", msg)
sys.exit(0 if 通过 else 1)
