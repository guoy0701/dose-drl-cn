#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dose-drl-cn：放射诊断剂量与国家诊断参考水平（DRL）年度/季度比对工具。

依据 WS/T 908—2026《放射诊断实践中放射防护与辐射剂量管理标准》10.1.4：
每台 CT 设备常用检查项目每年不少于 20 人次回顾性剂量评价，取中位数与 DRL 比较。

纯 Python 标准库实现，支持 3.8+。子命令：
  review   读 CSV，按 period × 设备 × 项目（× 年龄段 × --by 分组）做 DRL 比对
  ssde     给 CSV 加列 ssde_wed（CTDIvol × 表 B.4 系数）
  drl      打印内置 DRL 表（--table c3|c4|c2|c1|b4）
  template 输出空 CSV 模板
"""

import argparse
import csv
import re
import os
import statistics
import sys
from datetime import datetime

import drl_tables as T

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# 内置中文别名（键一律小写用于查表；值为项目键）
# ---------------------------------------------------------------------------
BASE_ALIAS = {
    '头颅': 'head', '头部': 'head', '颅脑平扫': 'head', '颅脑': 'head',
    'head': 'head', '头颅ct': 'head', '头部平扫': 'head', '头颅平扫': 'head',
    '鼻窦': 'sinus', '副鼻窦': 'sinus', 'sinus': 'sinus',  # 鼻骨不是鼻窦，不映射
    '颈部': 'neck', '颈': 'neck', 'neck': 'neck',
    '胸部': 'chest', '胸部平扫': 'chest', '肺部': 'chest', '肺': 'chest',
    '胸部ct': 'chest', 'chest': 'chest',
    '腹部': 'abdomen', '腹部平扫': 'abdomen', '全腹': 'abdomen',
    '腹部ct': 'abdomen', 'abdomen': 'abdomen',
    '盆腔': 'pelvis', 'pelvis': 'pelvis', '盆部': 'pelvis',
    '腰椎逐层': 'lspine_axial', '腰椎（逐层）': 'lspine_axial', '腰椎轴位': 'lspine_axial',
    '腰椎螺旋': 'lspine_helical', '腰椎（螺旋）': 'lspine_helical',
    '尿路造影': 'ctu', 'cta泌尿系': 'ctu', 'ctu': 'ctu',
    # 笼统的“冠脉CTA”不映射：前瞻/回顾门控 DRL 不同（40 vs 60 mGy），须在 aliases.csv 指定
    '冠脉cta（前瞻）': 'ccta_pro', '冠脉cta前瞻': 'ccta_pro',
    '前门控': 'ccta_pro', '前瞻性冠脉cta': 'ccta_pro',
    '冠脉cta（回顾）': 'ccta_retro', '冠脉cta回顾': 'ccta_retro', '后门控': 'ccta_retro',
    '颅脑cta': 'head_cta', '头cta': 'head_cta',
    '颈部cta': 'neck_cta',
    '胸腹cta': 'chestabd_cta',
}

# 儿童表项目与成人基础项目的对应（年龄 <15 时改用儿童表）
PEDIATRIC_BASE = {'head': 'ped_head', 'chest': 'ped_chest', 'abdomen': 'ped_abdomen'}

# SSDE_WED：项目键 → 表 B.4 部位名
SSDE_REGION = {
    'head': '颅脑', 'sinus': '鼻窦', 'neck': '颈部',
    'chest': '胸部', 'abdomen': '腹盆部', 'pelvis': '腹盆部',
}

PERIOD_SUFFIX = {
    'year': ['Y'],
    'half': ['H1', 'H2'],
    'quarter': ['Q1', 'Q2', 'Q3', 'Q4'],
}

CSV_HEADER = ['device', 'exam', 'date', 'age', 'ctdivol', 'dlp',
              'operator', 'dept', 'campus', 'kae', 'agd']

OUT_COLUMNS = ['period', 'device', 'group', 'exam_key', 'exam_name', 'age_band',
               'n', 'median_ctdivol', 'median_dlp', 'drl_ctdivol', 'drl_dlp',
               'ratio_ctdivol', 'ratio_dlp', 'verdict_ctdivol', 'verdict_dlp', 'note']


def fnum(x):
    """数值格式化：整数不带小数点，其余最多 4 位有效小数并去尾零。"""
    fx = float(x)
    if fx == int(fx):
        return str(int(fx))
    s = '%.4f' % fx
    return s.rstrip('0').rstrip('.')


# ---------------------------------------------------------------------------
# 别名与项目归类
# ---------------------------------------------------------------------------
def load_alias_map(path):
    """读 aliases.csv（列 alias,key），键转小写。文件不存在返回空 dict。"""
    m = {}
    if path and os.path.exists(path):
        with open(path, newline='', encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                a = (r.get('alias') or '').strip()
                k = (r.get('key') or '').strip()
                if a and k:
                    m[a.lower()] = k
    return m


def default_aliases_path(explicit):
    if explicit:
        return explicit
    for cand in (os.path.join(SCRIPT_DIR, 'examples', 'aliases.csv'),
                 os.path.join(os.getcwd(), 'examples', 'aliases.csv'),
                 os.path.join(os.getcwd(), 'aliases.csv')):
        if os.path.exists(cand):
            return cand
    return None


def build_alias_map(user_map):
    m = {k.lower(): v for k, v in BASE_ALIAS.items()}
    m.update({k.lower(): v for k, v in user_map.items()})
    return m


def age_band_index(age):
    """年龄（岁）→ C4 年龄段下标；None 表示不适用儿童表（≥15 或年龄未知）。"""
    if age is None:
        return None
    if age < 1:
        return 0
    if age < 5:
        return 1
    if age < 10:
        return 2
    if age < 15:
        return 3
    return None


def parse_age(s):
    s = (s or '').strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def classify(exam, alias_map, age):
    """把原始检查名归类到某个 DRL 表项。

    返回 dict（exam_key/exam_name/age_band/p25/p75），无法归类返回 None。
    p25/p75 为 (CTDIvol, DLP) 元组；儿童只有 p75（p25=None）。
    """
    raw = (exam or '').strip()
    key = alias_map.get(raw.lower()) or alias_map.get(raw)
    if not key:
        # 兜底：去空格、去“CT”（不动 CTA）、去“平扫”后再查，如“胸部 CT 平扫”→“胸部”
        norm = re.sub(r'ct(?!a)', '', raw.lower().replace(' ', '').replace('\u3000', '')).replace('平扫', '')
        key = alias_map.get(norm)
    if not key:
        return None
    bi = age_band_index(age)
    # 儿童：年龄 <15 的头/胸/腹改走儿童表
    if key in PEDIATRIC_BASE and bi is not None:
        pk = PEDIATRIC_BASE[key]
        e = T.C4[pk]
        return {'exam_key': pk, 'exam_name': e['name'],
                'age_band': T.C4_BAND_LABELS[bi],
                'p25': None, 'p75': e['bands'][bi]}
    if key in T.C4:
        if bi is None:
            return None  # 直接指定儿童项目但年龄未知，无法选段
        e = T.C4[key]
        return {'exam_key': key, 'exam_name': e['name'],
                'age_band': T.C4_BAND_LABELS[bi],
                'p25': None, 'p75': e['bands'][bi]}
    if key in T.C3:
        e = T.C3[key]
        return {'exam_key': key, 'exam_name': e['name'], 'age_band': '',
                'p25': e['p25'], 'p75': e['p75']}
    return None


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
def verdict_for(median, p75_tuple, p25_tuple, idx):
    if median > p75_tuple[idx]:
        return '超过DRL'
    if p25_tuple is not None and median < p25_tuple[idx]:
        return '低于低剂量提示水平（核查图像质量）'
    return '正常'


# ---------------------------------------------------------------------------
# review 核心
# ---------------------------------------------------------------------------
def period_suffix(period, month):
    if period == 'year':
        return 'Y'
    if period == 'half':
        return 'H1' if month <= 6 else 'H2'
    return 'Q%d' % ((month - 1) // 3 + 1)


def period_label(period, year, suf):
    if period == 'year':
        return str(year)
    return '%d-%s' % (year, suf)


def run_review(path, year, period='year', by=None, user_alias=None):
    """读 CSV 做 DRL 比对。返回 dict：records / unmapped / persistent / bad_date。"""
    amap = build_alias_map(load_alias_map(default_aliases_path(user_alias)))
    order = PERIOD_SUFFIX[period]
    groups = {}   # (suf, device, group, exam_key, band) -> [(ct, dlp, info)]
    unmapped = {}
    bad_date = 0

    with open(path, newline='', encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            try:
                dt = datetime.strptime((row.get('date') or '').strip(), '%Y-%m-%d')
            except ValueError:
                bad_date += 1
                continue
            if dt.year != year:
                continue
            info = classify(row.get('exam'), amap, parse_age(row.get('age')))
            if info is None:
                nm = (row.get('exam') or '').strip() or '(空)'
                unmapped[nm] = unmapped.get(nm, 0) + 1
                continue
            try:
                ct = float(str(row.get('ctdivol')).strip())
                dlp = float(str(row.get('dlp')).strip())
            except (TypeError, ValueError):
                continue
            grp = (row.get(by) or '').strip() if by else ''
            gkey = (period_suffix(period, dt.month),
                    (row.get('device') or '').strip(), grp,
                    info['exam_key'], info['age_band'])
            groups.setdefault(gkey, []).append((ct, dlp, info))

    records = []
    exceeded = {}  # (device, grp, exam_key, band) -> {suf: bool}
    for gkey, vals in groups.items():
        suf, device, grp, ek, band = gkey
        info = vals[0][2]
        n = len(vals)
        ct_med = statistics.median(v[0] for v in vals)
        dlp_med = statistics.median(v[1] for v in vals)
        p25, p75 = info['p25'], info['p75']
        vc = verdict_for(ct_med, p75, p25, 0)
        vd = verdict_for(dlp_med, p75, p25, 1)
        notes = []
        if not band and 20 <= n < 30:
            notes.append('CT 宜≥30')
        if n < 20:
            vc = '样本不足（<20，标准要求≥20）；' + vc
            vd = '样本不足（<20，标准要求≥20）；' + vd
        ratio_c = ct_med / p75[0] if p75[0] else 0.0
        ratio_d = dlp_med / p75[1] if p75[1] else 0.0
        records.append({
            'period': period_label(period, year, suf), 'device': device,
            'group': grp, 'exam_key': ek, 'exam_name': info['exam_name'],
            'age_band': band, 'n': n,
            'median_ctdivol': fnum(ct_med), 'median_dlp': fnum(dlp_med),
            'drl_ctdivol': fnum(p75[0]), 'drl_dlp': fnum(p75[1]),
            'ratio_ctdivol': fnum(round(ratio_c, 3)),
            'ratio_dlp': fnum(round(ratio_d, 3)),
            'verdict_ctdivol': vc, 'verdict_dlp': vd,
            'note': '；'.join(notes),
            '_sort': (order.index(suf), device, grp, ek, band),
        })
        exc = vc.startswith('超过') or vd.startswith('超过')
        exceeded.setdefault((device, grp, ek, band), {})[suf] = exc

    records.sort(key=lambda r: r['_sort'])

    persistent = []
    for (device, grp, ek, band), per_suf in exceeded.items():
        present = [s for s in order if s in per_suf]
        run = []
        for s in present:
            if per_suf[s]:
                run.append(s)
            else:
                if len(run) >= 2:
                    persistent.append((device, grp, ek, band, list(run)))
                run = []
        if len(run) >= 2:
            persistent.append((device, grp, ek, band, list(run)))

    for r in records:
        del r['_sort']
    return {'records': records, 'unmapped': unmapped,
            'persistent': persistent, 'bad_date': bad_date}


def write_result_csv(records, out_path):
    with open(out_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=OUT_COLUMNS, extrasaction='ignore')
        w.writeheader()
        for r in records:
            w.writerow(r)


def write_report_md(result, year, period, by, md_path):
    recs = result['records']
    ptxt = {'year': '年度', 'half': '半年', 'quarter': '季度'}[period]
    lines = []
    lines.append('# CT 剂量与国家 DRL 比对报告（%d 年·%s，依据 WS/T 908—2026 10.1.4）' % (year, ptxt))
    lines.append('')
    lines.append('依据 WS/T 908—2026《放射诊断实践中放射防护与辐射剂量管理标准》10.1.4.1：'
                 '每台 CT 设备常用 CT 检查项目每年不少于 20 人次的回顾性剂量评价，'
                 '取 DRL 表征量数据分布的中位数与 DRL 值比较。')
    lines.append('')
    lines.append('统计口径：%s × 设备%s，共 %d 组。' % (ptxt, ' × ' + by if by else '', len(recs)))
    lines.append('')
    if recs:
        head = ['期间', '设备', ('分组(%s)' % by if by else '分组'), '项目', '年龄段', 'n',
                'CTDIvol中位数(mGy)', 'CTDIvol DRL(P75)', '比值', 'CTDIvol判定',
                'DLP中位数(mGy·cm)', 'DLP DRL(P75)', '比值', 'DLP判定', '备注']
        lines.append('| ' + ' | '.join(head) + ' |')
        lines.append('|' + '---|' * len(head))
        for r in recs:
            lines.append('| ' + ' | '.join([
                r['period'], r['device'], r['group'] or '—',
                '%s(%s)' % (r['exam_name'], r['exam_key']), r['age_band'] or '—',
                str(r['n']), r['median_ctdivol'], r['drl_ctdivol'],
                r['ratio_ctdivol'], r['verdict_ctdivol'],
                r['median_dlp'], r['drl_dlp'], r['ratio_dlp'],
                r['verdict_dlp'], r['note'] or '—',
            ]) + ' |')
    else:
        lines.append('（本年无已映射项目的记录）')
    lines.append('')
    lines.append('## 未映射项目')
    lines.append('')
    if result['unmapped']:
        lines.append('下列检查名未在内置别名或 aliases.csv 中找到，未参与比对，请补充别名后重跑：')
        lines.append('')
        for nm, c in sorted(result['unmapped'].items()):
            lines.append('- %s（%d 条）' % (nm, c))
    else:
        lines.append('（无）')
    if result['bad_date']:
        lines.append('')
        lines.append('另有 %d 行日期格式不合法（应为 YYYY-MM-DD），已跳过。' % result['bad_date'])
    lines.append('')
    lines.append('## 持续超过清单（同一设备×项目连续 2 个及以上期间超过 DRL）')
    lines.append('')
    if result['persistent']:
        lines.append('按 10.1.4.2，持续超过 DRL 的应分析原因并采取优化措施：')
        lines.append('')
        nmap = {(r['device'], r['group'], r['exam_key'], r['age_band']): r['exam_name']
                for r in recs}
        for device, grp, ek, band, runs in result['persistent']:
            labels = ', '.join('%d-%s' % (year, s) if period != 'year' else str(year) for s in runs)
            seg = '%s | %s(%s)' % (device, nmap.get((device, grp, ek, band), ek), ek)
            if grp:
                seg += ' | 分组 %s' % grp
            if band:
                seg += ' | %s岁段' % band
            seg += ' | %s 连续 %d 期超过 DRL' % (labels, len(runs))
            lines.append('- ' + seg)
    else:
        lines.append('（无）')
    lines.append('')
    lines.append('> DRL 是调查水平、建议性参考值，不是剂量限值，不用于评价单个病人。')
    lines.append('')
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


# ---------------------------------------------------------------------------
# ssde
# ---------------------------------------------------------------------------
def run_ssde(path, user_alias=None):
    """读 CSV，返回 (原字段名列表, 加 ssde_wed 后的行列表)。"""
    amap = build_alias_map(load_alias_map(default_aliases_path(user_alias)))
    out_rows = []
    fields = None
    with open(path, newline='', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        for row in reader:
            new = dict(row)
            ssde = ''
            info = classify(row.get('exam'), amap, parse_age(row.get('age')))
            if info is not None and info['exam_key'] in SSDE_REGION:
                region = SSDE_REGION[info['exam_key']]
                try:
                    ssde = fnum(round(float(str(row.get('ctdivol')).strip()) * T.B4[region], 4))
                except (TypeError, ValueError):
                    ssde = ''
            new['ssde_wed'] = ssde
            out_rows.append(new)
    if 'ssde_wed' not in fields:
        fields = fields + ['ssde_wed']
    return fields, out_rows


# ---------------------------------------------------------------------------
# drl 查表打印
# ---------------------------------------------------------------------------
def print_table(name):
    if name == 'c3':
        print('表 C.3 成人 CT 诊断参考水平（引自 WS/T 637—2018）'
              '单位：CTDIvol mGy / DLP mGy·cm；三列为 P25 低剂量提示水平 / P50 可达水平 / P75 DRL')
        print('%-14s %-14s %-14s %-14s %-14s' % ('项目键', '中文名', 'P25', 'P50', 'P75(DRL)'))
        for k, e in T.C3.items():
            print('%-14s %-14s %-14s %-14s %-14s' % (
                k, e['name'],
                '%s/%s' % (fnum(e['p25'][0]), fnum(e['p25'][1])),
                '%s/%s' % (fnum(e['p50'][0]), fnum(e['p50'][1])),
                '%s/%s' % (fnum(e['p75'][0]), fnum(e['p75'][1]))))
    elif name == 'c4':
        print('表 C.4 儿童 CT P75 DRL（引自 WS/T 851—2025，只有 P75，无 P25/P50）'
              '单位：CTDIvol mGy / DLP mGy·cm')
        cols = ['0～<1岁', '1～<5岁', '5～<10岁', '10～<15岁']
        print('%-14s %-10s %s' % ('项目键', '中文名', '  '.join(cols)))
        for k, e in T.C4.items():
            cells = '  '.join('%s/%s' % (fnum(b[0]), fnum(b[1])) for b in e['bands'])
            print('%-14s %-10s %s' % (k, e['name'], cells))
    elif name == 'c2':
        print('表 C.2 乳腺数字摄影 DRL（mGy）')
        print('%-12s %-14s %-14s %-14s %-14s' % ('项目键', '指标', 'P25', 'P50', 'P75'))
        for k, e in T.C2.items():
            for metric, label in (('kae', 'Ka,e'), ('agd', 'AGD')):
                m = e[metric]
                print('%-12s %-14s %-14s %-14s %-14s' % (
                    k, '%s(%s)' % (label, e['name']),
                    fnum(m['p25']), fnum(m['p50']), fnum(m['p75'])))
    elif name == 'c1':
        print('表 C.1 成人常规 X 射线摄影参考水平（每次摄影入射体表空气比释动能，mGy，'
              '引自 GB 18871—2002，屏片相对感度 200 时的值）')
        print('注：屏片时代数值，高感度屏片组合数值应减少到 1/2～1/3，DR 比对仅作参考。')
        print('%-14s %-40s %s' % ('项目键', '名称', '参考值(mGy)'))
        for k, nm, v in T.C1:
            print('%-14s %-40s %s' % (k, nm, fnum(v)))
    elif name == 'b4':
        print('表 B.4 成人 SSDE_WED 转换系数（SSDE = CTDIvol × 系数）')
        for region, coef in T.B4.items():
            print('%-8s %s' % (region, fnum(coef)))
    else:
        raise SystemExit('未知的表：%s（可选 c3|c4|c2|c1|b4）' % name)


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def cmd_review(args):
    result = run_review(args.csv, args.year, args.period, args.by, args.aliases)
    recs = result['records']
    if args.out:
        write_result_csv(recs, args.out)
        print('结果已写入 %s（%d 组）' % (args.out, len(recs)))
    if args.md:
        write_report_md(result, args.year, args.period, args.by, args.md)
        print('报告已写入 %s' % args.md)
    if not args.out and not args.md:
        for r in recs:
            print('%s | %s | %s%s | n=%s | CTDIvol %s vs DRL %s：%s | DLP %s vs DRL %s：%s %s' % (
                r['period'], r['device'], r['exam_name'],
                ('/' + r['age_band']) if r['age_band'] else '',
                r['n'], r['median_ctdivol'], r['drl_ctdivol'], r['verdict_ctdivol'],
                r['median_dlp'], r['drl_dlp'], r['verdict_dlp'],
                ('[%s]' % r['note']) if r['note'] else ''))
        if result['unmapped']:
            print('未映射项目：%s' % '、'.join(sorted(result['unmapped'])))
        if result['persistent']:
            nmap = {(r['device'], r['group'], r['exam_key'], r['age_band']): r['exam_name']
                    for r in recs}
            for device, grp, ek, band, runs in result['persistent']:
                print('持续超过：%s %s(%s) %s 连续 %d 期' % (
                    device, nmap.get((device, grp, ek, band), ek), ek,
                    ','.join(runs), len(runs)))
    if not recs and not result['unmapped']:
        print('（%d 年无可用记录）' % args.year)


def cmd_ssde(args):
    fields, rows = run_ssde(args.csv, args.aliases)
    with open(args.out, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    n_ok = sum(1 for r in rows if r.get('ssde_wed'))
    print('已写入 %s：共 %d 行，其中 %d 行计算了 ssde_wed' % (args.out, len(rows), n_ok))


def cmd_drl(args):
    print_table(args.table)


def cmd_template(args):
    header = ','.join(CSV_HEADER)
    demo = [
        'CT1,头颅,2026-01-15,,35,500,操作员A,放射科,本院区,,',
        'CT1,胸部平扫,2026-01-16,40,9,300,操作员A,放射科,本院区,,',
    ]
    text = '\n'.join([header] + demo) + '\n'
    if args.out:
        with open(args.out, 'w', newline='', encoding='utf-8-sig') as f:
            f.write(text)
        print('模板已写入 %s' % args.out)
    else:
        sys.stdout.write(text)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    p = argparse.ArgumentParser(
        prog='dose_drl_cn.py',
        description='按 WS/T 908—2026 10.1.4 做 CT 剂量与国家 DRL 的年度/季度比对（质控初筛）')
    sub = p.add_subparsers(dest='cmd', required=True)

    pr = sub.add_parser('review', help='DRL 比对')
    pr.add_argument('csv', help='输入 CSV（列 device,exam,date,age,ctdivol,dlp[,operator,dept,campus,kae,agd]）')
    pr.add_argument('--year', type=int, default=2027, help='统计年份（默认 2027）')
    pr.add_argument('--period', choices=['year', 'half', 'quarter'], default='year',
                    help='统计期间（默认 year）')
    pr.add_argument('--by', choices=['operator', 'dept', 'campus'], default=None,
                    help='附加一层分组')
    pr.add_argument('--aliases', default=None, help='别名 CSV（列 alias,key），默认自动找 examples/aliases.csv')
    pr.add_argument('--out', default=None, help='结果 CSV 输出路径')
    pr.add_argument('--md', default=None, help='Markdown 报告输出路径')
    pr.set_defaults(func=cmd_review)

    ps = sub.add_parser('ssde', help='按表 B.4 计算 SSDE_WED')
    ps.add_argument('csv')
    ps.add_argument('--out', required=True)
    ps.add_argument('--aliases', default=None)
    ps.set_defaults(func=cmd_ssde)

    pd = sub.add_parser('drl', help='打印内置 DRL 表')
    pd.add_argument('--table', choices=['c3', 'c4', 'c2', 'c1', 'b4'], default='c3')
    pd.set_defaults(func=cmd_drl)

    pt = sub.add_parser('template', help='输出空 CSV 模板')
    pt.add_argument('--out', default=None)
    pt.set_defaults(func=cmd_template)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()