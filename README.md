# dose-drl-cn：放射诊断剂量与国家诊断参考水平（DRL）比对工具

把 PACS/RIS 导出的 CTDIvol、DLP 按 WS/T 908—2026 10.1.4.1 做每台设备每项目每年不少于 20 例的中位数与国家 DRL 比对，出季度/年度复核表。

## 依据

WS/T 908—2026《放射诊断实践中放射防护与辐射剂量管理标准》，2026-06-26 发布、2027-01-01 实施，**推荐性**标准。

- 10.1.4.1：医疗机构应每年对每台 CT 设备常用 CT 检查项目进行不少于 20 人次的回顾性剂量评价，取 DRL 表征量数据分布的中位数，与 DRL 值进行比较。
- 10.1.2.4：样本通常至少 20 个成年受检者；透视或 CT 宜 30 个；乳腺摄影宜 50 个；儿童按年龄分组。
- 10.1.4.2～10.1.4.4：持续超过 DRL 应分析原因并采取措施；显著低于 DRL 也应纠正（核查图像质量）；DRL 是调查水平、建议性参考值，不是剂量限值。
- 4.1.3 / 11.3.3：定期（如每季度、每半年或每年）形成剂量报告/统计报表。

内置表格出处：

| 表 | 内容 | 引用来源 |
|---|---|---|
| 表 C.3 | 成人 CT DRL（P25/P50/P75，CTDIvol mGy / DLP mGy·cm） | WS/T 637—2018 |
| 表 C.4 | 儿童 CT P75 DRL（0～<1 / 1～<5 / 5～<10 / 10～<15 岁） | WS/T 851—2025 |
| 表 C.2 | 乳腺数字摄影 DRL（Ka,e 与 AGD，mGy） | WS/T 908—2026 附录 C |
| 表 C.1 | 成人常规 X 射线摄影参考水平（每次摄影入射体表空气比释动能，mGy） | GB 18871—2002（屏片相对感度 200 时的值） |
| 表 B.4 | 成人 SSDE_WED 转换系数 | WS/T 908—2026 附录 B |

注意：表 C.1 是屏片时代数值，原文注“高感度屏片组合数值应减少到 1/2～1/3”，DR 比对仅作参考。

**DRL 不是剂量限值，不用于评价单个病人。**

## 安装与依赖

纯 Python 标准库实现，无第三方依赖，支持 Python 3.8+，直接运行脚本即可。

本工具**不读 DICOM**。常见数据获取方式：从设备的剂量报告页导出 CSV，或从 RIS/PACS 的剂量登记模块导出 CSV；只要列名符合下面要求即可。

## 输入 CSV 列名要求

必需列：`device,exam,date,age,ctdivol,dlp`

- `date`：YYYY-MM-DD，只有落在 `--year` 指定年份的行参与统计。
- `age`：岁，可空（空按成人处理）。
- `ctdivol`：CTDIvol，mGy；`dlp`：DLP，mGy·cm。

可选列：`operator,dept,campus,kae,agd`（前三个配合 `--by` 分组，后两个本工具不解析）。

用 `python dose_drl_cn.py template` 输出模板；`exam` 列先按 `examples/aliases.csv`（列 `alias,key`）映射到项目键，再按内置中文别名匹配（头颅/头部/颅脑平扫→head，胸部/肺部→chest，腹部→abdomen，盆腔→pelvis，冠脉CTA前瞻/前门控→ccta_pro 等）。映射不到的项目列入“未映射项目”清单，不参与比对。

注意：笼统写“冠脉CTA”的不会自动映射——前瞻门控与回顾门控 DRL 不同（CTDIvol 40 vs 60 mGy），请在 aliases.csv 里按本院协议指定 ccta_pro 或 ccta_retro；“鼻骨”不是“鼻窦”，不套鼻窦 DRL。检查名里的“CT”“平扫”和空格会被忽略后再匹配（“胸部 CT 平扫”→胸部），“CTA”不受影响。

## 用法

```bash
# 年度比对（默认 --period year --year 2027），出结果 CSV 和 Markdown 报告
python dose_drl_cn.py review 数据.csv --year 2026 --out 结果.csv --md 报告.md

# 季度比对并按操作者分组
python dose_drl_cn.py review 数据.csv --year 2026 --period quarter --by operator --md 报告.md

# 按表 B.4 给 CSV 加 ssde_wed 列（head×0.87、sinus×0.98、neck×0.99、
# chest×1.42、abdomen/pelvis×1.36；其余项目留空）
python dose_drl_cn.py ssde 数据.csv --out 数据_ssde.csv

# 查内置 DRL 表
python dose_drl_cn.py drl --table c3   # c3|c4|c2|c1|b4

# 输出空 CSV 模板
python dose_drl_cn.py template
```

## 判定口径

- 按 period（年/半年/季）× 设备 × 项目键分组（儿童再乘年龄段；`--by` 可再加一层 operator/dept/campus），每组算 n、CTDIvol 中位数、DLP 中位数（`statistics.median`）。
- 中位数 > P75 → “超过DRL”；有 P25 且中位数 < P25 → “低于低剂量提示水平（核查图像质量）”；否则“正常”。
- n < 20 → 结论前加“样本不足（<20，标准要求≥20）”，仍给出数值；CT 成人 20≤n<30 加注“CT 宜≥30”。
- “持续超过”：同一设备×项目在连续 2 个及以上期间都“超过DRL”，在报告中单列（对应 10.1.4.2）。

## 范围说明

- 年龄段标签 0-1 / 1-5 / 5-10 / 10-15 分别表示 0～<1、1～<5、5～<10、10～<15 岁（左闭右开）。
- **儿童只有 P75，没有 P25 判定**（表 C.4 未给出低剂量提示水平），只判“超过/正常”。
- age 不为空且 <15 且项目为头/胸/腹时自动改用儿童表（ped_head/ped_chest/ped_abdomen）并按年龄段取 P75；≥15 或年龄为空用成人表。
- **review 只做 CT**。乳腺（表 C.2）和常规 X 射线摄影（表 C.1）暂只提供 `drl` 查表，不做自动比对。

## 免责

本工具仅作质控初筛，统计与判定基于导出数据的完整性和项目映射的正确性；结论以医学物理/放射卫生专业人员的判断为准。

## 测试

```bash
python -m unittest discover -s tests -v
```

## 许可

MIT，见 LICENSE。
## 作者

格里灰丝 · [myagilab.com](https://myagilab.com)：做 AI 落地和业务自动化。有问题欢迎提 Issue。
