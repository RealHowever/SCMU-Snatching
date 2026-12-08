# -*- coding: utf-8 -*-
"""
用 tests/mock.html 模拟真实选课页面，验证整条自动化链路：
  查询 -> 找教学班 -> 点选择 -> 实验班弹窗 -> 勾选/替换 -> 确定 -> 判定结果 -> 重试
不访问真实站点，纯本地文件。
"""
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk
from playwright.sync_api import sync_playwright

MOCK = "file:///" + os.path.join(ROOT, "tests", "mock.html").replace("\\", "/")
MOCK_SPACED = MOCK + "?spaced=1"

通过 = 0
失败 = 0


def 断言(条件, 名称, 细节=""):
    global 通过, 失败
    if 条件:
        通过 += 1
        print(f"  PASS  {名称}")
    else:
        失败 += 1
        print(f"  FAIL  {名称}  {细节}")


def 新配置(lab="05", 允许替换=True, 课程=None, 标签=""):
    return {
        "结束时间": None,
        "开始时间": None,
        "模式": "列表循环",
        "轮询间隔秒": 0.3,
        "实验班可替换": 允许替换,
        "提交模式": 1,
        "每分钟提交次数": 0,
        "单课程查询间隔秒": 0.5,
        "标签": 标签,
        "入口": MOCK,
        "重新登录等待秒": 30,
        "课程": 课程 or [
            {"课程号": "000000000001", "课序号": "03", "实验班课序号": lab, "名称": "示例课程A"},
            {"课程号": "000000000002", "课序号": "01", "实验班课序号": None, "名称": "示例课程B"},
            {"课程号": "000000000003", "课序号": "04", "实验班课序号": None, "名称": "示例课程C"},
        ],
    }


def 开页(p):
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()
    page.goto(MOCK, wait_until="load")
    return ctx, page


def 重置页(page):
    page.goto(MOCK, wait_until="load")


