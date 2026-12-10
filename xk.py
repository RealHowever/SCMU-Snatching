# -*- coding: utf-8 -*-
"""
选课平台抢课脚本（Playwright + Python）
================================================

用法：

    python xk.py

启动后自动打开选课平台，config.json 里填了账号密码就自动登录
（验证码用 ddddocr 识别），没填就等你手工登录。
进入选课页后，按 config.json 的课程清单反复执行
「查询 -> 选教学班 -> 选实验班 -> 确定」，直到全部选上或到达结束时间。

常用命令：
    python xk.py              正式抢课
    python xk.py --检查        只校验课程号/课序号/实验班，不提交
    python xk.py --探活        只探测站点/账号是否可用，不提交
    python xk.py --间隔 1      临时覆盖轮询间隔

依赖：pip install -r requirements.txt
"""

import argparse
import base64
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:
    print("=" * 72)
    print(" 缺少依赖 playwright")
    print(f" 当前解释器：{sys.executable}")
    print()
    print(" 安装依赖：")
    print(f'   "{sys.executable}" -m pip install -r requirements.txt')
    print()
    print(" 多个 Python 时，用已安装依赖的解释器运行。")
    print(" 例如：python xk.py")
    print("=" * 72)
    sys.exit(1)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ------------------------------------------------------------------ 常量
版本 = "1.6.1"
入口 = "https://xk.scmu.edu.cn/xk/profile/xk/index.html"
站点 = "https://xk.scmu.edu.cn"
接口 = 站点 + "/xk/plugins/eaxsxk"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
配置文件名 = "config.json"
配置目录 = "browser-profile"
日志文件 = "抢课日志.txt"
调试目录 = "调试截图"

默认配置 = {#请先阅读config.example.json学习示例
    "开始时间": "",
    "结束时间": "", 
    "模式": "列表循环",
    "轮询间隔秒": 0,
    "实验班可替换": True,
    "标签": "推荐课程",
    "入口": 入口,
    "重新登录等待秒": 1800,
    "自动登录": True,
    "账号": "",
    "密码": "",
    "验证码重试次数": 5,
    "登录重试间隔秒": 1.5,
    "登录失败重载阈值": 10,
    "每分钟提交次数": 10,
    "限速窗口秒": 60,
    "提交模式": 2,
    "单课程查询间隔秒": 0.5,
    "课程": [
        {"课程号": "000000000001", "课序号": "01", "实验班课序号": "01"},
        {"课程号": "000000000002", "课序号": "01"},
    ],
}


# ------------------------------------------------------------------ 输出
声明 = "Designed By RealHowever(blog.renur.icu)"
声明颜色 = "\033[38;2;1;133;116m"      # #018574
颜色重置 = "\033[0m"
_收尾已打 = False


def 启用终端颜色():
    """Windows 老控制台默认不解析 ANSI，手动打开 VT 处理（不引入额外依赖）。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass


def 打印声明(收尾=False):
    """在控制台（带 #018574 颜色）和日志文件（纯文本）各输一行制作者声明。"""
    global _收尾已打
    if 收尾 and _收尾已打:
        return
    if 收尾:
        _收尾已打 = True
    用颜色 = not os.environ.get("NO_COLOR")
    try:
        print((f"{声明颜色}{声明}{颜色重置}" if 用颜色 else 声明), flush=True)
    except Exception:
        pass
    try:
        with open(日志文件, "a", encoding="utf-8-sig") as f:
            f.write(声明 + "\n")
    except Exception:
        pass


def 日志(msg, 级别=""):
    t = datetime.now().strftime("%H:%M:%S")
    line = f"[{t}] {级别}{msg}"
    print(line, flush=True)
    try:
        with open(日志文件, "a", encoding="utf-8-sig") as f:
            f.write(line + "\n")
    except Exception:
        pass


def 等待(秒):
    time.sleep(秒)


# ------------------------------------------------------------------ 页面探针 JS
# 全部用「文本 + 表格行」定位，不依赖具体组件类名，页面改版时更耐受。
JS_状态 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const inputs = Array.from(document.querySelectorAll('input'));
  const hasLoginForm = inputs.some(i => /验证码/.test(i.placeholder || ''))
                       || !!document.querySelector('#vcodeImg');
  const hasSearch = inputs.some(i => /课程号|课程名|上课教师|关键词/.test(i.placeholder || ''));
  const bodyText = norm(document.body).slice(0, 6000);
  return {
    url: location.href,
    hasLoginForm: hasLoginForm,
    hasSearch: hasSearch,
    hasTabs: /推荐课程|方案内课程|已选课程/.test(bodyText),
    loggedIn: !hasLoginForm && (hasSearch || /推荐课程|已选课程|我的课表/.test(bodyText)),
    bodyText: bodyText.slice(0, 1500),
  };
}
"""

# 在结果列表里找「课序号」对应的教学班行；只探测，不点击
# 同时读出「已选中/课容量」，供「提交模式2」判断教学班是否已满
JS_探测行 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const want = parseInt(String(a.seq).replace(/^0+(?=\d)/, ''), 10);
  const rows = Array.from(document.querySelectorAll('tr'));
  for (const tr of rows) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
    if (!m || parseInt(m[1], 10) !== want) continue;

    // 容量列：形如「满员/60」「24/25」
    let capTxt = '';
    for (const c of cells) {
      const t = norm(c);
      if (/^(满员|\d+)\s*\/\s*\d+$/.test(t)) { capTxt = t; break; }
    }
    const cm = capTxt.match(/(\d+)\s*\/\s*(\d+)/);
    const hasRoom = capTxt ? (/满员/.test(capTxt) ? false
                            : (cm ? parseInt(cm[1], 10) < parseInt(cm[2], 10) : true))
                           : true;

    const btns = Array.from(tr.querySelectorAll('button, a, span, div'));
    const info = {cap: capTxt || '未知', hasRoom: hasRoom, row: norm(tr).slice(0, 200)};
    if (btns.some(e => tight(e) === '退选')) return Object.assign({state: 'already'}, info);
    if (btns.some(e => tight(e) === '选择')) return Object.assign({state: 'found'}, info);
    return Object.assign({state: 'nobtn'}, info);
  }
  return {state: 'notfound'};
}
"""

# 点该教学班的「选择」（取面积最小的命中元素，避免点到外层容器）
JS_点选择 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const want = parseInt(String(a.seq).replace(/^0+(?=\d)/, ''), 10);
  const rows = Array.from(document.querySelectorAll('tr'));
  for (const tr of rows) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
    if (!m || parseInt(m[1], 10) !== want) continue;
    const btns = Array.from(tr.querySelectorAll('button, a, span, div'));
    if (btns.some(e => tight(e) === '退选')) return {state: 'already'};
    const hits = btns.filter(e => tight(e) === '选择');
    if (!hits.length) return {state: 'nobtn'};
    hits.sort((x, y) => {
      const rx = x.getBoundingClientRect(), ry = y.getBoundingClientRect();
      return rx.width * rx.height - ry.width * ry.height;
    });
    hits[0].scrollIntoView({block: 'center'});
    hits[0].click();
    return {state: 'clicked', tag: hits[0].tagName};
  }
  return {state: 'notfound'};
}
"""

# 是否弹出了「选实验班 / 选课确认」弹窗
JS_弹窗 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const dlgs = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .filter(d => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(d)));
  if (!dlgs.length) return {state: 'none'};
  const d = dlgs[0];
  const title = norm(d.querySelector('.el-dialog__title') || d).slice(0, 80);
  return {state: 'open', title: title};
}
"""

# 列出弹窗里的教学班（实验班）行，不点击
JS_实验班列表 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const dlgs = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .filter(d => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(d)));
  if (!dlgs.length) return {state: 'none', rows: []};
  const rows = Array.from(dlgs[0].querySelectorAll('tr'))
    .filter(tr => tr.querySelectorAll('td').length >= 3)
    .map(tr => {
      const cells = Array.from(tr.querySelectorAll('td'));
      const seq = norm(cells[1]);
      if (!/^\d{1,3}$/.test(seq)) return null;
      let capTxt = '';
      for (const c of cells) {
        const t = norm(c);
        if (/^(满员|\d+)\s*\/\s*\d+$/.test(t)) { capTxt = t; break; }
      }
      const m = capTxt.match(/(\d+)\s*\/\s*(\d+)/);
      const full = /满员/.test(capTxt);
      const hasRoom = capTxt ? (m ? parseInt(m[1], 10) < parseInt(m[2], 10) : !full) : true;
      return {seq: seq, cap: capTxt || '未知', hasRoom: hasRoom};
    })
    .filter(Boolean);
  return {state: 'open', rows: rows};
}
"""

# 勾选某个实验班行并点确定
JS_勾选实验班 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const dlgs = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .filter(d => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(d)));
  if (!dlgs.length) return {state: 'none'};
  const d = dlgs[0];

  const rows = Array.from(d.querySelectorAll('tr'))
    .filter(tr => tr.querySelectorAll('td').length >= 3)
    .map(tr => {
      const cells = Array.from(tr.querySelectorAll('td'));
      const seq = norm(cells[1]);
      if (!/^\d{1,3}$/.test(seq)) return null;
      let capTxt = '';
      for (const c of cells) {
        const t = norm(c);
        if (/^(满员|\d+)\s*\/\s*\d+$/.test(t)) { capTxt = t; break; }
      }
      const m = capTxt.match(/(\d+)\s*\/\s*(\d+)/);
      const full = /满员/.test(capTxt);
      const hasRoom = capTxt ? (m ? parseInt(m[1], 10) < parseInt(m[2], 10) : !full) : true;
      return {tr: tr, seq: seq, hasRoom: hasRoom};
    })
    .filter(Boolean);

  if (!rows.length) return {state: 'norows'};

  // 选题规则（无论满不满都要选一个，绝不空着走）：
  //   1) 预设实验班有空位 -> 选预设
  //   2) 预设满了、别的班有空位 -> 改选那个（allowReplace 控制）
  //   3) 全满了 -> 仍选预设（照常提交，碰运气+守位）
  const want = a.labSeq ? parseInt(String(a.labSeq).replace(/^0+(?=\d)/, ''), 10) : null;
  const withRoom = rows.filter(r => r.hasRoom);
  const preset = want !== null ? (rows.find(r => parseInt(r.seq, 10) === want) || null) : null;
  let pick = null, replaced = false;
  if (preset) {
    if (preset.hasRoom || !a.allowReplace || !withRoom.length) {
      pick = preset;
    } else {
      pick = withRoom[0];
      replaced = true;
    }
  } else {
    // 预设号在弹窗里不存在（或没配）：优先有空位的，否则第一行
    pick = withRoom[0] || rows[0];
    replaced = true;
  }
  if (!pick) return {state: 'norows'};

  // 单选控件：vxe-table 用的是 span 图标（根本没有 input[type=radio]），
  // Element 才是 label/input —— 两种都覆盖。
  const pickRadio = (tr) => {
    // 注意：不能用 /checked/ 判断，"vxe-table-icon-radio-unchecked" 里也含 checked
    const isChecked = (cls) => /checked/.test(cls || '') && !/unchecked/.test(cls || '');
    const cands = [
      tr.querySelector('.vxe-cell--radio'),
      tr.querySelector('.vxe-radio--icon'),
      tr.querySelector('td.col--radio'),
      tr.querySelector('.vxe-cell--checkbox'),
      tr.querySelector('.el-radio'),
      tr.querySelector('.el-radio__original'),
      tr.querySelector('input[type=radio]'),
      tr.querySelector('.el-radio__input'),
      tr.querySelector('td'),
    ].filter(Boolean);
    if (!cands.length) return {ok: false};
    const el = cands[0];
    el.click();
    let icon = tr.querySelector('.vxe-radio--icon');
    let checked = icon ? isChecked(icon.className) : null;
    if (checked === false) {
      const td = tr.querySelector('td');
      if (td) td.click();
      icon = tr.querySelector('.vxe-radio--icon');
      checked = icon ? isChecked(icon.className) : null;
    }
    return {ok: true, checked: checked, clicked: String(el.className).slice(0, 50)};
  };

  const r = pickRadio(pick.tr);
  if (!r.ok) return {state: 'noradio', seq: pick.seq};
  return {state: 'picked', seq: pick.seq, replaced: replaced,
          full: !pick.hasRoom, checked: r.checked, clicked: r.clicked};
}
"""

