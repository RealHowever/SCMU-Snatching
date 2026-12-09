# -*- coding: utf-8 -*-
"""配置加载：JSONC 注释、示例文件、空模板。"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import xk

通过 = 失败 = 0


def 断言(条件, 名称, 细节=""):
    global 通过, 失败
    if 条件:
        通过 += 1
        print(f"  PASS  {名称}")
    else:
        失败 += 1
        print(f"  FAIL  {名称}  {细节}")


# 1) 示例文件带注释，能被解析
print("[1] config.example.json")
示例 = xk.读配置文本("config.example.json")
断言(示例.get("提交模式") == 2, "示例可解析，提交模式=2", str(示例.get("提交模式")))
断言(示例.get("账号") == "202400000000", "示例账号为占位值", str(示例.get("账号")))
断言(len(示例.get("课程") or []) == 2, "示例含 2 门课", str(len(示例.get("课程") or [])))
断言("//" in io.open("config.example.json", encoding="utf-8").read(), "示例里确实有注释")

# 2) 仓库自带的 config.json 是空模板
print("\n[2] config.json")
空 = xk.读配置文本("config.json")
断言(空.get("账号") == "" and 空.get("密码") == "", "账号密码为空", str(空.get("账号")))
断言(空.get("课程") == [], "课程为空数组", str(空.get("课程")))
断言(空.get("提交模式") == 2, "提交模式默认 2", str(空.get("提交模式")))

# 3) 去注释不影响字符串内容
print("\n[3] 去注释")
文本 = '''{
  // 行注释
  "a": "http://x//y",   // 尾部注释
  "b": "含 /* 星号 */ 的字符串",
  /* 块注释
     多行 */
  "c": 1
}'''
解析 = json.loads(xk.去注释(文本))
断言(解析["a"] == "http://x//y", "字符串里的 // 不被吃掉", 解析["a"])
断言(解析["b"] == "含 /* 星号 */ 的字符串", "字符串里的 /* */ 不被吃掉", 解析["b"])
断言(解析["c"] == 1, "普通字段正常", str(解析["c"]))

# 4) 空课程的配置会明确报错
print("\n[4] 空课程")
try:
    xk.载入配置("config.json")
    断言(False, "空课程应报错", "没有抛异常")
except SystemExit as e:
    断言("课程" in str(e), "提示课程为空", str(e))

# 5) 示例文件走完整加载流程
print("\n[5] 示例完整加载")
cfg = xk.载入配置("config.example.json")
断言(len(cfg["课程"]) == 2 and cfg["课程"][0]["实验班课序号"] == "01",
     "示例能完整载入", str(cfg["课程"][0]))
断言(cfg["开始时间"] is not None, "开始时间解析成功", str(cfg["开始时间"]))

print("\n" + "=" * 50)
print(f"配置测试：{通过} 通过 / {失败} 失败")
print("=" * 50)
sys.exit(0 if 失败 == 0 else 1)
