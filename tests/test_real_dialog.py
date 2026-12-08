# -*- coding: utf-8 -*-
"""
回归用例：用「真实站点导出的实验班弹窗 DOM」验证解析逻辑。

这份 fixture（tests/fixtures/real_dialog.html）是从 xk.scmu.edu.cn 实际页面
导出的弹窗快照，结构是 vxe-table：

  <tr class="vxe-body--row" rowid="...S01">
    <td class="... col--radio">  <span class="vxe-cell--radio">
                                   <span class="vxe-radio--icon vxe-table-icon-radio-unchecked">
    <td>01</td><td>教师</td><td>时间地点</td><td>说明</td><td>满员/25</td>

要点：单选是 span 图标，没有 input[type=radio]；课序号在第 2 格；容量文本带空格。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk
from playwright.sync_api import sync_playwright

FIXTURE = "file:///" + os.path.join(
    ROOT, "tests", "fixtures", "real_dialog.html").replace("\\", "/")

通过 = 失败 = 0


def 断言(条件, 名称, 细节=""):
    global 通过, 失败
    if 条件:
        通过 += 1
        print(f"  PASS  {名称}")
    else:
        失败 += 1
        print(f"  FAIL  {名称}  {细节}")


with sync_playwright() as p:
    ctx = p.chromium.launch(channel="chrome", headless=True)
    page = ctx.new_page()
    page.set_viewport_size({"width": 1400, "height": 900})
    page.goto(FIXTURE, wait_until="load")
    page.wait_for_timeout(300)

    lst = page.evaluate(xk.JS_实验班列表)
    rows = lst.get("rows") or []
    print("识别行数:", len(rows))
    for r in rows:
        print(f"   {r['seq']}  {r['cap']}  有空位={r['hasRoom']}")

    断言(len(rows) == 12, "解析出 12 个实验班行", f"实际 {len(rows)}")
    断言([r["seq"] for r in rows] == [f"{i:02d}" for i in range(1, 13)],
         "课序号列解析正确（01~12）", str([r["seq"] for r in rows]))
    by = {r["seq"]: r for r in rows}
    断言(by.get("05", {}).get("cap") == "24/25" and by["05"]["hasRoom"] is True,
         "05 容量 24/25 且判定为有空位", str(by.get("05")))
    断言(by.get("01", {}).get("hasRoom") is False, "01 满员判定正确", str(by.get("01")))
    断言(by.get("08", {}).get("cap") == "满员/30", "08 容量 满员/30 解析正确", str(by.get("08")))
    断言(by.get("10", {}).get("hasRoom") is True, "10 的 18/25 判定为有空位", str(by.get("10")))

    pick = page.evaluate(xk.JS_勾选实验班, {"labSeq": "05", "allowReplace": False})
    断言(pick.get("state") == "picked" and pick.get("seq") == "05",
         "指定 05 能定位到行并点击单选", str(pick))
    断言(pick.get("clicked") == "vxe-cell--radio",
         "点的是 vxe 的单选单元格（不是 input[type=radio]）", str(pick.get("clicked")))

    # 规则：预设满员 + 不允许替换 -> 仍然选预设（照常提交）
    full = page.evaluate(xk.JS_勾选实验班, {"labSeq": "01", "allowReplace": False})
    断言(full.get("state") == "picked" and full.get("seq") == "01"
         and full.get("full") is True,
         "预设 01 满员且不许替换 -> 仍选 01（full=True）", str(full))

    # 规则：预设满员 + 允许替换 -> 改选有空位的
    rep = page.evaluate(xk.JS_勾选实验班, {"labSeq": "01", "allowReplace": True})
    断言(rep.get("state") == "picked" and rep.get("replaced") is True
         and rep.get("seq") == "05" and rep.get("full") is False,
         "预设 01 满员且允许替换 -> 改选有空位的 05", str(rep))

    # 规则：预设号不存在 -> 退回有空位的，仍然要选一个
    none = page.evaluate(xk.JS_勾选实验班, {"labSeq": "99", "allowReplace": False})
    断言(none.get("state") == "picked" and none.get("seq") == "05",
         "预设 99 不存在 -> 退回有空位的 05", str(none))

    # 勾选状态判断不能把 unchecked 当选中（曾经的 bug）
    图标 = page.evaluate(r"""
    () => {
      const tr = Array.from(document.querySelectorAll('tr.vxe-body--row'))
        .find(t => (t.querySelectorAll('td')[1] || {}).innerText?.trim() === '05');
      const icon = tr && tr.querySelector('.vxe-radio--icon');
      return icon ? icon.className : '';
    }
    """)
    断言("unchecked" in 图标, "静态快照里图标仍是 unchecked（未把 unchecked 误判成选中）", 图标)

    ctx.close()

print("\n" + "=" * 50)
print(f"真实弹窗回归：{通过} 通过 / {失败} 失败")
print("=" * 50)
sys.exit(0 if 失败 == 0 else 1)