# 一次拿到：弹窗里的实验班行 + 有没有「课序号」表头。
# 有表头但还没行 = 数据还在路上（vxe 异步渲染），不能当成「没有实验班」。
JS_弹窗实验班 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const d = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .find(x => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(x)));
  if (!d) return {dialog: false, hasHeader: false, rows: []};
  const txt = norm(d);
  const hasHeader = /课序号/.test(txt);
  const rows = Array.from(d.querySelectorAll('tr'))
    .filter(tr => tr.querySelectorAll('td').length >= 3)
    .map(tr => {
      const cells = Array.from(tr.querySelectorAll('td'));
      const seq = norm(cells[1]);
      if (!/^\d{1,3}$/.test(seq)) return null;
      let capTxt = '';
      for (const c of cells) {
        const t = norm(c);
        if (/^(满员|\d+)\s*\/\s*\d+$/.test(t)) { capTxt = t; break; }
      }
      const m = capTxt.match(/(\d+)\s*\/\s*(\d+)/);
      const full = /满员/.test(capTxt);
      const hasRoom = capTxt ? (m ? parseInt(m[1], 10) < parseInt(m[2], 10) : !full) : true;
      return {seq: seq, cap: capTxt || '未知', hasRoom: hasRoom};
    })
    .filter(Boolean);
  return {dialog: true, hasHeader: hasHeader, rows: rows};
}
"""

# 把弹窗里的表格（vxe-table 虚拟滚动）往下滚一屏，用来找还没渲染出来的实验班行
JS_滚动弹窗表格 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const d = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .find(x => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(x.innerText || ''));
  if (!d) return {scrolled: false, why: 'no-dialog'};
  const sc = d.querySelector('.vxe-table--body-wrapper')
          || d.querySelector('.vxe-grid--table-container')
          || d.querySelector('.vxe-table--body');
  if (!sc) return {scrolled: false, why: 'no-scroller'};
  const before = sc.scrollTop;
  sc.scrollTop = before + Math.max(60, Math.round(sc.clientHeight * 0.85));
  return {scrolled: sc.scrollTop !== before, top: sc.scrollTop,
          max: sc.scrollHeight - sc.clientHeight};
}
"""

# 把主列表（同样 vxe-table 虚拟滚动）往下滚一屏，用来找还没渲染的教学班行
JS_滚动主列表 = r"""
() => {
  const cands = Array.from(document.querySelectorAll('.vxe-table--body-wrapper, .el-table__body-wrapper, .vxe-grid--table-container'));
  const vis = cands.filter(el => {
    const r = el.getBoundingClientRect();
    return r.width > 100 && r.height > 60;
  });
  const sc = vis[vis.length - 1];
  if (!sc) return {scrolled: false, why: 'no-scroller'};
  const before = sc.scrollTop;
  sc.scrollTop = before + Math.max(60, Math.round(sc.clientHeight * 0.85));
  return {scrolled: sc.scrollTop !== before, top: sc.scrollTop,
          max: sc.scrollHeight - sc.clientHeight};
}
"""

# 登录页的提示（验证码错 / 账号密码错 / 不在名单 等）
JS_登录消息 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const msgs = [];
  for (const e of document.querySelectorAll('.el-message, .el-form-item__error, .el-notification')) {
    const t = norm(e);
    if (t) msgs.push(t);
  }
  const hasForm = !!document.querySelector('#vcodeImg')
    || Array.from(document.querySelectorAll('input')).some(i => /验证码/.test(i.placeholder || ''));
  return {msg: msgs.join(' | ').slice(0, 200), hasForm: hasForm};
}
"""

# 一次调用同时返回：有没有弹窗 / 有没有新提示 / 目标行状态。
# 分开调 3 次 evaluate 会让页面主线程反复被打断，重渲染时看起来就是「卡一下」。
JS_轮询状态 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const dlg = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"]'))
    .filter(vis)
    .find(x => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(x)));
  const fresh = [];
  for (const e of Array.from(document.querySelectorAll('.el-message, .el-notification'))) {
    if (!e.__seen) fresh.push(norm(e));
  }
  const want = parseInt(String(a.seq).replace(/^0+(?=\d)/, ''), 10);
  let rowState = 'none';
  for (const tr of Array.from(document.querySelectorAll('tr'))) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
    if (!m || parseInt(m[1], 10) !== want) continue;
    const btns = Array.from(tr.querySelectorAll('button, a, span'));
    if (btns.some(e => norm(e) === '退选')) { rowState = 'tui'; break; }
    if (btns.some(e => norm(e) === '选择')) { rowState = 'select'; break; }
  }
  return {dialog: !!dlg, toast: fresh.join(' | ').slice(0, 200), row: rowState};
}
"""

# 页面顶部的倒计时：距离选课开始 / 结束还剩 X天X时X分X秒
JS_页面倒计时 = r"""
() => {
  const txt = (document.body.textContent || '').replace(/\s+/g, ' ');
  const 解析 = (m) => {
    if (!m) return null;
    return parseInt(m[1], 10) * 86400 + parseInt(m[2], 10) * 3600
         + parseInt(m[3], 10) * 60 + parseInt(m[4], 10);
  };
  let m = txt.match(/距离选课开始还剩\s*(\d+)\s*天\s*(\d+)\s*时\s*(\d+)\s*分\s*(\d+)\s*秒/);
  if (m) return {kind: 'start', secs: 解析(m), text: m[0]};
  m = txt.match(/距离选课结束还剩\s*(\d+)\s*天\s*(\d+)\s*时\s*(\d+)\s*分\s*(\d+)\s*秒/);
  if (m) return {kind: 'end', secs: 解析(m), text: m[0]};
  return {kind: 'none'};
}
"""

# 「操作失败：当前时间不在轮次开放时间范围内」这种拦截框
JS_错误框 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const txt = (el) => ((el.innerText || el.textContent) || '').replace(/\s+/g, ' ').trim();
  for (const w of Array.from(document.querySelectorAll(
      '.el-message-box, .el-dialog, .el-message-box__wrapper, [role="dialog"]'))) {
    if (!vis(w)) continue;
    const t = txt(w);
    if (/不在轮次开放|轮次开放时间|操作失败/.test(t)) return {open: true, text: t.slice(0, 160)};
  }
  return {open: false};
}
"""

JS_关错误框 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2;
  };
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  for (const w of Array.from(document.querySelectorAll(
      '.el-message-box, .el-dialog, .el-message-box__wrapper, [role="dialog"]'))) {
    if (!vis(w)) continue;
    const t = ((w.innerText || w.textContent) || '');
    if (!/不在轮次开放|轮次开放时间|操作失败/.test(t)) continue;
    for (const b of Array.from(w.querySelectorAll('button, .el-button, a'))) {
      if (!vis(b)) continue;
      if (['确定', '关闭', '我知道了', '好的'].includes(tight(b))) { b.click(); return true; }
    }
    const x = w.querySelector('.el-message-box__headerbtn, .el-dialog__headerbtn');
    if (x && vis(x)) { x.click(); return true; }
  }
  return false;
}
"""

# 列表里是否已经有「教学班行」（分组 01-某某）渲染出来。
# 查询刚筛完时卡片标题先到、表格行后到，不等这一下就会「找不到课序号」。
JS_有教学班行 = r"""
() => {
  for (const tr of Array.from(document.querySelectorAll('tr'))) {
    const tds = tr.querySelectorAll('td');
    if (tds.length < 2) continue;
    const t = ((tds[0].innerText || tds[0].textContent) || '').replace(/\s+/g, ' ').trim();
    if (/^(?:分组\s*)?\d{1,3}\s*[-－]/.test(t)) return true;
  }
  return false;
}
"""

# 列出当前筛选结果里所有教学班的课序号（用于「配置写错」时给出提示）
JS_列出教学班 = r"""
() => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const out = [];
  for (const tr of Array.from(document.querySelectorAll('tr'))) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
    if (!m) continue;
    const 名 = norm(tr).match(/分组\s*\d{1,3}\s*[-－]\s*([^ ]{1,12})/);
    out.push({seq: m[1], 教师: 名 ? 名[1] : ''});
  }
  return out;
}
"""

# 单独读「这一行的单选到底选上没有」——必须等 Vue 重渲染后再读，
# 不能在 .click() 的同一个 tick 里读（那时 DOM 还是旧值）
JS_读取选中 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const isChecked = (c) => /checked/.test(c || '') && !/unchecked/.test(c || '');
  const want = parseInt(String(a.seq).replace(/^0+(?=\d)/, ''), 10);
  let 兜底 = null;
  for (const tr of Array.from(document.querySelectorAll('tr'))) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    // 列表表格：第 1 格是「分组 03-教师甲」；弹窗表格：第 1 格是单选，第 2 格才是课序号
    let seqTxt = norm(cells[1]);
    if (!/^\d{1,3}$/.test(seqTxt)) {
      const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
      if (!m) continue;
      seqTxt = m[1];
    }
    if (parseInt(seqTxt, 10) !== want) continue;

    const icon = tr.querySelector('.vxe-radio--icon');
    if (icon) return {row: true, kind: 'vxe', checked: isChecked(icon.className)};
    const radio = tr.querySelector('input[type=radio]')
               || tr.querySelector('.el-radio__original');
    if (radio) return {row: true, kind: 'el', checked: !!radio.checked};
    const lbl = tr.querySelector('.el-radio.is-checked');
    if (lbl) return {row: true, kind: 'el', checked: true};
    // 这一行根本没有单选（是上方列表里的教学班行），先记着，继续往下找
    if (!兜底) 兜底 = {row: true, kind: 'none', checked: false};
  }
  return 兜底 || {row: false, checked: false};
  return {row: false, checked: false};
}
"""

# 关掉残留的选课弹窗（上一轮没关干净的），避免被误当成本轮新弹窗
JS_关残留弹窗 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const d = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"]'))
    .filter(vis)
    .find(x => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(x)));
  if (!d) return 0;
  const btns = Array.from(d.querySelectorAll('button, .el-button, span, a'))
    .filter(vis)
    .filter(b => tight(b) === '取消');
  if (btns.length) { btns[0].click(); return 1; }
  const x = d.querySelector('.el-dialog__headerbtn');
  if (x) { x.click(); return 1; }
  return 0;
}
"""

