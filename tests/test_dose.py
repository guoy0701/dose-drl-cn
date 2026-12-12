# -*- coding: utf-8 -*-
"""dose-drl-cn 单元测试。运行：python -m unittest discover -s tests -v"""

import csv
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import drl_tables as T
import dose_drl_cn as D

EXAMPLE = os.path.join(ROOT, 'examples', 'ct_2026.csv')


def gen_rows():
    """按验收规则生成示例数据（与 examples/ct_2026.csv 同规则）。"""
    rows = []
    # CT1 chest：22 条，CTDIvol 10..31，DLP 400..610
    for i in range(22):
        rows.append({'device': 'CT1', 'exam': '胸部平扫', 'age': '40',
                     'date': '2026-%02d-%02d' % (1 + i // 2, (i % 28) + 1),
                     'ctdivol': str(10 + i), 'dlp': str(400 + 10 * i)})
    # CT1 head：25 条，全部 35/500
    for i in range(25):
        rows.append({'device': 'CT1', 'exam': '头颅', 'age': '',
                     'date': '2026-%02d-%02d' % (1 + i // 3, (i % 28) + 1),
                     'ctdivol': '35', 'dlp': '500'})
    # CT2 abdomen：10 条，全部 18/600
    for i in range(10):
        rows.append({'device': 'CT2', 'exam': '腹部', 'age': '',
                     'date': '2026-%02d-15' % (i + 1),
                     'ctdivol': '18', 'dlp': '600'})
    # CT2 儿童头部：20 条，age 3，全部 45/500
    for i in range(20):
        rows.append({'device': 'CT2', 'exam': '头颅', 'age': '3',
                     'date': '2026-%02d-%02d' % (1 + i // 3, (i % 28) + 1),
                     'ctdivol': '45', 'dlp': '500'})
    # 未映射 1 条
    rows.append({'device': 'CT1', 'exam': '甲状腺增强', 'age': '35',
                 'date': '2026-03-10', 'ctdivol': '30', 'dlp': '400'})
    # CT3 chest：Q1、Q2 各 20 条，全部 16/480
    for j in range(40):
        q = j // 20          # 0=Q1 20 条，1=Q2 20 条
        m = j % 20
        month = (1 if q == 0 else 4) + m // 7   # Q1: 1..3 月；Q2: 4..6 月
        day = (m % 28) + 1
        rows.append({'device': 'CT3', 'exam': '胸部平扫', 'age': '',
                     'date': '2026-%02d-%02d' % (month, day),
                     'ctdivol': '16', 'dlp': '480'})
    return rows


FIELDS = ['device', 'exam', 'date', 'age', 'ctdivol', 'dlp']


class TestTables(unittest.TestCase):
    def test_c3_values(self):
        self.assertEqual(T.C3['chest']['p75'], (15, 470))
        self.assertEqual(T.C3['ccta_retro']['p25'], (30, 490))

    def test_c4_values(self):
        self.assertEqual(T.C4['ped_abdomen']['bands'][3], (12, 394))

    def test_c2_values(self):
        self.assertEqual(T.C2['mammo_mlo']['agd']['p75'], 1.90)

    def test_b4_values(self):
        self.assertEqual(T.B4['颅脑'], 0.87)
        self.assertEqual(T.B4['腹盆部'], 1.36)
        self.assertEqual(T.B4['鼻骨'], 0.97)


class TestClassify(unittest.TestCase):
    def setUp(self):
        self.amap = D.build_alias_map({})

    def test_adult(self):
        info = D.classify('头颅', self.amap, None)
        self.assertEqual(info['exam_key'], 'head')
        self.assertEqual(info['p75'], (60, 860))

    def test_pediatric_by_age(self):
        info = D.classify('头颅', self.amap, 3.0)
        self.assertEqual(info['exam_key'], 'ped_head')
        self.assertEqual(info['age_band'], '1-5')
        self.assertEqual(info['p75'], (39, 523))
        self.assertIsNone(info['p25'])

    def test_age15_uses_adult(self):
        info = D.classify('胸部', self.amap, 15.0)
        self.assertEqual(info['exam_key'], 'chest')

    def test_unmapped(self):
        self.assertIsNone(D.classify('甲状腺增强', self.amap, 35.0))

    def test_band_boundaries(self):
        self.assertEqual(D.age_band_index(0), 0)
        self.assertEqual(D.age_band_index(0.9), 0)
        self.assertEqual(D.age_band_index(1), 1)
        self.assertEqual(D.age_band_index(14.9), 3)
        self.assertIsNone(D.age_band_index(15))
        self.assertIsNone(D.age_band_index(None))


class TestReviewYear(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = D.run_review(EXAMPLE, 2026, 'year')

    def _rec(self, device, exam_key):
        hits = [r for r in self.result['records']
                if r['device'] == device and r['exam_key'] == exam_key]
        self.assertEqual(len(hits), 1, '%s/%s' % (device, exam_key))
        return hits[0]

    def test_ct1_chest_exceed(self):
        r = self._rec('CT1', 'chest')
        self.assertEqual(r['n'], 22)
        self.assertEqual(float(r['median_ctdivol']), 20.5)
        self.assertTrue(r['verdict_ctdivol'].startswith('超过'))
        self.assertEqual(float(r['median_dlp']), 505)
        self.assertTrue(r['verdict_dlp'].startswith('超过'))
        self.assertIn('宜≥30', r['note'])

    def test_ct1_head_low(self):
        r = self._rec('CT1', 'head')
        self.assertEqual(r['n'], 25)
        self.assertIn('低于低剂量提示', r['verdict_ctdivol'])
        self.assertIn('低于低剂量提示', r['verdict_dlp'])

    def test_ct2_abdomen_insufficient(self):
        r = self._rec('CT2', 'abdomen')
        self.assertEqual(r['n'], 10)
        self.assertIn('样本不足', r['verdict_ctdivol'])
        self.assertIn('正常', r['verdict_ctdivol'])

    def test_ct2_ped_head(self):
        r = self._rec('CT2', 'ped_head')
        self.assertEqual(r['age_band'], '1-5')
        self.assertEqual(r['drl_ctdivol'], '39')
        self.assertEqual(r['drl_dlp'], '523')
        self.assertTrue(r['verdict_ctdivol'].startswith('超过'))
        self.assertTrue(r['verdict_dlp'].startswith('正常'))

    def test_unmapped(self):
        self.assertIn('甲状腺增强', self.result['unmapped'])

    def test_no_persistent_in_year(self):
        # 年度口径只有一个期间，不存在“连续 2 期”
        self.assertEqual(self.result['persistent'], [])

    def test_yearly_ct3_exceed(self):
        r = self._rec('CT3', 'chest')
        self.assertEqual(r['n'], 40)
        self.assertTrue(r['verdict_ctdivol'].startswith('超过'))
        self.assertTrue(r['verdict_dlp'].startswith('超过'))


class TestReviewQuarter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = D.run_review(EXAMPLE, 2026, 'quarter')

    def test_persistent_ct3_chest(self):
        keys = [(d, g, ek, b) for d, g, ek, b, _ in self.result['persistent']]
        self.assertIn(('CT3', '', 'chest', ''), keys)
        for d, g, ek, b, runs in self.result['persistent']:
            if d == 'CT3':
                self.assertEqual(runs, ['Q1', 'Q2'])


class TestGeneratedDataMatchesExample(unittest.TestCase):
    def test_counts(self):
        tmp = tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False,
                                          encoding='utf-8-sig')
        try:
            w = csv.DictWriter(tmp, fieldnames=FIELDS, extrasaction='ignore')
            w.writeheader()
            for r in gen_rows():
                w.writerow(r)
        finally:
            tmp.close()
        result = D.run_review(tmp.name, 2026, 'year')
        os.unlink(tmp.name)
        recs = result['records']

        def n_of(device, ek):
            return [r['n'] for r in recs
                    if r['device'] == device and r['exam_key'] == ek]

        self.assertEqual(n_of('CT1', 'chest'), [22])
        self.assertEqual(n_of('CT1', 'head'), [25])
        self.assertEqual(n_of('CT2', 'abdomen'), [10])
        self.assertEqual(n_of('CT2', 'ped_head'), [20])
        self.assertIn('甲状腺增强', result['unmapped'])


class TestSsde(unittest.TestCase):
    def test_ssde_factor(self):
        fields, rows = D.run_ssde(EXAMPLE)
        self.assertIn('ssde_wed', fields)
        hits = [r for r in rows if r['exam'] == '胸部平扫']
        self.assertTrue(hits)
        for r in hits:
            self.assertAlmostEqual(float(r['ssde_wed']),
                                   float(r['ctdivol']) * 1.42, places=6)
        # 无系数的项目 ssde_wed 为空
        for r in rows:
            if r['exam'] == '甲状腺增强':
                self.assertEqual(r['ssde_wed'], '')


class TestTemplateAndDrl(unittest.TestCase):
    def test_template_has_header(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            D.cmd_template(argparse_out())
        text = buf.getvalue()
        self.assertIn('device,exam,date', text.splitlines()[0])

    def test_print_tables(self):
        import io
        from contextlib import redirect_stdout
        for t in ('c3', 'c4', 'c2', 'c1', 'b4'):
            buf = io.StringIO()
            with redirect_stdout(buf):
                D.print_table(t)
            self.assertTrue(buf.getvalue().strip())


class argparse_out(object):
    out = None
    table = 'c3'

class TestAliasEdgeCases(unittest.TestCase):
    def test_alias_edge_cases(self):
        import dose_drl_cn as m
        am = m.build_alias_map({})
        cases = [('头部平扫', 40, 'head'), ('头部平扫', 3, 'ped_head'),
                 ('胸部 CT 平扫', 50, 'chest'), ('胸部CT平扫', 8, 'ped_chest'),
                 ('颅脑CTA', 60, 'head_cta'), ('鼻骨', 30, None),
                 ('冠脉CTA', 55, None), ('冠脉CTA（回顾）', 55, 'ccta_retro')]
        for ex, age, exp in cases:
            r = m.classify(ex, am, age)
            self.assertEqual(r['exam_key'] if r else None, exp, ex)


if __name__ == '__main__':
    unittest.main()