with sync_playwright() as p:
    ctx, page = 开页(p)

    # ---------------------------------------------------------- 场景 1
    print("\n[场景1] 列表循环：满员失败重试 + 实验班满员自动替换")
    重置页(page)
    cfg = 新配置(lab="05", 允许替换=True)
    bot = xk.抢课(cfg)
    bot.page = page
    bot.跑轮询(cfg["课程"], "列表循环", 0.3, None)
    成, 总 = bot.汇总()

    submits = page.evaluate("() => window.__submits || []")
    net = [s for s in submits if s["cno"] == "000000000001"]
    print("   提交记录:", submits)

    断言(成 == 3, "三门课全部选上", f"实际 {成}/{总}")
    断言(len(net) == 3, "示例课程A尝试 3 次（前 2 次失败）", f"实际 {len(net)} 次")
    断言(net and net[0]["lab"] == "01", "实验班 05 满员 -> 自动替换成 01", f"实际 {net[0]['lab'] if net else None}")
    断言(any(s["cno"] == "000000000002" and s["ok"] for s in submits), "无实验班的课直接提交成功")
    断言(bot.统计["000000000003"]["状态"] == "已选上", "已选上的课被识别并跳过")

    # ---------------------------------------------------------- 场景 2
    print("\n[场景2] 预设实验班满员、不允许替换 -> 仍选预设并提交")
    重置页(page)
    cfg2 = 新配置(lab="05", 允许替换=False)
    bot2 = xk.抢课(cfg2)
    bot2.page = page
    ok, 原因 = bot2.抢一次(cfg2["课程"][0])
    subs2 = page.evaluate("() => window.__submits || []")
    print(f"   提交={subs2} 原因={原因}")
    断言(ok is False, "服务端满员所以这一轮未成功", f"ok={ok}")
    断言(len(subs2) == 1 and subs2[0]["lab"] == "05",
         "照样提交了，且带的是预设实验班 05", str(subs2))
    断言("满" in 原因, "失败原因指向容量已满", f"原因={原因}")

    # ---------------------------------------------------------- 场景 3
    print("\n[场景3] 实验班课序号写错 -> 退回有空位的班，仍然提交")
    重置页(page)
    cfg3 = 新配置(lab="99", 允许替换=False)
    bot3 = xk.抢课(cfg3)
    bot3.page = page
    ok3, 原因3 = bot3.抢一次(cfg3["课程"][0])
    subs3 = page.evaluate("() => window.__submits || []")
    print(f"   提交={subs3} 原因={原因3}")
    断言(len(subs3) == 1 and subs3[0]["lab"] == "01",
         "写错的号不存在 -> 自动选了有空位的 01", str(subs3))

    # ---------------------------------------------------------- 场景 4
    print("\n[场景4] 检查模式：只校验，不提交")
    重置页(page)
    cfg4 = 新配置(lab="05")
    bot4 = xk.抢课(cfg4, 检查模式=True)
    bot4.page = page
    r1 = bot4.检查一次(cfg4["课程"][0])
    r2 = bot4.检查一次(cfg4["课程"][2])
    submit_after = page.evaluate("() => (window.__submits || []).length")
    print("   ", r1)
    print("   ", r2)
    断言(r1.startswith("✔") and "05" in r1, "实验班 05 被正确识别并报容量", r1)
    断言("已选上" in r2, "已选上的课在检查模式里被识别", r2)
    断言(submit_after == 0, "检查模式没有向服务器提交任何选课", f"提交了 {submit_after} 次")

    # ---------------------------------------------------------- 场景 5
    print("\n[场景5] 课程号不存在 -> 给出明确提示而不是死循环")
    重置页(page)
    cfg5 = 新配置(课程=[{"课程号": "999999999999", "课序号": "01",
                       "实验班课序号": None, "名称": "不存在的课"}])
    bot5 = xk.抢课(cfg5)
    bot5.page = page
    ok5, 原因5 = bot5.抢一次(cfg5["课程"][0])
    断言(ok5 is False and ("共 0 条" in 原因5 or "没出现" in 原因5),
         "查询不到时立刻报错", f"原因={原因5}")

    # ---------------------------------------------------------- 场景 6
    print("\n[场景6] 复刻真实页面：两字按钮插空格（查 询 / 选 择 / 确 定），且不是 <button>")
    page.goto(MOCK_SPACED, wait_until="load")
    tag = page.evaluate("() => document.getElementById('q').tagName + '|' + "
                        "document.getElementById('q').textContent")
    print("   查询按钮实际形态:", tag)
    cfg6 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
        {"课程号": "000000000002", "课序号": "01", "实验班课序号": None, "名称": "示例课程B"},
    ])
    bot6 = xk.抢课(cfg6)
    bot6.page = page
    bot6.跑轮询(cfg6["课程"], "列表循环", 0.2, None)
    成6, _ = bot6.汇总()
    submits6 = page.evaluate("() => window.__submits || []")
    断言(" " in tag and not tag.startswith("BUTTON"), "按钮确实是带空格的 div（模拟到位）", tag)
    断言(成6 == 2, "带空格按钮也能全部点通", f"实际 {成6}/2，提交={submits6}")

    # ---------------------------------------------------------- 场景 7
    print("\n[场景7] 没有实验班的课：不应空等弹窗，失败后立刻重试")
    page.goto(MOCK, wait_until="load")
    cfg7 = 新配置(课程=[
        {"课程号": "000000000004", "课序号": "01", "实验班课序号": None, "名称": "示例课程D"},
    ])
    bot7 = xk.抢课(cfg7)
    bot7.page = page
    t_start = time.time()
    bot7.跑轮询(cfg7["课程"], "单曲循环", 0.2, None)
    耗时 = time.time() - t_start
    成7, _ = bot7.汇总()
    submits7 = page.evaluate("() => (window.__submits || []).filter(s => s.cno === '000000000004')")
    print(f"   耗时 {耗时:.1f} 秒，提交 {len(submits7)} 次")
    断言(成7 == 1, "无实验班的课最终抢上", f"实际 {成7}/1")
    断言(len(submits7) == 3, "前 2 次失败、第 3 次成功", f"提交 {len(submits7)} 次")
    # 每轮若有 8 秒空等，3 次尝试至少要 24 秒
    断言(耗时 < 12, "没有空等弹窗（3 轮 < 12 秒）", f"实际 {耗时:.1f} 秒")

    # ---------------------------------------------------------- 场景 8
    print("\n[场景8] 有实验班，但表格数据延迟 1.2 秒才渲染 -> 不能误判成确认框")
    page.goto(MOCK + "?slowlab=1", wait_until="load")
    cfg8 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
    ])
    bot8 = xk.抢课(cfg8)
    bot8.page = page
    bot8.跑轮询(cfg8["课程"], "单曲循环", 0.2, None)
    成8, _ = bot8.汇总()
    submits8 = page.evaluate("() => (window.__submits || []).filter(s => s.cno === '000000000001')")
    print(f"   提交记录={submits8}")
    断言(成8 == 1, "延迟渲染时仍然抢到了", f"状态={bot8.统计['000000000001']['状态']}")
    断言(len(submits8) >= 1 and all(s["lab"] for s in submits8),
         "每次提交都带了实验班（没有被当成确认框空交）", str(submits8))

    # ---------------------------------------------------------- 场景 9
    print("\n[场景9] 所有实验班全满 -> 仍然按预设提交，不能空转")
    page.goto(MOCK + "?allfull=1", wait_until="load")
    cfg9 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
    ])
    bot9 = xk.抢课(cfg9)
    bot9.page = page
    结果9 = []
    for _ in range(2):
        结果9.append(bot9.抢一次(cfg9["课程"][0]))
    subs9 = page.evaluate("() => (window.__submits || []).filter(s => s.cno === '000000000001')")
    print(f"   结果={结果9} 提交={subs9}")
    断言(all(s["lab"] == "05" for s in subs9) and len(subs9) == 2,
         "全满时每轮都提交，且选的是预设 05", str(subs9))
    断言(all(not s["ok"] for s in subs9), "服务端按容量拒绝（模拟真实满员）", str(subs9))

    # ---------------------------------------------------------- 场景 10
    print("\n[场景10] 站点新手引导层（1/3，带「跳过」）")
    page.goto(MOCK + "?guide=1", wait_until="load")
    bot10 = xk.抢课(新配置())
    bot10.page = page
    检查 = ("() => { const g = document.getElementById('guideBox');"
            " return !!g && g.getBoundingClientRect().height > 0; }")
    引导在 = page.evaluate(检查)
    bot10.关公告()
    page.wait_for_timeout(250)
    清理后 = page.evaluate(检查)
    print(f"   引导可见 前={引导在} 后={清理后}")
    断言(引导在 and not 清理后, "引导层被「跳过」关掉", f"前={引导在} 后={清理后}")

    # ---------------------------------------------------------- 场景 14
    print("\n[场景14] 提交模式2：教学班满员 -> 不提交")
    page.goto(MOCK, wait_until="load")
    cfg14 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
    ])
    cfg14["提交模式"] = 2
    bot14 = xk.抢课(cfg14)
    bot14.page = page
    ok14, 原因14 = bot14.抢一次(cfg14["课程"][0])
    提交14 = page.evaluate("() => (window.__submits || []).length")
    print(f"   结果={ok14} 原因={原因14} 提交次数={提交14}")
    断言(ok14 is False and "教学班已满" in 原因14, "识别到教学班满员", 原因14)
    断言(提交14 == 0, "一次都没提交（省请求）", f"{提交14} 次")

    # ---------------------------------------------------------- 场景 15
    print("\n[场景15] 提交模式2：教学班有位但实验班全满 -> 不提交")
    page.goto(MOCK + "?allfull=1", wait_until="load")
    cfg15 = 新配置(lab="01", 允许替换=True, 课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    cfg15["提交模式"] = 2
    bot15 = xk.抢课(cfg15)
    bot15.page = page
    ok15, 原因15 = bot15.抢一次(cfg15["课程"][0])
    提交15 = page.evaluate("() => (window.__submits || []).length")
    print(f"   结果={ok15} 原因={原因15} 提交次数={提交15}")
    断言(ok15 is False and "实验班全部满员" in 原因15, "识别到实验班全满", 原因15)
    断言(提交15 == 0, "一次都没提交（省请求）", f"{提交15} 次")

    # ---------------------------------------------------------- 场景 16
    print("\n[场景16] 同样条件切回模式1 -> 照常提交")
    page.goto(MOCK + "?allfull=1", wait_until="load")
    cfg16 = 新配置(lab="01", 允许替换=True, 课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    cfg16["提交模式"] = 1
    bot16 = xk.抢课(cfg16)
    bot16.page = page
    ok16, 原因16 = bot16.抢一次(cfg16["课程"][0])
    提交16 = page.evaluate("() => (window.__submits || []).length")
    print(f"   结果={ok16} 原因={原因16} 提交次数={提交16}")
    断言(提交16 == 1, "模式1 仍然提交（满员也试）", f"{提交16} 次")

    # ---------------------------------------------------------- 场景 17
    print("\n[场景17] 模式2 但教学班有位、实验班有位 -> 正常提交成功")
    page.goto(MOCK, wait_until="load")
    cfg17 = 新配置(lab="01", 允许替换=True, 课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    cfg17["提交模式"] = 2
    bot17 = xk.抢课(cfg17)
    bot17.page = page
    ok17, 原因17 = bot17.抢一次(cfg17["课程"][0])
    提交17 = page.evaluate("() => (window.__submits || []).length")
    print(f"   结果={ok17} 原因={原因17} 提交次数={提交17}")
    断言(ok17 is True and 提交17 == 1, "该提交的时候照常提交", f"ok={ok17} 提交={提交17}")

    # ---------------------------------------------------------- 场景 18
    print("\n[场景18] 查询要 900ms 才回来时，连续两次查询都不该卡超时")
    page.goto(MOCK + "?slowquery=1", wait_until="load")
    cfg18 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
        {"课程号": "000000000004", "课序号": "01", "实验班课序号": None, "名称": "示例课程D"},
    ])
    bot18 = xk.抢课(cfg18)
    bot18.page = page
    t0 = time.time()
    ok1, r1 = bot18.查询课程("000000000001")
    ok2, r2 = bot18.查询课程("000000000004")
    耗时18 = time.time() - t0
    print(f"   第1次 {ok1}（{r1[:30]}） 第2次 {ok2}（{r2[:30]}） 共 {耗时18:.1f}s")
    断言(ok1 and ok2, "两次查询都成功", f"{r1} / {r2}")
    断言(耗时18 < 5, "没有 12 秒超时空等", f"{耗时18:.1f}s")

    # ---------------------------------------------------------- 场景 22
    print("\n[场景22] 重登后弹公告遮罩 -> 立刻清掉，不拖慢查询")
    page.goto(MOCK + "?overlay=1", wait_until="load")
    page.wait_for_timeout(700)          # 等遮罩真的弹出来
    遮罩初 = page.evaluate("() => document.getElementById('vmodal').style.display")
    cfg22 = 新配置(课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    bot22 = xk.抢课(cfg22)
    bot22.page = page
    t0 = time.time()
    ok22, 原因22 = bot22.抢一次(cfg22["课程"][0])
    用时22 = time.time() - t0
    遮罩后 = page.evaluate("() => document.getElementById('vmodal').style.display")
    print(f"   遮罩 前={遮罩初} 后={遮罩后} 结果={ok22} 用时={用时22:.1f}s 原因={原因22}")
    断言(遮罩初 == "block", "遮罩确实是弹出来的", 遮罩初)
    断言(遮罩后 == "none", "遮罩已被关掉", 遮罩后)
    断言(ok22 is True, "清障后照常走完选课", str(原因22))
    断言(用时22 < 4, "没被遮罩拖成超时", f"{用时22:.1f}s")

    # ---------------------------------------------------------- 场景 23
    print("\n[场景23] 遮罩反复出现 + 查询失效 -> 重载后自动清障，不会卡死在登录")
    page.goto(MOCK + "?overlay=1&deadquery=1", wait_until="load")
    page.wait_for_timeout(700)
    cfg23 = 新配置(课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    bot23 = xk.抢课(cfg23)
    bot23.page = page
    ok23, 原因23 = bot23.抢一次(cfg23["课程"][0])
    page.wait_for_timeout(600)          # 重载后遮罩会再弹一次
    遮罩23 = page.evaluate("() => document.getElementById('vmodal').style.display")
    print(f"   结果={ok23} 重载后遮罩={遮罩23} 原因={原因23[:40]}")
    断言(ok23 is False and "已重载页面" in 原因23, "失败后整页重载", str(原因23))
    断言(遮罩23 in ("none", ""), "重载后的遮罩也被清掉了", str(遮罩23))

    # ---------------------------------------------------------- 场景 24
    print("\n[场景24] 课序号写错 -> 不重载页面，直接列出该课实际的课序号")
    page.goto(MOCK, wait_until="load")
    cfg24 = 新配置(lab=None, 课程=[
        {"课程号": "000000000006", "课序号": "09", "实验班课序号": None, "名称": "示例课程F"},
    ])
    bot24 = xk.抢课(cfg24)
    bot24.page = page
    导航24 = []
    page.on("framenavigated", lambda f: 导航24.append(f.url))
    ok24, 原因24 = bot24.抢一次(cfg24["课程"][0])
    page.wait_for_timeout(300)
    print(f"   结果={ok24} 原因={原因24[:70]} 导航={len(导航24)}")
    断言(ok24 is False and "该课现有课序号" in 原因24, "给出了可用的课序号", str(原因24))
    断言(len(导航24) == 0, "没有整页重载（配置问题不该重载）", f"{len(导航24)} 次")

    # ---------------------------------------------------------- 场景 25
    print("\n[场景25] 开始时间没到 -> 只挂机，不发请求")
    cfg25 = 新配置(课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    bot25 = xk.抢课(cfg25)
    bot25.page = page
    开始 = __import__("datetime").datetime.now() + __import__("datetime").timedelta(seconds=1.5)
    t0 = time.time()
    bot25.等开始时间(开始)
    等到 = time.time() - t0
    print(f"   等待 {等到:.2f}s")
    断言(1.2 <= 等到 <= 3.0, "精确等到开始时间", f"{等到:.2f}s")

    t0 = time.time()
    bot25.等开始时间(None)
    bot25.等开始时间(__import__("datetime").datetime.now() - __import__("datetime").timedelta(seconds=5))
    断言(time.time() - t0 < 0.2, "没配开始时间/已过时间 -> 立刻开始", f"{time.time() - t0:.2f}s")

    # ---------------------------------------------------------- 场景 26
    print("\n[场景26] 单课程模式：每轮之间多等 0.5 秒")
    cfg26 = 新配置(课程=[
        {"课程号": "000000000001", "课序号": "01", "实验班课序号": None, "名称": "示例课程A"},
    ])
    cfg26["单课程查询间隔秒"] = 0.5
    bot26 = xk.抢课(cfg26)
    bot26.page = page
    轮数 = {"n": 0}

    def 假抢一次(c):
        轮数["n"] += 1
        return False, "教学班已满（满员/60），模式2 跳过不提交"

    bot26.抢一次 = 假抢一次
    结束26 = __import__("datetime").datetime.now() + __import__("datetime").timedelta(seconds=2.0)
    t0 = time.time()
    bot26.跑轮询(cfg26["课程"], "列表循环", 0, 结束26)
    用时26 = time.time() - t0
    print(f"   2 秒内跑了 {轮数['n']} 轮，用时 {用时26:.1f}s")
    断言(2 <= 轮数["n"] <= 6, "0.5 秒间隔生效（不会疯狂空转）", f"{轮数['n']} 轮")

    # ---------------------------------------------------------- 场景 27
    print("\n[场景27] 标签是「推荐课程」时不再点一次")
    page.goto(MOCK, wait_until="load")
    cfg27 = 新配置(标签="推荐课程", 课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    bot27 = xk.抢课(cfg27)
    bot27.page = page
    调用 = []
    原evaluate = page.evaluate
    page.evaluate = lambda *a, **k: (调用.append((a, k)), 原evaluate(*a, **k))[1]
    bot27.切标签()
    page.evaluate = 原evaluate
    切过 = any("推荐课程" in str(x) for x in 调用)
    print(f"   evaluate 调用次数={len(调用)}，是否点了标签={切过}")
    断言(not 切过, "没有再去点「推荐课程」", f"{len(调用)} 次调用")

    cfg27b = 新配置(标签="方案内课程", 课程=[
        {"课程号": "000000000005", "课序号": "01", "实验班课序号": "01", "名称": "示例课程E"},
    ])
    bot27b = xk.抢课(cfg27b)
    bot27b.page = page
    调用2 = []
    page.evaluate = lambda *a, **k: (调用2.append((a, k)), 原evaluate(*a, **k))[1]
    bot27b.切标签()
    page.evaluate = 原evaluate
    print(f"   方案内课程：调用={len(调用2)} 参数={str(调用2)[:80]}")
    断言(any("方案内课程" in str(x) for x in 调用2), "别的标签仍会去切", f"{len(调用2)} 次调用")

    # ---------------------------------------------------------- 场景 19
    print("\n[场景19] 查询彻底失效 -> 整页重载后再来（不退出、不跳过）")
    page.goto(MOCK + "?deadquery=1", wait_until="load")
    cfg19 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "01", "实验班课序号": "05", "名称": "示例课程A"},
    ])
    bot19 = xk.抢课(cfg19)
    bot19.page = page
    跳转数 = []
    page.on("framenavigated", lambda f: 跳转数.append(f.url))
    ok19, 原因19 = bot19.抢一次(cfg19["课程"][0])
    page.wait_for_timeout(500)
    print(f"   结果={ok19} 原因={原因19} 导航次数={len(跳转数)}")
    断言(ok19 is False and "已重载页面" in 原因19, "失败原因标注已重载", str(原因19))
    断言(len(跳转数) >= 1, "确实重新打开了页面", f"{len(跳转数)} 次导航")

    # ---------------------------------------------------------- 场景 20
    print("\n[场景20] 掉登录后按 1.5 秒节奏自动重登，成功即返回")
    page.goto(MOCK, wait_until="load")
    cfg20 = 新配置(课程=[
        {"课程号": "000000000001", "课序号": "01", "实验班课序号": None, "名称": "示例课程A"},
    ])
    cfg20["账号"] = "demo"
    cfg20["密码"] = "demo"
    bot20 = xk.抢课(cfg20)
    bot20.page = page
    bot20.页面状态 = lambda: {"loggedIn": False, "hasLoginForm": True, "url": "mock"}
    时刻 = []

    def 假登录():
        时刻.append(time.time())
        if len(时刻) < 3:
            return False, "captcha", "验证码不对"
        return True, "ok", "验证码 ok"

    bot20.登录一次 = 假登录
    t0 = time.time()
    ok20 = bot20.确保登录(秒=20)
    实际 = time.time() - t0
    print(f"   结果={ok20} 尝试={len(时刻)} 用时={实际:.1f}s")
    断言(ok20 is True and len(时刻) == 3, "第 3 次重登成功", f"{len(时刻)} 次")
    断言(实际 >= 2.8, "两次失败各等了约 1.5 秒", f"{实际:.1f}s")

    # ---------------------------------------------------------- 场景 21
    print("\n[场景21] 账号被拒（fatal）-> 立即转人工，不反复试锁")
    bot21 = xk.抢课(cfg20)
    bot21.page = page
    bot21.页面状态 = lambda: {"loggedIn": False, "hasLoginForm": True, "url": "mock"}
    次数 = []

    def 拒登录():
        次数.append(1)
        return False, "fatal", "用户名或密码错误"

    bot21.登录一次 = 拒登录
    bot21.等到登录页跳转 = lambda *a, **k: False
    t0 = time.time()
    ok21 = bot21.确保登录(秒=30)
    耗时21 = time.time() - t0
    print(f"   结果={ok21} 尝试={len(次数)} 用时={耗时21:.1f}s")
    断言(ok21 is False and len(次数) == 1, "只试 1 次就停手", f"{len(次数)} 次")
    断言(耗时21 < 3, "没有空转重试", f"{耗时21:.1f}s")

    # ---------------------------------------------------------- 场景 12
    print("\n[场景12] 限速器：任意窗口内超过 N 次就等")
    lim = xk.限速器(2, 窗口秒=1.0)
    t0 = time.time()
    lim.等待()
    lim.等待()
    前两次 = time.time() - t0
    lim.等待()                      # 第 3 次必须等到窗口滑动
    第三次等 = time.time() - t0
    print(f"   前 2 次耗时 {前两次:.2f}s，第 3 次后累计 {第三次等:.2f}s")
    断言(前两次 < 0.3, "配额内不等待", f"{前两次:.2f}s")
    断言(第三次等 >= 0.9, "第 3 次被限速等了约 1 秒", f"{第三次等:.2f}s")
    断言(lim.总提交 == 3, "提交计数正确", str(lim.总提交))

    不限 = xk.限速器(0, 窗口秒=1.0)
    t0 = time.time()
    for _ in range(5):
        不限.等待()
    断言(time.time() - t0 < 0.2, "上限 0 = 不限速", f"{time.time() - t0:.2f}s")

    # ---------------------------------------------------------- 场景 13
    print("\n[场景13] 限速接入真实提交：第 2 次提交会被压住")
    page.goto(MOCK, wait_until="load")
    cfg13 = 新配置(lab="05", 允许替换=True, 课程=[
        {"课程号": "000000000001", "课序号": "03", "实验班课序号": "05", "名称": "示例课程A"},
    ])
    cfg13["每分钟提交次数"] = 1
    cfg13["限速窗口秒"] = 1
    bot13 = xk.抢课(cfg13)
    bot13.page = page
    t0 = time.time()
    bot13.抢一次(cfg13["课程"][0])
    第一次 = time.time() - t0
    t0 = time.time()
    bot13.抢一次(cfg13["课程"][0])
    第二次 = time.time() - t0
    print(f"   第一次 {第一次:.2f}s，第二次 {第二次:.2f}s，限速累计等 {bot13.限速.总等待:.2f}s")
    断言(bot13.限速.总提交 == 2, "两次都真的提交了", str(bot13.限速.总提交))
    # 窗口 1 秒、上限 1 次：第二次提交时第一次才过去 ~0.4 秒，所以只需补足剩余时间
    断言(bot13.限速.总等待 >= 0.3, "第二次因限速被压住了一段时间", f"{bot13.限速.总等待:.2f}s")
    断言(第二次 > 第一次, "第二次明显更慢（被限速）", f"{第一次:.2f}s vs {第二次:.2f}s")

    # ---------------------------------------------------------- 场景 11
    print("\n[场景11] 关掉 Chrome「保存密码」气泡的偏好设置")
    tmp = os.path.join("tests", "_prefs_probe")
    shutil.rmtree(tmp, ignore_errors=True)
    旧目录 = xk.配置目录
    xk.配置目录 = tmp
    try:
        ok_pref = xk.关闭浏览器密码弹窗()
        path = os.path.join(tmp, "Default", "Preferences")
        data = json.load(open(path, encoding="utf-8"))
        prof = data.get("profile") or {}
        断言(ok_pref and data.get("credentials_enable_service") is False
             and prof.get("password_manager_enabled") is False
             and prof.get("password_manager_leak_detection") is False,
             "偏好已写入：不启用密码服务、不弹保存气泡",
             str({"credentials_enable_service": data.get("credentials_enable_service"),
                  "profile": prof}))
    finally:
        xk.配置目录 = 旧目录
        shutil.rmtree(tmp, ignore_errors=True)

    ctx.close()

print("\n" + "=" * 50)
print(f"测试结果：{通过} 通过 / {失败} 失败")
print("=" * 50)
sys.exit(0 if 失败 == 0 else 1)