# 点弹窗底部按钮（确定/取消）——按钮文案要做「去空白」比对（Element 会渲染成「确 定」）
JS_点弹窗按钮 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  const dlgs = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis)
    .filter(d => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(norm(d)));
  if (!dlgs.length) return {state: 'none'};
  const btns = Array.from(dlgs[0].querySelectorAll('button, .el-button, span, a, div'))
    .filter(vis)
    .filter(b => tight(b) === a.text);
  if (!btns.length) return {state: 'nobtn'};
  btns.sort((x, y) => {
    const rx = x.getBoundingClientRect(), ry = y.getBoundingClientRect();
    return rx.width * rx.height - ry.width * ry.height;
  });
  btns[0].click();
  return {state: 'clicked'};
}
"""

# 给「已经存在的」提示条打标记：之后只认新冒出来的那条（不按文本比对，
# 这样连续两次同样的"人数已满"也能分清是新的还是上一轮残留的）
JS_标记提示 = r"""
() => {
  const els = Array.from(document.querySelectorAll('.el-message, .el-notification'));
  for (const e of els) e.__seen = 1;
  return els.length;
}
"""

# 读「本轮新出现的」提示条 + 目标行的状态
JS_结果 = r"""
(a) => {
  const norm = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const fresh = [];
  for (const e of Array.from(document.querySelectorAll('.el-message, .el-notification'))) {
    if (!e.__seen) fresh.push(norm(e));
  }
  const want = parseInt(String(a.seq).replace(/^0+(?=\d)/, ''), 10);
  let rowState = 'none';
  for (const tr of Array.from(document.querySelectorAll('tr'))) {
    const cells = Array.from(tr.querySelectorAll('td'));
    if (cells.length < 2) continue;
    const m = norm(cells[0]).match(/^(?:分组\s*)?(\d{1,3})\s*[-－]/);
    if (!m || parseInt(m[1], 10) !== want) continue;
    const btns = Array.from(tr.querySelectorAll('button, a, span'));
    if (btns.some(e => norm(e) === '退选')) { rowState = 'tui'; break; }
    if (btns.some(e => norm(e) === '选择')) { rowState = 'select'; break; }
  }
  return {
    toast: fresh.join(' | ').slice(0, 200),
    row: rowState,
    loginForm: !!document.querySelector('#vcodeImg'),
  };
}
"""

# 关掉登录后可能的遮挡层：
#   1) 站点新手引导（「如何切换轮次」1/3，带「跳过」）
#   2) 公告 / 操作手册 弹窗
JS_关遮挡 = r"""
() => {
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  // 只认「弹层身上」的关闭按钮，不再全页扫 div/span —— 大表格里那样扫太慢
  const 关闭词 = ['关闭', '取消', '我知道了', '跳过', '确定', '好的', '知道了'];
  let closed = 0;

  // 0) Intro.js 新手引导：.introjs-overlay 会拦截所有点击，必须优先干掉
  const intro = document.querySelector('.introjs-overlay, .introjs-helperLayer');
  if (intro) {
    const skip = document.querySelector('.introjs-skipbutton, .introjs-donebutton');
    if (skip) {
      skip.click();
    } else {
      document.querySelectorAll('.introjs-overlay, .introjs-helperLayer,'
        + ' .introjs-tooltipReferenceLayer, .introjs-tooltip, .introjs-bullets,'
        + ' .introjs-arrow').forEach(n => n.remove());
    }
    closed++;
    document.body.classList.remove('introjs-showElement');
  }

  // 1) 弹层容器（dialog / message-box / drawer / 自定义遮罩）
  const 容器选择器 = '.el-dialog__wrapper, .el-message-box__wrapper, .el-drawer__wrapper,'
    + ' .el-dialog, .el-message-box, .el-drawer, [role="dialog"]';
  for (const w of Array.from(document.querySelectorAll(容器选择器))) {
    if (!vis(w)) continue;
    const t = tight(w);
    if (!t) continue;
    // 选课弹窗（标题带 [课程号]-序号 或 有教材选择）绝对不能动
    if (/\[[^\]]+\]-\d+|是否订购教材/.test(t)) continue;

    // 优先点关闭类按钮；没有再点右上角 X
    let 点了 = false;
    for (const b of Array.from(w.querySelectorAll('button, .el-button, a'))) {
      if (!vis(b)) continue;
      if (!关闭词.includes(tight(b))) continue;
      b.click();
      点了 = true;
      break;
    }
    if (!点了) {
      const x = w.querySelector('.el-dialog__headerbtn, .el-message-box__headerbtn, .el-drawer__close-btn');
      if (x && vis(x)) { x.click(); 点了 = true; }
    }
    if (点了) closed++;
  }

  // 2) 兜底：还剩下的「跳过」（有的引导层不在 dialog 容器里）
  const skips = Array.from(document.querySelectorAll('button, .el-button, a'))
    .filter(vis).filter(b => tight(b) === '跳过');
  if (skips.length) {
    skips.sort((x, y) => {
      const rx = x.getBoundingClientRect(), ry = y.getBoundingClientRect();
      return rx.width * rx.height - ry.width * ry.height;
    });
    skips[0].click();
    closed++;
  }

  // 3) 关掉残留的遮罩（有些层只留了一个 .v-modal 挡着，按钮已经没了）
  if (closed > 0) {
    document.querySelectorAll('.v-modal').forEach(n => {
      if (vis(n)) n.remove();
    });
  }
  return closed;
}
"""

# 便宜地判断「当前屏幕上有没有遮挡层」，用来决定是否要花时间清障
JS_有遮挡 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  if (document.querySelector('.introjs-overlay, .introjs-helperLayer')) return true;
  const 选择器 = '.el-dialog__wrapper, .el-message-box__wrapper, .el-drawer__wrapper, .v-modal';
  for (const w of Array.from(document.querySelectorAll(选择器))) {
    if (!vis(w)) continue;
    const t = ((w.innerText || w.textContent) || '').replace(/\s+/g, '');
    if (/\[[^\]]+\]-\d+|是否订购教材/.test(t)) continue;   // 选课弹窗不算遮挡
    return true;
  }
  return false;
}
"""

# 切换顶部标签（推荐课程/方案内课程/...）
JS_切标签 = r"""
(a) => {
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const nodes = Array.from(document.querySelectorAll('div, span, a, li'))
    .filter(vis)
    .filter(e => tight(e) === a.name);
  if (!nodes.length) return {state: 'notfound'};
  nodes.sort((x, y) => {
    const rx = x.getBoundingClientRect(), ry = y.getBoundingClientRect();
    return rx.width * rx.height - ry.width * ry.height;
  });
  nodes[0].click();
  return {state: 'clicked'};
}
"""

# 导出弹窗的真实结构（解析失败时留证用）
JS_弹窗结构 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2;
  };
  const ds = Array.from(document.querySelectorAll('.el-dialog, .el-dialog__wrapper, [role="dialog"], .el-drawer'))
    .filter(vis);
  const d = ds.find(x => /\[[^\]]+\]\s*-\s*\d+|是否订购教材/.test(x.innerText || '')) || ds[0];
  if (!d) return {html: '', tree: 'NO DIALOG'};
  const out = [];
  const walk = (el, depth) => {
    if (depth > 10) return;
    for (const c of Array.from(el.children)) {
      const own = Array.from(c.childNodes).filter(n => n.nodeType === 3)
        .map(n => n.textContent.replace(/\s+/g, ' ').trim()).join('').slice(0, 40);
      out.push('  '.repeat(depth) + '<' + c.tagName.toLowerCase()
        + (typeof c.className === 'string' && c.className ? '.' + c.className.trim().split(/\s+/).join('.') : '')
        + (c.type ? ' type=' + c.type : '')
        + (c.value ? ' value=' + c.value : '')
        + (own ? ' | "' + own + '"' : ''));
      walk(c, depth + 1);
    }
  };
  walk(d, 0);
  return {html: d.outerHTML, tree: out.join('\n')};
}
"""

# 查询后判断列表里有没有这门课：用 textContent（不做布局计算），
# 比 innerText 便宜得多，避免每次轮询都触发整表重排
JS_有课程文本 = r"""
(a) => (document.body.textContent || '').includes('[' + a.courseNo + ']')
"""

# 列表是否还在加载、一共多少条（「共 N 条」）
JS_列表状态 = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 4 && r.height > 4;
  };
  const loading = Array.from(document.querySelectorAll(
    '.vxe-loading, .el-loading-mask, .is--loading, .vxe-table--loading'))
    .some(vis);
  const txt = document.body.textContent || '';
  const m = txt.match(/共\s*(\d+)\s*条/);
  return {loading: loading, total: m ? parseInt(m[1], 10) : null};
}
"""

# 点「查询」——Element 会把两字按钮渲染成「查 询」，所以按去空白文本找，
# 且不限定标签名（真实页面里不一定是 <button>），取面积最小的可见元素点击。
JS_点查询 = r"""
(a) => {
  const tight = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, '').trim();
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };
  const all = Array.from(document.querySelectorAll('button, .el-button, a, span, div, i, p, label'));
  const exact = all.filter(e => vis(e) && tight(e) === a.text);
  const pool = exact.length ? exact : all.filter(e => vis(e) && tight(e).includes(a.text));
  if (!pool.length) {
    const diag = all.filter(e => (tight(e) || '').includes(a.text)).slice(0, 12)
      .map(e => ({tag: e.tagName, cls: String(e.className || '').slice(0, 60),
                  vis: vis(e), txt: tight(e).slice(0, 20)}));
    return {state: 'notfound', iframes: document.querySelectorAll('iframe').length, diag: diag};
  }
  pool.sort((x, y) => {
    const rx = x.getBoundingClientRect(), ry = y.getBoundingClientRect();
    return rx.width * rx.height - ry.width * ry.height;
  });
  const el = pool[0];
  el.scrollIntoView({block: 'center'});
  el.click();
  return {state: 'clicked', tag: el.tagName, cls: String(el.className || '').slice(0, 60)};
}
"""


# ------------------------------------------------------------------ 工具
def 解析时间点(文本, 名称="时间"):
    """支持 '2026-12-08 22:00:00' 或 '22:00:00'（今天）。空字符串返回 None。"""
    文本 = (文本 or "").strip()
    if not 文本:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(文本, fmt)
        except ValueError:
            pass
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(文本, fmt)
            now = datetime.now()
            return now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
        except ValueError:
            pass
    raise SystemExit(f"配置里的『{名称}』看不懂：{文本}（示例：2026-12-08 22:00:00）")


# 兼容旧名字
def 解析结束时间(文本):
    return 解析时间点(文本, "结束时间")


def 去注释(文本):
    """去掉 JSONC 里的 // 与 /* */ 注释（字符串内的不处理）。"""
    out = []
    i, n = 0, len(文本)
    in_str = False
    quote = ""
    while i < n:
        ch = 文本[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(文本[i + 1])
                i += 2
                continue
            if ch == quote:
                in_str = False
            i += 1
            continue
        if ch in "\"'":
            in_str = True
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and 文本[i + 1] == "/":
            while i < n and 文本[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and 文本[i + 1] == "*":
            i += 2
            while i + 1 < n and not (文本[i] == "*" and 文本[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def 读配置文本(路径):
    with open(路径, "r", encoding="utf-8-sig") as f:
        文本 = f.read()
    try:
        return json.loads(文本)
    except json.JSONDecodeError:
        return json.loads(去注释(文本))


def 载入配置(路径):
    if not os.path.exists(路径):
        模板 = dict(默认配置)
        with open(路径, "w", encoding="utf-8") as f:
            json.dump(模板, f, ensure_ascii=False, indent=2)
        日志(f"没有找到 {路径}，已生成配置模板：{os.path.abspath(路径)}")
        日志("配置为空，填写后重新运行。")
        sys.exit(0)

    try:
        cfg = 读配置文本(路径)
    except json.JSONDecodeError as e:
        raise SystemExit(f"{路径} 不是合法的 JSON：{e}")

    for k, v in 默认配置.items():
        cfg.setdefault(k, v)

    课程表 = []
    for i, c in enumerate(cfg.get("课程") or [], 1):
        课程号 = str(c.get("课程号") or "").strip()
        课序号 = str(c.get("课序号") or "").strip()
        if not 课程号 or not 课序号:
            raise SystemExit(f"第 {i} 门课缺少『课程号』或『课序号』：{c}")
        课程表.append({
            "课程号": 课程号,
            "课序号": 课序号,
            "实验班课序号": (str(c.get("实验班课序号") or "").strip() or None),
            "名称": str(c.get("名称") or "").strip(),
        })
    if not 课程表:
        raise SystemExit("配置里的『课程』是空的，至少填一门（写法见 config.example.json）。")
    cfg["课程"] = 课程表
    cfg["结束时间"] = 解析结束时间(cfg.get("结束时间"))
    cfg["开始时间"] = 解析时间点(cfg.get("开始时间"), "开始时间")
    cfg["模式"] = "单曲循环" if str(cfg.get("模式", "")).strip() == "单曲循环" else "列表循环"
    cfg["轮询间隔秒"] = max(0.0, float(cfg.get("轮询间隔秒") or 0))
    cfg["单课程查询间隔秒"] = max(0.0, float(cfg.get("单课程查询间隔秒") or 0.5))
    cfg["每分钟提交次数"] = max(0, int(cfg.get("每分钟提交次数") or 0))
    cfg["限速窗口秒"] = max(1.0, float(cfg.get("限速窗口秒") or 60))
    cfg["提交模式"] = 2 if str(cfg.get("提交模式") or "1").strip() == "2" else 1
    return cfg


# ------------------------------------------------------------------ 验证码识别
_OCR = {"obj": None, "tried": False}


def 取OCR():
    """按需加载 ddddocr；没装就返回 None（自动登录自动降级为人工）。"""
    if _OCR["obj"] is not None:
        return _OCR["obj"]
    if _OCR["tried"]:
        return None
    _OCR["tried"] = True
    try:
        import ddddocr  # noqa: F401
        _OCR["obj"] = ddddocr.DdddOcr(show_ad=False)
        日志("ddddocr 已加载")
    except Exception as e:
        日志(f"ddddocr 不可用（{e}），自动登录关闭", "! ")
        _OCR["obj"] = None
    return _OCR["obj"]


def 关闭浏览器密码弹窗():
    """关掉 Chrome 的「要保存密码吗？」气泡。

    那是浏览器原生 UI，不在页面 DOM 里，脚本点不到，只能改它的偏好设置。
    """
    prefs = os.path.join(配置目录, "Default", "Preferences")
    try:
        os.makedirs(os.path.dirname(prefs), exist_ok=True)
        data = {}
        if os.path.exists(prefs):
            try:
                with open(prefs, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data["credentials_enable_service"] = False
        data.setdefault("profile", {})["password_manager_enabled"] = False
        data["profile"]["password_manager_leak_detection"] = False
        data.setdefault("autofill", {})["profile_enabled"] = False
        with open(prefs, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        return True
    except Exception as e:
        日志(f"写入浏览器偏好失败：{e}", "! ")
        return False


# ------------------------------------------------------------------ 限速
class 限速器:
    """滑动窗口限速：任意「窗口秒」内最多提交 N 次，超了就等到配额恢复。

    N <= 0 表示不限速。抢课这种高频动作很容易触发服务端风控，
    默认 10 次/分钟；被制裁过就再调低。
    """

    def __init__(self, 上限, 窗口秒=60.0):
        self.上限 = max(0, int(上限 or 0))
        self.窗口 = max(0.5, float(窗口秒 or 60.0))
        self.记录 = []
        self.总提交 = 0
        self.总等待 = 0.0

    def 等待(self):
        """提交前调用；配额不足就睡到够为止，返回这次等了多久。"""
        if self.上限 <= 0:
            self.记录.append(time.time())
            self.总提交 += 1
            return 0.0

        累计 = 0.0
        提示过 = False
        while True:
            现在 = time.time()
            self.记录 = [t for t in self.记录 if 现在 - t < self.窗口]
            if len(self.记录) < self.上限:
                break
            需等 = self.窗口 - (现在 - self.记录[0]) + 0.05
            if not 提示过:
                日志(f"  限速：最近 {int(self.窗口)} 秒已提交 {len(self.记录)} 次"
                     f"（上限 {self.上限}），等 {需等:.1f} 秒", "⏳ ")
                提示过 = True
            睡 = max(0.05, min(需等, 5.0))
            time.sleep(睡)
            累计 += 睡

        self.记录.append(time.time())
        self.总提交 += 1
        self.总等待 += 累计
        return 累计


# ------------------------------------------------------------------ 主体
class 抢课:
    def __init__(self, cfg, 检查模式=False):
        self.cfg = cfg
        self.检查 = 检查模式
        self.page = None
        self.统计 = {}
        for c in cfg["课程"]:
            self.统计[c["课程号"]] = {"状态": "待抢", "尝试": 0, "提示": "",
                                      "开始": None, "连续失败": 0, "查不到次数": 0}
        self._已导出 = set()
        self.起始时刻 = time.time()
        self.限速 = 限速器(cfg.get("每分钟提交次数") or 0, cfg.get("限速窗口秒") or 60)

    # -------------------------------------------------- 自动登录
    def 读验证码图(self):
        """返回 (src, 图片字节)；读不到返回 (None, None)。"""
        try:
            src = self.page.get_attribute("#vcodeImg", "src") or ""
        except Exception:
            return None, None
        if not src.startswith("data:image"):
            return None, None
        try:
            return src, base64.b64decode(src.split(",", 1)[1])
        except Exception:
            return None, None

    def 点换验证码(self):
        """点一次验证码区域，触发重新取图（不等待结果）。"""
        try:
            self.page.evaluate(
                "() => { const d = document.querySelector('.login-loginForm-verifyCode');"
                " if (d) d.click(); }")
            return True
        except Exception:
            return False

    def 刷新验证码(self, 旧src):
        """点「换一张」（页面上是 @click="initCaptcha" 的容器）。"""
        if not 旧src:
            self.点换验证码()
            return False
        try:
            self.page.evaluate(
                "() => { const d = document.querySelector('.login-loginForm-verifyCode');"
                " if (d) d.click(); }")
        except Exception:
            return False
        for _ in range(20):
            self.page.wait_for_timeout(100)
            try:
                新 = self.page.get_attribute("#vcodeImg", "src") or ""
            except Exception:
                continue
            if 新 and 新 != 旧src:
                self.page.wait_for_timeout(120)   # 等 Vue 把新图渲染完
                return True
        return False

    def 填验证码(self, 码):
        """填验证码并回读确认。

        坑：填进去之后 Vue 可能因为换图/重渲染把输入框重置，表现为服务端回
        「验证码不能为空」。所以填完要等一下再回读，不一致就重填，最后再确认一次。
        """
        选择器 = 'input[placeholder*="验证码"]'
        for _ in range(4):
            try:
                self.page.fill(选择器, 码)
                self.page.wait_for_timeout(120)     # 给 Vue 一次重渲染的机会
                实际 = (self.page.input_value(选择器) or "").strip()
            except Exception:
                return False
            if 实际 == 码:
                return True
            self.page.wait_for_timeout(60)
        return False

    def 验证码还在(self, 码):
        try:
            return (self.page.input_value('input[placeholder*="验证码"]') or "").strip() == 码
        except Exception:
            return False

    def 登录一次(self):
        """尝试一次登录（填表 -> 识别验证码 -> 提交 -> 读结果）。

        返回 (是否成功, 类型, 消息)，类型含义：
          ok      登录成功
          captcha 验证码不对 / 没填进去（可立刻重试）
          temp    页面没就绪、站点维护、无响应（等一下重试）
          fatal   账号密码或权限被拒（重试没用，别把账号试锁）
          nologin 没配账号密码 / 没有 OCR
        """
        账号 = str(self.cfg.get("账号") or "").strip()
        密码 = str(self.cfg.get("密码") or "")
        if not 账号 or not 密码:
            return False, "nologin", "未配置账号密码"
        ocr = 取OCR()
        if ocr is None:
            return False, "nologin", "没有可用的验证码识别"

        try:
            self.page.fill('input[placeholder*="用户名"]', 账号)
            self.page.fill('input[placeholder*="密码"]', 密码)
        except Exception:
            return False, "temp", "登录表单还没出来"

        src, 图 = self.读验证码图()
        if 图 is None:
            # 图没加载出来：先点一下验证码区域请它重发，再读一次
            self.点换验证码()
            self.page.wait_for_timeout(500)
            src, 图 = self.读验证码图()
        if 图 is None:
            return False, "temp", "读不到验证码图片"
        码 = ocr.classification(图)
        if len(码) != 4:
            self.刷新验证码(src)
            return False, "captcha", f"识别成 {码!r}（长度不对）"
        if not self.填验证码(码):
            self.刷新验证码(src)
            return False, "captcha", "验证码填不进去"
        if not self.验证码还在(码):
            self.page.fill('input[placeholder*="验证码"]', 码)
            self.page.wait_for_timeout(100)
            if not self.验证码还在(码):
                self.刷新验证码(src)
                return False, "captcha", "验证码填不稳"

        self.page.evaluate(JS_点查询, {"text": "登录"})

        消息 = ""
        t0 = time.time()
        while time.time() - t0 < 8:
            try:
                if self.页面状态().get("loggedIn"):
                    return True, "ok", f"验证码 {码}"
                消息 = (self.page.evaluate(JS_登录消息) or {}).get("msg") or 消息
            except Exception:
                pass
            if 消息:
                break
            self.page.wait_for_timeout(120)

        if not 消息:
            return False, "temp", "点登录后没反应"
        if "验证码" in 消息 or "动态码" in 消息:
            self.刷新验证码(src)
            return False, "captcha", 消息
        if "维护" in 消息 or "稍后" in 消息 or "繁忙" in 消息 or "关闭" in 消息:
            return False, "temp", 消息
        return False, "fatal", 消息

    def 自动登录(self):
        """单次调用能做完的自动登录（内部最多试「验证码重试次数」次）。

        用于启动时和探活；掉线后的持续重试走 确保登录()。
        """
        次数 = max(1, int(self.cfg.get("验证码重试次数") or 5))
        日志(f"自动登录 {str(self.cfg.get('账号') or '').strip()}，验证码重试 {次数}")
        for 次 in range(1, 次数 + 1):
            try:
                if self.页面状态().get("loggedIn"):
                    return True
            except Exception:
                pass
            ok, 类型, 消息 = self.登录一次()
            if ok:
                日志(f"登录成功 {消息}", "✔ ")
                return True
            if 类型 in ("fatal", "nologin"):
                if 类型 == "fatal":
                    日志(f"登录被拒：{消息}", "! ")
                return False
            日志(f"  重试 {次}/{次数}：{消息}", "» ")
        return False

    # -------------------------------------------------- 基础页面能力
    def 页面状态(self):
        return self.page.evaluate(JS_状态)

    def 等到登录页跳转(self, 超时秒=1800):
        t0 = time.time()
        提示过 = False
        轮次提示过 = False
        while time.time() - t0 < 超时秒:
            try:
                st = self.页面状态()
            except Exception:
                self.page.wait_for_timeout(300)
                continue
            if st.get("loggedIn"):
                if 提示过:
                    日志("已进入选课页", "✔ ")
                日志(f"当前页面：{st.get('url')}")
                if self.有遮挡():
                    self.清障()
                return True
            if not 轮次提示过:
                try:
                    有轮次框 = self.page.evaluate(
                        "() => Array.from(document.querySelectorAll('.el-dialog, [role=dialog]'))"
                        ".some(d => /轮次/.test(d.innerText || '')"
                        " && d.getBoundingClientRect().width > 10)")
                except Exception:
                    有轮次框 = False
                if 有轮次框:
                    日志("检测到轮次选择窗口，等待手工选择")
                    轮次提示过 = True
            if not 提示过:
                日志("等待手工登录")
                提示过 = True
            self.page.wait_for_timeout(500)
        return False

    def 回到入口(self):
        """整页重载回选课入口：用于查询卡死 / 页面状态乱掉时的兜底。"""
        try:
            self.page.goto(self.cfg.get("入口") or 入口,
                           wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            日志(f"  重载失败：{e}", "! ")
            return False
        self.page.wait_for_timeout(300)
        try:
            if self.页面状态().get("loggedIn"):
                # 重载后站点又会弹公告/引导，必须立刻清掉，别让它挡住后面的点击
                self.清障()
                self.切标签()
        except Exception:
            pass
        return True

    def 确保登录(self, 秒=None):
        """确保处于登录态。

        掉登录时（站点偶尔关闭 / 被踢回登录页）：
          - 配了账号密码 -> 每 1.5 秒试一次，一直试到「重新登录等待秒」用完
          - 没配账号密码 -> 等人工登录
        账号密码被拒（fatal）才停手，避免把账号试锁。
        """
        账号 = str(self.cfg.get("账号") or "").strip()
        密码 = str(self.cfg.get("密码") or "")
        有账号 = (bool(账号 and 密码) and bool(self.cfg.get("自动登录", True))
                 and 取OCR() is not None)

        try:
            st = self.页面状态()
            if st.get("loggedIn") and not st.get("hasLoginForm"):
                if self.有遮挡():
                    self.清障()
                return True
        except Exception:
            pass

        if not 有账号:
            日志("登录态失效，等待手工登录", "! ")
            return self.等到登录页跳转(self.cfg.get("重新登录等待秒", 1800))

        截止 = time.time() + float(秒 or self.cfg.get("重新登录等待秒", 1800))
        间隔 = max(0.05, float(self.cfg.get("登录重试间隔秒") or 1.5))
        阈值 = max(3, int(self.cfg.get("登录失败重载阈值") or 10))
        日志(f"登录态失效，自动重登（间隔 {间隔}s，连续失败 {阈值} 次重载）", "! ")
        次 = 0
        连续失败 = 0
        重载次数 = 0
        上次消息 = None
        while time.time() < 截止:
            次 += 1
            try:
                st = self.页面状态()
                if st.get("loggedIn") and not st.get("hasLoginForm"):
                    日志("重登成功", "✔ ")
                    if self.有遮挡():
                        self.清障()
                    return True
                if not st.get("hasLoginForm"):
                    # 被踢到错误页/白屏/维护页，重新打开入口
                    self.page.goto(self.cfg.get("入口") or 入口,
                                   wait_until="domcontentloaded", timeout=30000)
                    self.page.wait_for_timeout(300)
            except Exception:
                try:
                    self.page.goto(self.cfg.get("入口") or 入口,
                                   wait_until="domcontentloaded", timeout=30000)
                    self.page.wait_for_timeout(300)
                except Exception:
                    pass

            ok, 类型, 消息 = self.登录一次()
            if ok:
                日志(f"重登成功（第 {次} 次，{消息}）", "✔ ")
                # 刚进选课页最容易弹公告/引导，立刻清掉
                self.清障()
                return True
            if 类型 == "nologin":
                日志("无验证码识别，转人工", "! ")
                return self.等到登录页跳转(self.cfg.get("重新登录等待秒", 1800))
            if 类型 == "fatal":
                日志(f"登录被拒：{消息}", "! ")
                return self.等到登录页跳转(self.cfg.get("重新登录等待秒", 1800))

            连续失败 += 1
            # 连续失败说明登录页已经坏在某个状态（常见是验证码图一直加载不出来），
            # 继续原地重试只会空转：整页重载，从登录页重新开始。
            if 连续失败 >= 阈值:
                重载次数 += 1
                日志(f"  连续 {连续失败} 次未登录成功（{消息}），重载登录页重新开始"
                     f"（第 {重载次数} 次）", "! ")
                try:
                    self.page.goto(self.cfg.get("入口") or 入口,
                                   wait_until="domcontentloaded", timeout=30000)
                    self.page.wait_for_timeout(500)
                    self.清障(次=1, 静默=True)
                except Exception as e:
                    日志(f"  重载失败：{e}", "! ")
                连续失败 = 0
                上次消息 = None
                continue

            # 站点长时间关闭时会重试很多次，日志只在变化或每 8 次时打一行，避免刷屏
            if 消息 != 上次消息 or 次 % 8 == 0:
                日志(f"  重试 {次}（{类型}）{消息}", "» ")
            上次消息 = 消息
            time.sleep(间隔)

        日志("重登超时，转人工", "! ")
        return self.等到登录页跳转(max(60, float(self.cfg.get("重新登录等待秒", 1800))))

    def 有遮挡(self):
        try:
            return bool(self.page.evaluate(JS_有遮挡))
        except Exception:
            return False

    def 清障(self, 次=2, 间隔=200, 静默=False):
        """快速关掉公告 / 引导 / 提示遮罩（选课弹窗绝不动）。

        登录成功、整页重载后立刻调用，别等到点不到搜索框再补救——
        那要多花几秒，期间站点还会继续弹新的遮罩。
        """
        总 = 0
        for i in range(max(1, 次)):
            try:
                n = self.page.evaluate(JS_关遮挡) or 0
            except Exception:
                n = 0
            总 += n
            if n:
                self.page.wait_for_timeout(间隔)
            elif i == 0:
                # 弹层可能是异步冒出来的，给它一个很短的出现窗口
                self.page.wait_for_timeout(120)
        if 总 and not 静默:
            日志(f"  关闭遮挡层 {总}", "» ")
        return 总

    def 关公告(self):
        """兼容旧调用：清一次遮挡层。"""
        return self.清障(次=2)

    def 切标签(self):
        标签 = (self.cfg.get("标签") or "").strip()
        if not 标签:
            return
        # 登录后默认就停在「推荐课程」，再点一次纯属浪费 0.6 秒（还会多一次点击事件）
        if 标签 == "推荐课程":
            return
        try:
            r = self.page.evaluate(JS_切标签, {"name": 标签})
            if r.get("state") == "clicked":
                日志(f"切换标签：{标签}")
                self.page.wait_for_timeout(600)
        except Exception:
            pass

    def 搜索框(self):
        for sel in ('input[placeholder*="课程号"]', 'input[placeholder*="关键词"]',
                    'input[placeholder*="课程名"]'):
            loc = self.page.locator(sel).first
            if loc.count() and loc.is_visible():
                return loc
        return None

    def 查询按钮(self):
        for sel in ('button:has-text("查询")', 'button:has-text("搜索")'):
            loc = self.page.locator(sel).first
            if loc.count() and loc.is_visible():
                return loc
        return None

    def 等列表空闲(self, 最多秒=2.0):
        """表格还在 loading 时点「查询」，点击会被吞掉，所以先等它闲下来。"""
        t0 = time.time()
        while time.time() - t0 < 最多秒:
            try:
                if not (self.page.evaluate(JS_列表状态) or {}).get("loading"):
                    return
            except Exception:
                return
            self.page.wait_for_timeout(100)

    def 查询课程(self, 课程号, 每轮秒=1.8, 最多点=3, 最多试=1):
        """填课程号 -> 点查询 -> 等列表出现这门课。

        两个真实坑：
          1) 表格还在 loading 时点「查询」，点击会被吞 -> 先等列表空闲
          2) 搜索框有 debounce，填完立刻点会用「旧关键词」查询
             -> 填完停 250ms；万一还没生效，再点一次「查询」即可（不必重新填）
        所以单轮只等 1.5 秒，没结果显示就再点，最多点 3 次，比干等 12 秒快得多。
        """
        box = self.搜索框()
        if box is None:
            # 可能被引导层/公告挡住了，先清一次再找
            self.关公告()
            self.page.wait_for_timeout(200)
            box = self.搜索框()
        if box is None:
            self.导出调试("找不到搜索框")
            return False, "找不到搜索框（页面结构可能变了）"

        零条 = False
        for 次 in range(1, 最多试 + 1):
            self.等列表空闲()
            # 点之前先确认没有遮罩，别等点击超时再补救（那要 4 秒，还容易被判异常）
            if self.有遮挡():
                self.清障()
            try:
                box.click(timeout=1500)
                box.fill(课程号, timeout=1500)
                实际 = (box.input_value() or "").strip()
                if 实际 != 课程号:
                    box.fill("")
                    box.type(课程号, delay=0)
                    实际 = (box.input_value() or "").strip()
                if 实际 != 课程号:
                    return False, f"搜索框写入失败（框里是 {实际!r}）"
            except Exception as e:
                if "intercepts pointer events" in str(e) or "Timeout" in str(e):
                    self.清障()
                    self.page.wait_for_timeout(100)
                    box = self.搜索框()
                    if box is None:
                        return False, f"填写搜索框失败：{e}"
                    continue
                return False, f"填写搜索框失败：{e}"

            # 搜索框是「失焦才提交关键词」的：不 blur 的话第一次点查询用的还是旧值
            try:
                self.page.evaluate(
                    "() => { const e = document.activeElement; if (e && e.blur) e.blur(); }")
            except Exception:
                pass
            self.page.wait_for_timeout(120)

            # 点一下 -> 密集看结果；300ms 没反应就补点（按钮偶尔会吞点击）。
            # 正常 0.3~0.6 秒出结果，最坏 3 秒。
            点了 = 0
            上次点 = 0.0
            t0 = time.time()
            while time.time() - t0 < 3.0:
                if 点了 < 最多点 and (点了 == 0 or time.time() - 上次点 > 0.3):
                    r = self.page.evaluate(JS_点查询, {"text": "查询"})
                    if r.get("state") != "clicked":
                        诊断 = (f"（候选 {r.get('diag')}，iframe {r.get('iframes')} 个）"
                                if r.get("diag") else "")
                        self.导出调试("找不到查询按钮")
                        return False, f"找不到「查询」按钮{诊断}"
                    点了 += 1
                    上次点 = time.time()

                self.page.wait_for_timeout(60)
                try:
                    st = self.page.evaluate(JS_列表状态) or {}
                except Exception:
                    st = {}
                条 = st.get("total")
                # 默认列表有十几门课，光「页面里有这个课程号」是假象；
                # 必须等列表真的被筛选到只剩少数几条，才算查询生效
                if 条 is not None and 条 <= 5:
                    try:
                        if self.page.evaluate(JS_有课程文本, {"courseNo": 课程号}):
                            # 卡片标题先到、表格行后到：等行渲染出来再返回，
                            # 否则紧接着的「找教学班」会误判成找不到
                            等行 = time.time() + 1.0
                            while time.time() < 等行:
                                try:
                                    if self.page.evaluate(JS_有教学班行):
                                        self.page.wait_for_timeout(30)
                                        return True, ""
                                except Exception:
                                    pass
                                self.page.wait_for_timeout(50)
                            return True, ""
                    except Exception:
                        pass
                if 条 == 0 and time.time() - t0 > 0.6:
                    零条 = True
                    break
            if 零条:
                break

        if 零条:
            标签 = self.cfg.get("标签") or "当前标签"
            self.导出调试(f"查不到_{课程号}")
            return False, f"「{标签}」里没有 {课程号}（共 0 条），换标签或核对课程号"
        self.导出调试(f"查不到_{课程号}")
        return False, f"点了 {最多点} 次「查询」都没出现 [{课程号}]（列表没刷新？）"

    def 导出调试(self, 名称):
        """把当前页面结构和截图存下来，方便排查元素定位问题（同名只导一次）。"""
        安全名 = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", 名称)[:30]
        if 安全名 in self._已导出:
            return
        self._已导出.add(安全名)
        try:
            os.makedirs(调试目录, exist_ok=True)
            html路径 = os.path.join(调试目录, f"{安全名}.html")
            with open(html路径, "w", encoding="utf-8") as f:
                f.write(self.page.content())
            png路径 = os.path.join(调试目录, f"{安全名}.png")
            self.page.screenshot(path=png路径, full_page=False)
            日志(f"  页面结构：{os.path.abspath(html路径)}", "» ")
            日志(f"  截图：{os.path.abspath(png路径)}", "» ")
        except Exception as e:
            日志(f"  导出失败：{e}", "! ")

    def 弹窗实验班(self, 最多秒=4.0):
        """返回 (实验班行, 有表头)。

        - 有行：正常，就是实验班列表
        - 无行但「有课序号表头」：表还在加载，继续等（不能当成没有实验班）
        - 无行且无表头，且等过一小会儿：确认框，这课确实没有实验班
        """
        t0 = time.time()
        最后 = {"dialog": False, "hasHeader": False, "rows": []}
        while time.time() - t0 < 最多秒:
            try:
                最后 = self.page.evaluate(JS_弹窗实验班) or 最后
            except Exception:
                pass
            rows = 最后.get("rows") or []
            if rows:
                return rows, True
            if not 最后.get("hasHeader") and time.time() - t0 > 0.5:
                return [], False
            self.page.wait_for_timeout(100)
        return [], bool(最后.get("hasHeader"))

    def 处理弹窗(self, 配置实验班):
        """结尾一律点「确定」提交。

        选实验班的规则：
          1) 预设有空位        -> 选预设
          2) 预设满了、别人有空 -> 改选有空位的
          3) 全满了            -> 仍选预设，照常提交（守位/碰运气）
          4) 没有实验班表      -> 什么都不选，直接确定
        """
        行, 有表头 = self.弹窗实验班()

        def 点确定(备注=""):
            等 = self.限速.等待()   # 配额不足就在这里等，别硬冲
            if 等:
                备注 = (备注 + f"（限速等待 {等:.0f}s）") if 备注 else f"（限速等待 {等:.0f}s）"
            btn = self.page.evaluate(JS_点弹窗按钮, {"text": "确定"})
            if btn.get("state") != "clicked":
                return False, "弹窗里点不到「确定」"
            # 提交瞬间可能被「不在轮次开放时间」拦住：交给后面的结果循环检测
            # （那里每 120ms 看一次错误框），这里不多等，免得每次提交都拖半秒
            return True, 备注

        if not 行:
            if 有表头:
                日志("  实验班表无数据，直接提交", "! ")
                self.导出弹窗("实验班表未加载")
                return 点确定("（实验班表未加载，未选实验班直接提交）")
            日志("  无实验班表，直接提交", "» ")
            return 点确定()

        if not 配置实验班:
            日志("  未配置实验班，自动选择", "! ")

        pick = {}
        for _ in range(12):
            pick = self.page.evaluate(
                JS_勾选实验班,
                {"labSeq": 配置实验班,
                 "allowReplace": bool(self.cfg.get("实验班可替换"))},
            )
            st = pick.get("state")
            if st in ("norows", "none"):
                self.page.wait_for_timeout(120)
                continue
            break

        st = pick.get("state")
        if st != "picked":
            # 选不上也照样提交，不空转
            日志(f"  实验班未选中（{st}），仍提交", "! ")
            self.导出弹窗(st)
            return 点确定(f"（实验班未选中：{st}，已直接提交）")

        if pick.get("full"):
            if int(self.cfg.get("提交模式") or 1) == 2:
                # 模式2：实验班全满 = 明显选不上，别浪费一次提交
                self.page.evaluate(JS_点弹窗按钮, {"text": "取消"})
                self.page.wait_for_timeout(120)
                return False, "实验班全部满员（模式2：不提交，等放位）"
            日志(f"  实验班全满，按预设 {pick.get('seq')} 提交", "» ")
        elif pick.get("replaced"):
            日志(f"  预设满员，改选 {pick.get('seq')}", "» ")

        # 点完等 Vue 重渲染，再单独读一次选中态（同一 tick 里读到的是旧值）
        self.page.wait_for_timeout(150)
        chk = self.page.evaluate(JS_读取选中, {"seq": pick.get("seq")})
        if not chk.get("checked"):
            self.page.evaluate(JS_勾选实验班,
                               {"labSeq": pick.get("seq"), "allowReplace": False})
            self.page.wait_for_timeout(150)
            chk = self.page.evaluate(JS_读取选中, {"seq": pick.get("seq")})
        日志(f"  已选实验班 {pick.get('seq')}" if chk.get("checked")
             else "  单选未选中，仍提交",
             "» " if chk.get("checked") else "! ")

        return 点确定()

    def 定位教学班(self, 课序号, 最多滚动=8):
        """在主列表里找课序号对应的行。

        两个坑：vxe 虚拟滚动只渲染可视区（找不到要滚屏），
        以及查询刚结束时表格会重渲染、行短暂消失（找不到要等一会儿再找）。
        """
        probe = self.page.evaluate(JS_探测行, {"seq": 课序号})
        for 次 in range(max(最多滚动, 6)):
            if probe.get("state") in ("found", "already"):
                return probe
            if probe.get("state") == "notfound":
                # 行可能还没渲染 / 正在重渲染，先原地等
                self.page.wait_for_timeout(150)
            else:
                滚 = self.page.evaluate(JS_滚动主列表)
                if not 滚.get("scrolled"):
                    self.page.wait_for_timeout(150)
                else:
                    self.page.wait_for_timeout(120)
            probe = self.page.evaluate(JS_探测行, {"seq": 课序号})
        return probe

    def 轮询状态(self, 课序号):
        """一次调用拿到 弹窗/新提示/行状态，减少对页面主线程的打断。"""
        return self.page.evaluate(JS_轮询状态, {"seq": 课序号})

    def 读结果(self, 课序号):
        return self.page.evaluate(JS_结果, {"seq": 课序号})

    def 标记旧提示(self):
        """给当前已存在的提示条打标记，之后只认新出现的（瞬时完成，不用等它消失）。"""
        try:
            return self.page.evaluate(JS_标记提示)
        except Exception:
            return 0

    # -------------------------------------------------- 一次完整尝试
    def 抢一次(self, 课程):
        课程号 = 课程["课程号"]
        课序号 = 课程["课序号"]
        实验班 = 课程["实验班课序号"]
        统计 = self.统计[课程号]
        统计["尝试"] += 1
        if 统计["开始"] is None:
            统计["开始"] = time.time()

        if not self.确保登录():
            return False, "登录态失效且等待超时"

        # 上一轮没关干净的弹窗会挡住本轮操作，也会被误判成本轮的新弹窗
        try:
            if self.page.evaluate(JS_弹窗).get("state") == "open":
                if self.page.evaluate(JS_关残留弹窗):
                    日志("  关闭残留选课弹窗", "» ")
                    self.page.wait_for_timeout(200)
        except Exception:
            pass

        self.标记旧提示()
        ok, 原因 = self.查询课程(课程号)
        if not ok:
            if "共 0 条" in 原因:
                return False, 原因          # 配置问题（课程号/标签），重载也没用
            # 点击被吞 / 列表不刷新 / 页面卡住：整页重来，下一轮重新开始
            日志(f"  查询无结果（{原因}），重载页面", "! ")
            self.回到入口()
            return False, f"{原因}（已重载页面）"

        probe = self.定位教学班(课序号)
        if probe.get("state") == "already":
            return True, "此前已选上（行内是『退选』）"
        if probe.get("state") != "found":
            # 这是配置问题（课序号写错 / 这门课不在当前标签），重载页面也没用，
            # 但把「实际有哪些课序号」打出来，方便直接改配置
            可选 = ""
            try:
                行们 = self.page.evaluate(JS_列出教学班) or []
                if 行们:
                    可选 = "；该课现有课序号：" + "、".join(
                        f"{r['seq']}({r['教师']})" if r.get("教师") else r["seq"] for r in 行们[:6])
            except Exception:
                pass
            return False, f"列表里找不到课序号 {课序号}（{probe.get('state')}）{可选}"

        # 模式2：教学班已经满员 -> 明显选不上，连弹窗都不用开，也不提交
        if int(self.cfg.get("提交模式") or 1) == 2 and probe.get("hasRoom") is False:
            return False, f"教学班已满（{probe.get('cap')}），模式2 跳过不提交"

        click = self.page.evaluate(JS_点选择, {"seq": 课序号})
        if click.get("state") == "already":
            return True, "此前已选上"
        if click.get("state") != "clicked":
            return False, f"点不到「选择」（{click.get('state')}）"

        弹窗出现 = False
        本轮结果 = {}
        # 点完「选择」两种课都会弹窗：
        #   有实验班的课 -> 弹窗里是一张带「课序号」的实验班表
        #   没实验班的课 -> 弹窗只是个确认框（教材 + 确定）
        # 所以能不能选实验班，取决于弹窗里有没有实验班行，而不是弹不弹窗。
        #
        # 另外：开始时间设早了（还没到开放时间）时，点「选择」会弹
        # 「操作失败：当前时间不在轮次开放时间范围内」——这不是选课弹窗，
        # 要先关掉它、按页面倒计时校准开始时间，然后回去等，别在这死循环。
        t0 = time.time()
        while time.time() - t0 < 5:
            框 = self.page.evaluate(JS_错误框) or {}
            if 框.get("open"):
                日志(f"  站点提示：{框.get('text', '')[:60]}", "!")
                self.关错误框()
                self.page.wait_for_timeout(150)
                新 = self.同步开始时间()
                if 新:
                    日志(f"  开始时间校准为 {新:%H:%M:%S}", "! ")
                return False, "不在轮次开放时间（已关掉提示并按页面倒计时校准开始时间）"

            本轮结果 = self.轮询状态(课序号)
            if 本轮结果.get("dialog"):
                弹窗出现 = True
                break
            if 本轮结果.get("toast") or 本轮结果.get("row") == "tui":
                break
            self.page.wait_for_timeout(100)

        if 弹窗出现:
            ok, 原因 = self.处理弹窗(实验班)
            if not ok:
                return False, 原因

        def 处理未开放():
            """兜底：提交后仍被「不在轮次开放时间」拦住时，关提示 + 校准 + 回报。"""
            try:
                self.关错误框()
                self.page.wait_for_timeout(120)
                新 = self.同步开始时间()
                if 新:
                    日志(f"  开始时间校准为 {新:%H:%M:%S}", "! ")
            except Exception:
                pass
            return False, "不在轮次开放时间（已关掉提示并按页面倒计时校准开始时间）"

        # 等结果（沿用上一步已经读到的提示，避免重复等待）
        提示 = (本轮结果 or {}).get("toast") or ""
        if 提示:
            if any(k in 提示 for k in ("轮次开放", "不在轮次")):
                return 处理未开放()
            if any(k in 提示 for k in ("选择成功", "选课成功", "成功")):
                return True, 提示
            if any(k in 提示 for k in ("满", "异常", "失败", "冲突", "上限", "已选",
                                       "请选择", "未选择", "必选")):
                return False, 提示

        t0 = time.time()
        while time.time() - t0 < 12:
            try:
                框 = self.page.evaluate(JS_错误框) or {}
            except Exception:
                框 = {}
            if 框.get("open"):
                日志(f"  站点提示：{框.get('text', '')[:70]}", "!")
                return 处理未开放()

            r = self.轮询状态(课序号)
            if r.get("row") == "tui":
                return True, "行内已变成『退选』"
            if r.get("toast"):
                提示 = r["toast"]
                if any(k in 提示 for k in ("轮次开放", "不在轮次")):
                    return 处理未开放()
                if any(k in 提示 for k in ("选择成功", "选课成功", "成功")):
                    return True, 提示
                if any(k in 提示 for k in ("满", "异常", "失败", "冲突", "上限", "已选",
                                           "请选择", "未选择", "必选")):
                    return False, 提示
            self.page.wait_for_timeout(120)

        if 提示:
            return False, 提示
        return False, "点击后无任何提示（超时）"

    # -------------------------------------------------- 只检查不提交
    def 检查一次(self, 课程):
        课程号 = 课程["课程号"]
        课序号 = 课程["课序号"]
        实验班 = 课程["实验班课序号"]

        ok, 原因 = self.查询课程(课程号)
        if not ok:
            return f"✘ {原因}"

        probe = self.定位教学班(课序号)
        if probe.get("state") == "already":
            return "✔ 已选上"
        if probe.get("state") != "found":
            return f"✘ 找不到课序号 {课序号}（{probe.get('state')}）"

        # 两种课都会弹窗，所以统一点开看一眼，再点「取消」退出（不提交）
        click = self.page.evaluate(JS_点选择, {"seq": 课序号})
        if click.get("state") != "clicked":
            return f"✘ 点不到「选择」（{click.get('state')}）"

        有弹窗 = False
        t0 = time.time()
        while time.time() - t0 < 4:
            if self.page.evaluate(JS_弹窗).get("state") == "open":
                有弹窗 = True
                break
            self.page.wait_for_timeout(200)

        if not 有弹窗:
            return "⚠ 点「选择」后没有弹窗（可能已直接提交），请回页面确认"

        rows, 有表头 = self.弹窗实验班()
        self.page.evaluate(JS_点弹窗按钮, {"text": "取消"})
        self.page.wait_for_timeout(250)

        if not rows:
            if 有表头:
                return "⚠ 弹窗里有实验班表头但没加载出数据，重跑一次检查"
            if 实验班:
                return (f"⚠ 该课弹窗里没有实验班表（这门课没有实验？），"
                        f"但配置写了实验班 {实验班}，建议删掉该项")
            return "✔ 无实验班（弹窗是确认框），配置正确"

        清单 = "、".join(f"{r['seq']}({r['cap']})" for r in rows)
        if not 实验班:
            return f"⚠ 该课有实验班表，但配置没写；可选：{清单}"
        命中 = [r for r in rows if int(r["seq"]) == int(实验班)]
        if not 命中:
            return f"✘ 弹窗里没有实验班 {实验班}；可选：{清单}"
        return (f"✔ 实验班 {实验班} 存在，当前 {命中[0]['cap']}，"
                f"有空位={命中[0]['hasRoom']}")

    # -------------------------------------------------- 主循环
    def 跑起来(self):
        cfg = self.cfg
        课程表 = cfg["课程"]

        结束 = cfg["结束时间"]
        if 结束 and datetime.now() >= 结束:
            raise SystemExit(f"配置的结束时间 {结束} 已经过了，先改配置再跑。")

        模式 = cfg["模式"]
        间隔 = cfg["轮询间隔秒"]
        日志("=" * 64)
        日志(f"模式 {模式}  轮次间隔 {间隔}s  实验班可替换 {cfg.get('实验班可替换')}")
        限 = cfg.get("每分钟提交次数") or 0
        日志(f"限速 {'off' if 限 <= 0 else f'{限}/{int(cfg.get('限速窗口秒') or 60)}s'}")
        提交模式 = int(cfg.get("提交模式") or 1)
        日志(f"提交模式 {提交模式}（{'满员也提交' if 提交模式 == 1 else '满员跳过'}）")
        日志(f"开始 {cfg.get('开始时间') or '立即'}  结束 {结束 or '不限'}")
        if len(课程表) == 1:
            日志(f"单课程间隔 {cfg.get('单课程查询间隔秒')}s")
        for c in 课程表:
            日志(f"  {c['课程号']}/{c['课序号']}  实验班 {c['实验班课序号'] or '-'}")
        日志("=" * 64)

        with sync_playwright() as p:
            关闭浏览器密码弹窗()
            try:
                ctx = p.chromium.launch_persistent_context(
                    配置目录,
                    headless=False,
                    channel="chrome",
                    viewport={"width": 1500, "height": 950},
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    # 默认是关沙箱，浏览器顶部会挂一条「--no-sandbox 不受支持」警告条，
                    # 打开沙箱就没这条了，也更安全
                    chromium_sandbox=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        # 顺手压掉「保存密码」气泡（Prefs 里也关了，这里是双保险）
                        "--disable-save-password-bubble",
                        "--disable-features=PasswordManagerEnabled,AutofillServerCommunication",
                    ],
                )
            except Exception as e:
                raise SystemExit(f"启动浏览器失败（是否有另一个窗口占用了 {配置目录}？）：{e}")

            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            self.page = page
            page.goto(cfg.get("入口") or 入口, wait_until="domcontentloaded", timeout=60000)

            # 登录：配了账号密码就自动登（掉线会每 1.5 秒重试直到等不起），否则等人工
            if not self.确保登录():
                raise SystemExit("等登录跳转超时，退出。")

            日志("进入轮询")
            self.page.wait_for_timeout(300)
            self.关公告()
            self.切标签()

            if self.检查:
                self.跑检查(课程表)
                self.收尾(ctx, page, 检查=True)
                return

            # 未到选课开放时间：只挂着等，不发任何选课请求
            self.等开始时间(cfg.get("开始时间"))

            self.跑轮询(课程表, 模式, 间隔, 结束)
            self.收尾(ctx, page)

    def 跑检查(self, 课程表):
        日志("-" * 64)
        日志("检查模式：只校验，不提交")
        for c in 课程表:
            日志(f"检查 {c['课程号']} / {c['课序号']} …")
            try:
                结论 = self.检查一次(c)
            except Exception as e:
                结论 = f"✘ 异常：{e}"
            日志(f"  {结论}")
            self.统计[c["课程号"]]["状态"] = 结论
        self.关公告()

    def 页面倒计时(self):
        try:
            return self.page.evaluate(JS_页面倒计时) or {"kind": "none"}
        except Exception:
            return {"kind": "none"}

    def 同步开始时间(self, 静默=False):
        """按页面顶部倒计时校准开始时间，返回校准后的时间（页面没显示开始倒计时则 None）。

        配置的开始时间常常是「大概估的」，比真实开放时间早一截；
        页面那个「距离选课开始还剩 X 天 X 时 X 分 X 秒」才是权威。
        """
        st = self.页面倒计时()
        if st.get("kind") != "start":
            return None
        推算 = datetime.now() + timedelta(seconds=int(st.get("secs") or 0))
        配置 = self.cfg.get("开始时间")
        if not 静默 and 配置:
            差 = abs((推算 - 配置).total_seconds())
            if 差 > 15:
                日志(f"开始时间偏差：配置 {配置:%H:%M:%S}，页面倒计时 "
                     f"{int(st.get('secs') or 0)}s（约 {推算:%H:%M:%S}），按页面校准", "! ")
        elif not 静默:
            日志(f"未配置开始时间，按页面校准为 {推算:%H:%M:%S}", "! ")
        self.cfg["开始时间"] = 推算
        return 推算

    def 关错误框(self):
        try:
            return bool(self.page.evaluate(JS_关错误框))
        except Exception:
            return False

    def 刷新页面状态(self):
        """等开放期间定时刷一次页面，让倒计时/页面时间和服务器保持一致。"""
        try:
            if self.有遮挡():
                self.清障()
        except Exception:
            pass
        try:
            r = self.page.evaluate(JS_点查询, {"text": "查询"})
            if r.get("state") == "clicked":
                self.page.wait_for_timeout(250)
                return True
        except Exception:
            pass
        try:
            self.page.reload(wait_until="domcontentloaded", timeout=30000)
            self.page.wait_for_timeout(400)
            self.关公告()
            return True
        except Exception as e:
            日志(f"  刷新失败：{e}", "» ")
            return False

    def 等开始时间(self, 开始):
        """没到选课开放时间就先挂机；期间每 25 秒刷新一次页面并校准时间。"""
        # 先按页面倒计时校准（配置错/没配都能纠正）
        校准 = self.同步开始时间()
        if 校准:
            开始 = 校准
        if not 开始:
            return

        剩余 = (开始 - datetime.now()).total_seconds()
        if 剩余 <= 0:
            return
        日志(f"等待开放（{开始:%H:%M:%S}），期间不提交，"
             f"每 {int(self.cfg.get('等待刷新间隔秒') or 25)}s 刷新", "⏳ ")

        刷新间隔 = float(self.cfg.get("等待刷新间隔秒") or 25)
        上次报 = -1
        while True:
            剩余 = (开始 - datetime.now()).total_seconds()
            if 剩余 <= 0:
                break
            整分 = int(剩余 // 60)
            if 整分 != 上次报 and (剩余 % 60 < 1 or 上次报 < 0):
                日志(f"  距开始还有 {int(剩余 // 60)} 分 {int(剩余 % 60)} 秒…")
                上次报 = 整分

            睡 = min(刷新间隔, max(0.2, 剩余))
            time.sleep(睡)

            剩余 = (开始 - datetime.now()).total_seconds()
            if 剩余 <= 0:
                break
            # 还没到：刷新一次页面状态，并按页面倒计时重新校准
            self.刷新页面状态()
            新 = self.同步开始时间(静默=True)
            # 只在「页面时间和当前预期差得比较多」时才改，避免页面倒计时没刷新导致越等越久
            if 新 and abs((新 - 开始).total_seconds()) > 120:
                日志(f"  倒计时变化，开始时间改为 {新:%H:%M:%S}", "! ")
                开始 = 新
                self.cfg["开始时间"] = 新
        日志("开放时间到，开始轮询")

    def 跑轮询(self, 课程表, 模式, 间隔, 结束):
        轮次 = 0
        单课程间隔 = float(self.cfg.get("单课程查询间隔秒") or 0.5)
        单课程 = len(课程表) == 1
        while True:
            if 结束 and datetime.now() >= 结束:
                日志(f"到达结束时间 {结束}，停止", "■ ")
                break
            未完成 = [c for c in 课程表
                    if self.统计[c["课程号"]]["状态"] not in ("已选上", "跳过")]
            if not 未完成:
                日志("无待抢课程，结束", "★ ")
                break

            轮次 += 1
            目标 = 未完成[:1] if 模式 == "单曲循环" else 未完成
            日志(f"—— 第 {轮次} 轮，待抢 {len(未完成)} 门："
                 + "、".join(f"{c['课程号']}/{c['课序号']}" for c in 目标))

            等待开放 = False
            for c in 目标:
                if 结束 and datetime.now() >= 结束:
                    break
                统计 = self.统计[c["课程号"]]
                t_one = time.time()
                try:
                    ok, 原因 = self.抢一次(c)
                except Exception as e:
                    日志(f"  异常：{e}", "! ")
                    traceback.print_exc()
                    self.截图(f"异常_{c['课程号']}")
                    ok, 原因 = False, f"异常：{type(e).__name__}"
                耗时 = time.time() - t_one
                统计["提示"] = 原因
                if ok:
                    统计["状态"] = "已选上"
                    统计["连续失败"] = 0
                    日志(f"  ✔ [{c['课程号']}/{c['课序号']}] 成功（{耗时:.1f}s）：{原因}", "★ ")
                    # 选上后页面要重渲染列表，别马上去点它，留一点时间给它
                    self.page.wait_for_timeout(250)
                else:
                    统计["连续失败"] += 1
                    # 「共 0 条」和「课序号对不上」都是配置问题；其它失败不跳过，
                    # 交给下一轮（必要时整页重载）
                    配置问题 = ("共 0 条" in 原因) or ("找不到课序号" in 原因)
                    if "不在轮次开放" in 原因:
                        日志(f"  [{c['课程号']}/{c['课序号']}] 未开放，回到等待")
                        等待开放 = True
                        break
                    if 配置问题:
                        统计["查不到次数"] = 统计.get("查不到次数", 0) + 1
                        if 统计["查不到次数"] >= 6:
                            统计["状态"] = "跳过"
                            日志(f"  ! [{c['课程号']}/{c['课序号']}] 连续 {统计['查不到次数']} 次"
                                 f"都定位不到，判定为配置有误，跳过这门课。", "! ")
                        else:
                            日志(f"  ✘ [{c['课程号']}/{c['课序号']}] 未成功（{耗时:.1f}s）：{原因}")
                    else:
                        日志(f"  ✘ [{c['课程号']}/{c['课序号']}] 未成功（{耗时:.1f}s）：{原因}")

            if 等待开放:
                self.等开始时间(self.cfg.get("开始时间"))
                continue

                # 单门耗时过长 = 页面卡住了，整页重载再继续
                if 耗时 > 12:
                    日志(f"  耗时 {耗时:.1f}s，重载页面", "! ")
                    try:
                        self.回到入口()
                    except Exception:
                        pass

                self.page.wait_for_timeout(int(间隔 * 1000) if 间隔 > 0 else 0)

            self.page.wait_for_timeout(int(间隔 * 1000) if 间隔 > 0 else 0)
            # 只有一门课时放慢节奏：页面有 0.5 秒稳定时间，查询结果更可靠
            if 单课程 and 单课程间隔 > 0:
                self.page.wait_for_timeout(int(单课程间隔 * 1000))

    def 导出弹窗(self, 标记):
        """弹窗结构没解析出来时，把真实 DOM 存下来，便于精确修选择器。"""
        名 = f"弹窗结构_{标记}"
        if 名 in self._已导出:
            return
        self._已导出.add(名)
        try:
            os.makedirs(调试目录, exist_ok=True)
            d = self.page.evaluate(JS_弹窗结构)
            html路径 = os.path.join(调试目录, f"{名}.html")
            with open(html路径, "w", encoding="utf-8") as f:
                f.write(d.get("html") or "<!-- 没抓到弹窗 -->")
            树路径 = os.path.join(调试目录, f"{名}.txt")
            with open(树路径, "w", encoding="utf-8") as f:
                f.write(d.get("tree") or "")
            日志(f"  弹窗结构：{os.path.abspath(html路径)}", "» ")
            日志(f"  弹窗结构树：{os.path.abspath(树路径)}", "» ")
        except Exception as e:
            日志(f"  导出弹窗结构失败：{e}", "! ")

    def 截图(self, 名称):
        try:
            os.makedirs(调试目录, exist_ok=True)
            路径 = os.path.join(调试目录, f"{名称}_{datetime.now().strftime('%H%M%S')}.png")
            self.page.screenshot(path=路径, full_page=False)
            日志(f"  截图：{os.path.abspath(路径)}")
        except Exception:
            pass

    # -------------------------------------------------- 汇总
    def 汇总(self):
        总 = len(self.cfg["课程"])
        成 = sum(1 for c in self.cfg["课程"] if self.统计[c["课程号"]]["状态"] == "已选上")
        跳过 = sum(1 for c in self.cfg["课程"] if self.统计[c["课程号"]]["状态"] == "跳过")
        用时 = int(time.time() - self.起始时刻)
        print()
        print("=" * 78)
        print(" 结果")
        print("=" * 78)
        print(f" {'课程号':<14}{'课序号':<8}{'实验班':<8}{'状态':<10}{'尝试':<6}最后提示")
        print("-" * 78)
        for c in self.cfg["课程"]:
            s = self.统计[c["课程号"]]
            提示 = (s["提示"] or "").replace("\n", " ")[:34]
            print(f" {c['课程号']:<14}{c['课序号']:<8}"
                  f"{(c['实验班课序号'] or '-'):<8}{s['状态']:<10}{s['尝试']:<6}{提示}")
        print("-" * 78)
        print(f" 合计 {总} 门 / 完成 {成} / 未完成 {总 - 成}"
              + (f" / 跳过 {跳过}" if 跳过 else "")
              + f"  用时 {用时 // 3600:02d}:{用时 % 3600 // 60:02d}:{用时 % 60:02d}")
        限 = self.限速.上限
        print(f" 提交 {self.限速.总提交} 次"
              + (f"  限速等待 {self.限速.总等待:.0f}s" if self.限速.总等待 else "")
              + (f"  上限 {限}/{int(self.限速.窗口)}s" if 限 else "  未限速"))
        print("=" * 78)
        return 成, 总

    def 收尾(self, ctx, page, 检查=False):
        成, 总 = self.汇总()
        if 检查:
            print("\n检查完成")
        elif 成 < 总:
            print(f"\n未完成 {总 - 成} 门")
        else:
            print("\n全部完成")
        print("浏览器保持打开，Ctrl+C 结束")
        打印声明(收尾=True)
        try:
            while True:
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    if page.is_closed():
                        break
        except KeyboardInterrupt:
            print("\n已结束脚本，浏览器关闭。")
            try:
                ctx.close()
            except Exception:
                pass


# ------------------------------------------------------------------ 入口
def 探活循环(cfg, 间隔秒=120):
    """每隔一段时间探一次：站点通不通、账号还被不被拒。不提交任何选课。"""
    有账号 = bool(cfg.get("账号") and cfg.get("密码"))
    日志(f"探活：间隔 {间隔秒}s，Ctrl+C 停止")
    if not 有账号:
        日志("未配置账号密码，仅检测站点可达性", "! ")

    with sync_playwright() as p:
        while True:
            # 1) 站点层
            try:
                r = requests.post(接口 + "/now", json={}, timeout=10,
                                  headers={"User-Agent": UA})
                d = r.json().get("data") or {}
                日志(f"站点：正常，在线 {d.get('onlineCount')} 人")
            except Exception as e:
                日志(f"站点：访问失败（{type(e).__name__}）", "! ")

            # 2) 账号层（有账号才测）
            if 有账号:
                ctx = None
                try:
                    ctx = p.chromium.launch(channel="chrome", headless=True)
                    page = ctx.new_page()
                    page.goto(cfg.get("入口") or 入口,
                              wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(1500)
                    bot = 抢课(cfg)
                    bot.page = page
                    if bot.页面状态().get("loggedIn"):
                        日志("会话有效", "✔ ")
                    elif bot.自动登录():
                        日志("登录成功", "✔ ")
                        日志("探活完成，可结束")
                    else:
                        日志("登录失败，下一轮重试", "! ")
                except Exception as e:
                    日志(f"探活异常：{e}", "! ")
                finally:
                    if ctx:
                        try:
                            ctx.close()
                        except Exception:
                            pass

            日志(f"下一轮在 {间隔秒} 秒后…")
            time.sleep(间隔秒)


def main():
    ap = argparse.ArgumentParser(description="选课平台抢课脚本")
    ap.add_argument("--配置", default=配置文件名, help="配置文件路径，默认 config.json")
    ap.add_argument("--检查", action="store_true", help="只校验配置（课程号/课序号/实验班），不提交选课")
    ap.add_argument("--探活", action="store_true", help="只探测站点/账号是否恢复，不提交选课")
    ap.add_argument("--探活间隔", type=float, default=120, help="探活间隔秒，默认 120")
    ap.add_argument("--模式", choices=["单曲循环", "列表循环"], help="覆盖配置里的模式")
    ap.add_argument("--间隔", type=float, help="覆盖轮询间隔秒")
    args = ap.parse_args()

    启用终端颜色()
    打印声明()
    日志(f"xk.py v{版本}")

    try:
        cfg = 载入配置(args.配置)
    except SystemExit:
        打印声明(收尾=True)
        raise
    if args.模式:
        cfg["模式"] = args.模式
    if args.间隔:
        cfg["轮询间隔秒"] = max(0.0, args.间隔)

    日志(f"读入配置 {os.path.abspath(args.配置)}：{len(cfg['课程'])} 门课")

    if args.探活:
        try:
            探活循环(cfg, max(30.0, args.探活间隔))
        except KeyboardInterrupt:
            print("\n探活结束。")
        finally:
            打印声明(收尾=True)
        return

    bot = 抢课(cfg, 检查模式=args.检查)
    try:
        bot.跑起来()
    except SystemExit:
        打印声明(收尾=True)
        raise
    except KeyboardInterrupt:
        print("\n用户中断。")
        try:
            bot.汇总()
        except Exception:
            pass
        打印声明(收尾=True)


if __name__ == "__main__":
    main()
