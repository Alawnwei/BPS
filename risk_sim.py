# -*- coding: utf-8 -*-
"""
risk_sim.py — 百家乐系统风险与策略显著性分析（离线，仅标准库）
--------------------------------------------------
读取系统导出的 JSON（「导出所有数据」：baccarat-data-YYYY-MM-DD.json，
兼容 v2.1 新版导出与 v2.0 旧版导出），输出风险与显著性报告（Markdown）：
  1. 数据概览 + 口径说明
  2. 每策略 Wilson 95% 置信区间 + 精确二项检验 + 置换检验 + BH-FDR 多重比较校正
  3. 蒙特卡洛模拟（bootstrap）：
     A. 平注 1 单位：期末盈亏分位、最大回撤、破产概率、止损触发概率
     B. 真实注码比例（f=betAmount/capital）：期末资金分位、回撤、止损/破产概率
     C. 会话块 bootstrap
     D. 负追(1-2-4) 对照模拟
     E. 缆式对照模拟（系统 19 套 PROGRESSION_REGISTRY + 5 套经典注码法参考）
     F. 观察样本风险指标（profit factor / recovery factor / 方差 / 连败 / 回撤）
  4. 实际盈亏概览
  5. 统计效能（最小可检测优势）
  6. 数据完整性自动检测
  7. 方法
  8. 数学基准：6/8 副牌标准补牌规则的理论概率与庄家优势 + 最终点数分布 + 规则变体对照（默认精确枚举，无抽样误差；
     可用 --shoe-hands N 改用蒙特卡洛模拟交叉验证）
  9. 分层扫描（sweep）：按信心等级 / 注码档位 / 负追枪号 / 双联龙 / 金手指 / 三路结论 / 三路风险等级
     分组输出命中率、Wilson 95%CI、精确二项 p、组内 BH-FDR q、单位均盈
     （庄/闲/和/免佣庄/庄对/闲对/Dragon7/Panda8），同时输出独立文档 math_baseline.md

仅用标准库，无第三方依赖。
用法:
  python risk_sim.py --data baccarat-data.json
  python risk_sim.py --data baccarat-hands-2026-12-16.csv     # 也支持「导出逐手明细 CSV」
  python risk_sim.py --data baccarat-data-2026-09-21.json --iters 10000 --seed 42 --out risk_report.md
"""

import argparse
import json
import math
import os
import random
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime

# 控制台 UTF-8（Windows 下避免中文乱码）
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf8', buffering=1)

Z95 = 1.959964
BANKER_PAYOUT = 0.95  # 庄赢抽水 5%


# ============================================================
# 统计工具
# ============================================================

def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def wilson_ci(k, n, z=Z95):
    """二项比例的 Wilson 置信区间（小样本比正态近似稳）"""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / den
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / den
    return (max(0.0, center - half), min(1.0, center + half))


def binom_pmf(k, n, p):
    if p <= 0.0:
        return 1.0 if k == 0 else 0.0
    if p >= 1.0:
        return 1.0 if k == n else 0.0
    if n > 500:  # 大 n 用对数式，避免 math.comb 转 float 溢出
        logp = (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
                + k * math.log(p) + (n - k) * math.log(1.0 - p))
        return math.exp(logp)
    return math.comb(n, k) * (p ** k) * ((1.0 - p) ** (n - k))


def binom_test_two_sided(k, n, p):
    """精确二项检验（双侧），H0: 胜率 = p；n 很大时改用正态近似避免组合数溢出"""
    if n <= 0:
        return 1.0
    if n > 2000:
        if p <= 0 or p >= 1:
            return 1.0
        z = (k - n * p) / math.sqrt(n * p * (1.0 - p))
        return min(1.0, max(0.0, 2.0 * (1.0 - norm_cdf(abs(z)))))
    d = binom_pmf(k, n, p)
    tot = 0.0
    for i in range(n + 1):
        pi = binom_pmf(i, n, p)
        if pi <= d * (1.0 + 1e-7):
            tot += pi
    return min(1.0, tot)


def bh_qvalues(pvals):
    """Benjamini-Hochberg FDR 校正"""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [0.0] * m
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        val = min(prev, pvals[i] * m / rank)
        q[i] = val
        prev = val
    return q


def percentile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def fmt_pct(x, nd=1):
    return f"{x * 100:.{nd}f}%"


def fmt_num(x, nd=1):
    return f"{x:,.{nd}f}"


# ============================================================
# 数据加载与记录构建
# ============================================================

def extract_sessions(data):
    """completedSessions + （v2.1 导出中的）当前未结束会话"""
    sessions = list(data.get('completedSessions') or [])
    cur_logs = data.get('currentSessionLog') or []
    if cur_logs:
        cur_stats = data.get('currentSessionStats') or {}
        sessions.append({
            'id': 'current',
            'startTime': None,
            'endTime': None,
            'road': data.get('currentRoad') or [],
            'sessionLog': cur_logs,
            'sessionStats': cur_stats,
            'chaseStats': {},
            'initCapital': data.get('initCapital'),
            'finalCapital': data.get('capital'),
            'profitLoss': cur_stats.get('profitLoss', 0),
            'preloadCount': data.get('preloadCount', 0),
            'isLiveMode': True,
            'settings': data.get('settings') or {},
        })
    return sessions


def _csv_bool(v):
    return str(v).strip().lower() in ('true', '1', 'yes', 'y')


def load_from_hands_csv(path):
    """读取由系统「导出逐手明细 CSV」生成的 CSV，还原为与 JSON 导出同构的 dict。
    必需列：actualResult；可选：sessionIdx, sessionFinalCapital, roundIndex, timestamp,
    isPreload, isObservation, strategy, action, confidence, tier, betAmount, profitImpact,
    userFollowed, isUserOverride, strategyHit, gunNumber, bankerPoint, playerPoint,
    bankerDrew, playerDrew, isCustom 等（缺失列按默认值处理）。"""
    import csv as _csv
    sessions_map = {}
    order = []
    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        reader = _csv.DictReader(f)
        for row in reader:
            sid = (row.get('sessionIdx') or '0').strip() or '0'
            if sid not in sessions_map:
                sessions_map[sid] = {'sessionLog': [], 'road': [], 'finalCapital': 0.0, 'id': sid}
                order.append(sid)
            s = sessions_map[sid]
            actual = (row.get('actualResult') or '').strip().upper()
            if not actual:
                continue
            log = {
                'actualResult': actual,
                'isPreload': _csv_bool(row.get('isPreload')),
                'isObservation': _csv_bool(row.get('isObservation')),
                'profitImpact': 0,
            }
            if (row.get('roundIndex') or '').strip() != '':
                try:
                    log['roundIndex'] = int(float(row['roundIndex']))
                except Exception:
                    pass
            if (row.get('timestamp') or '').strip() != '':
                try:
                    log['timestamp'] = int(float(row['timestamp']))
                except Exception:
                    pass
            if (row.get('profitImpact') or '').strip() != '':
                try:
                    log['profitImpact'] = float(row['profitImpact'])
                except Exception:
                    pass
            strat = (row.get('strategy') or '').strip()
            action = (row.get('action') or '').strip().upper()
            if strat or action:
                rec = {'strategy': strat or None, 'action': action or None}
                if (row.get('confidence') or '').strip():
                    rec['confidence'] = row['confidence'].strip()
                if (row.get('tier') or '').strip():
                    rec['tier'] = row['tier'].strip()
                if (row.get('betAmount') or '').strip() != '':
                    try:
                        rec['betAmount'] = float(row['betAmount'])
                    except Exception:
                        pass
                if (row.get('isUserOverride') or '').strip() != '':
                    rec['isUserOverride'] = _csv_bool(row.get('isUserOverride'))
                if (row.get('isCustom') or '').strip() != '':
                    rec['isCustom'] = _csv_bool(row.get('isCustom'))
                log['recommendation'] = rec
            if (row.get('userFollowed') or '').strip() != '':
                log['userFollowed'] = _csv_bool(row.get('userFollowed'))
            if (row.get('strategyHit') or '').strip() != '':
                log['strategyHit'] = _csv_bool(row.get('strategyHit'))
            if (row.get('gunNumber') or '').strip() != '':
                try:
                    log['gunNumber'] = int(float(row['gunNumber']))
                except Exception:
                    pass
            for k in ('bankerPoint', 'playerPoint'):
                if (row.get(k) or '').strip() != '':
                    try:
                        log[k] = int(float(row[k]))
                    except Exception:
                        pass
            for k in ('bankerDrew', 'playerDrew'):
                if (row.get(k) or '').strip() != '':
                    log[k] = _csv_bool(row.get(k))
            s['sessionLog'].append(log)
            s['road'].append(actual)
            if (row.get('sessionFinalCapital') or '').strip() != '':
                try:
                    s['finalCapital'] = float(row['sessionFinalCapital'])
                except Exception:
                    pass
    sessions = []
    for sid in order:
        s = sessions_map[sid]
        s['profitLoss'] = sum((l.get('profitImpact') or 0) for l in s['sessionLog'])
        sessions.append(s)
    data = {'exportVersion': '2.1-csv', 'completedSessions': sessions, 'dailyStats': {}, 'settings': {}}
    return data, sessions


def load_data(path):
    if path.lower().endswith('.csv'):
        return load_from_hands_csv(path)
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    sessions = extract_sessions(data)
    return data, sessions


def build_records(sessions):
    """把每个会话的 sessionLog 摊平成逐手记录，并还原每手开始前的资金 capital_before。

    资金还原：start = finalCapital - sum(profitImpact)，逐手累加并下限截断到 0
    （与 addResult 中 state.capital += profitImpact; if (capital < 0) capital = 0 一致，
    数据中 24 个会话的还原结果与 finalCapital 完全吻合）。
    """
    recs = []
    for si, s in enumerate(sessions):
        logs = s.get('sessionLog', []) or []
        sum_pi = sum((l.get('profitImpact') or 0) for l in logs)
        cap = (s.get('finalCapital') or 0) - sum_pi
        for l in logs:
            pi = l.get('profitImpact') or 0
            r = l.get('recommendation')
            if not isinstance(r, dict):
                r = None
            stake = None
            if r and (r.get('betAmount') or 0) > 0:
                stake = r.get('betAmount')
            elif pi != 0:
                if pi < 0:
                    stake = -pi
                elif l.get('actualResult') == 'B':
                    stake = pi / BANKER_PAYOUT
                else:
                    stake = pi
            recs.append({
                'si': si,
                'round': l.get('roundIndex'),
                'actual': l.get('actualResult'),
                'pi': pi,
                'rec': r,
                'stake': stake,
                'cap_before': cap,
                'preload': bool(l.get('isPreload')),
                'userFollowed': l.get('userFollowed'),
                'gunNumber': l.get('gunNumber'),
                'strategyHit': l.get('strategyHit'),
                'hasStrategyHit': ('strategyHit' in l),
                'isObservation': bool(l.get('isObservation') or (r is None and isinstance(l.get('recommendations'), list))),
                'conditions': l.get('conditions') if isinstance(l.get('conditions'), dict) else {},
            })
            cap = max(0.0, cap + pi)
    return recs


def unit_pl(action, actual):
    """假设按推荐方向平注 1 单位，含庄抽水的净盈亏"""
    if actual == 'T':
        return 0.0
    if action == actual:
        return BANKER_PAYOUT if actual == 'B' else 1.0
    return -1.0


# ============================================================
# 策略显著性检验
# ============================================================

def perm_test_sum(actions, actuals, obs_sum, iters, rng):
    """置换检验：打乱『动作-结果』配对，保留各自边际分布。
    返回双侧 p 值（单侧『策略优于随机』= p_ge）。"""
    n = len(actions)
    cnt_ge = 0
    cnt_le = 0
    for _ in range(iters):
        perm = actuals[:]
        rng.shuffle(perm)
        s = 0.0
        for a, x in zip(actions, perm):
            if a == x:
                s += BANKER_PAYOUT if x == 'B' else 1.0
            else:
                s -= 1.0
        if s >= obs_sum - 1e-9:
            cnt_ge += 1
        if s <= obs_sum + 1e-9:
            cnt_le += 1
    p_ge = (1.0 + cnt_ge) / (iters + 1.0)
    p_le = (1.0 + cnt_le) / (iters + 1.0)
    p_two = min(1.0, 2.0 * min(p_ge, p_le))
    return p_two, p_ge


def evaluate_strategies(recs, iters, rng):
    # 全局非和局中庄的占比（作为『动作与结果无关』时的基准命中概率来源）
    decisive_all = [r for r in recs if r['actual'] in ('B', 'P')]
    q_b = sum(1 for r in decisive_all if r['actual'] == 'B') / max(len(decisive_all), 1)

    by_strat = defaultdict(list)
    for r in recs:
        rec = r['rec']
        if rec is None or r['actual'] == 'T':
            continue
        if rec.get('action') not in ('B', 'P'):
            continue  # 观望类建议（action 为空）不是下注
        name = rec.get('strategy')
        if not name:
            continue
        by_strat[name].append(r)

    rows = []
    for name, items in by_strat.items():
        actions = [r['rec'].get('action') for r in items]
        actuals = [r['actual'] for r in items]
        n = len(items)
        wins = sum(1 for a, x in zip(actions, actuals) if a == x)
        n_b = sum(1 for a in actions if a == 'B')
        n_p = n - n_b
        # 基准命中概率：按该策略自己庄/闲下注比例，乘以牌局实际庄/闲占比
        p0 = (n_b * q_b + n_p * (1.0 - q_b)) / n if n else 0.5
        p_binom = binom_test_two_sided(wins, n, p0)

        pls = [unit_pl(a, x) for a, x in zip(actions, actuals)]
        mean = sum(pls) / n if n else 0.0
        sd = statistics.stdev(pls) if n > 1 else 0.0
        se = sd / math.sqrt(n) if n > 0 else 0.0
        if se > 0:
            z = mean / se
            p_ev = min(1.0, 2.0 * (1.0 - norm_cdf(abs(z))))
        else:
            p_ev = 1.0
        ci_lo, ci_hi = mean - Z95 * se, mean + Z95 * se

        p_perm, p_perm_ge = perm_test_sum(actions, actuals, sum(pls), iters, rng)
        w_lo, w_hi = wilson_ci(wins, n)
        rows.append({
            'name': name, 'n': n, 'wins': wins, 'losses': n - wins,
            'hit': wins / n if n else 0.0, 'w_lo': w_lo, 'w_hi': w_hi,
            'p0': p0, 'p_binom': p_binom,
            'ev': mean, 'ev_lo': ci_lo, 'ev_hi': ci_hi, 'p_ev': p_ev,
            'p_perm': p_perm, 'p_perm_ge': p_perm_ge,
        })

    rows.sort(key=lambda x: -x['n'])
    q_binom = bh_qvalues([r['p_binom'] for r in rows])
    q_perm = bh_qvalues([r['p_perm'] for r in rows])
    q_ev = bh_qvalues([r['p_ev'] for r in rows])
    for r, a, b, c in zip(rows, q_binom, q_perm, q_ev):
        r['q_binom'] = a
        r['q_perm'] = b
        r['q_ev'] = c
        if r['n'] < 30:
            r['verdict'] = '样本不足'
        elif r['q_perm'] < 0.05 and r['ev'] > 0:
            r['verdict'] = '显著为正（FDR 后）'
        elif r['q_perm'] < 0.05 and r['ev'] < 0:
            r['verdict'] = '显著为负（FDR 后）'
        elif min(r['q_binom'], r['q_perm'], r['q_ev']) < 0.05:
            r['verdict'] = '边缘信号（检验不一致）'
        else:
            r['verdict'] = '与随机无显著差异'
    return rows, q_b


# ============================================================
# 分层扫描（sweep）
# ============================================================

CONF_ORDER = ['极高', '高', '中-高', '中', '低', '极低']
THREE_ROAD_RISK_LABEL = {'normal': '正常', 'reduced': '降险(半注)', 'suspended': '暂停', 'weak': '弱'}


def _sweep_bucket_stats(items, q_b):
    actions = [r['rec'].get('action') for r in items]
    actuals = [r['actual'] for r in items]
    n = len(items)
    wins = sum(1 for a, x in zip(actions, actuals) if a == x)
    n_b = sum(1 for a in actions if a == 'B')
    p0 = (n_b * q_b + (n - n_b) * (1.0 - q_b)) / n if n else 0.5
    p = binom_test_two_sided(wins, n, p0)
    wlo, whi = wilson_ci(wins, n)
    ev = sum(unit_pl(a, x) for a, x in zip(actions, actuals)) / n if n else 0.0
    return {'n': n, 'wins': wins, 'losses': n - wins, 'hit': wins / n if n else 0.0,
            'w_lo': wlo, 'w_hi': whi, 'p0': p0, 'p': p, 'ev': ev}


def _extract_three_road_verdict(r):
    tr = (r.get('conditions') or {}).get('threeRoad')
    if not isinstance(tr, dict):
        return None
    v = tr.get('verdict')
    if isinstance(v, dict):
        return v.get('label') or v.get('level') or None
    if isinstance(v, str):
        return v or None
    return None


def _extract_three_road_risk(r):
    tr = (r.get('conditions') or {}).get('threeRoad')
    if not isinstance(tr, dict):
        return None
    lv = tr.get('riskLevel')
    if not lv:
        return None
    return THREE_ROAD_RISK_LABEL.get(str(lv), str(lv))


def evaluate_sweeps(recs, q_b):
    """分层扫描：按 信心等级 / 注码档位 / 负追枪号 / 双联龙 / 金手指 / 三路结论 / 三路风险等级 分组，
    输出每组的命中率、Wilson 95%CI、按押向加权的基准 p0、精确二项检验 p、组内 BH-FDR q、单位均盈、判定。"""
    decisive = [r for r in recs
                if r['rec'] is not None and r['actual'] in ('B', 'P')
                and r['rec'].get('action') in ('B', 'P')]

    def has_cond(r, key):
        return key in (r.get('conditions') or {})

    def getter_confidence(r):
        return r['rec'].get('confidence')

    def getter_tier(r):
        return r['rec'].get('tier')

    def getter_gun(r):
        g = r.get('gunNumber')
        return ('第%s枪' % g) if g is not None else None

    def getter_dd(r):
        if not has_cond(r, 'hasDoubleDragon'):
            return None
        return '双联龙' if r['conditions'].get('hasDoubleDragon') else '无双联龙'

    def getter_gf(r):
        if not has_cond(r, 'hasGoldenFinger'):
            return None
        return '金手指' if r['conditions'].get('hasGoldenFinger') else '无金手指'

    dims_defs = [
        ('confidence', '信心等级', getter_confidence, 'confidence'),
        ('tier', '注码档位(Tier)', getter_tier, 'tier'),
        ('gunNumber', '负追枪号', getter_gun, 'gun'),
        ('hasDoubleDragon', '双联龙条件', getter_dd, 'n'),
        ('hasGoldenFinger', '金手指条件', getter_gf, 'n'),
        ('threeRoadVerdict', '三路结论', _extract_three_road_verdict, 'n'),
        ('threeRoadRisk', '三路风险等级', _extract_three_road_risk, 'n'),
    ]
    out = []
    for key, label, getter, sort_mode in dims_defs:
        buckets = defaultdict(list)
        for r in decisive:
            v = getter(r)
            if v is None or v == '':
                continue
            buckets[str(v)].append(r)
        if not buckets:
            continue
        rows = []
        for val, items in buckets.items():
            row = _sweep_bucket_stats(items, q_b)
            row['bucket'] = val
            rows.append(row)
        qs = bh_qvalues([x['p'] for x in rows])
        for x, q in zip(rows, qs):
            x['q'] = q
            if x['n'] < 30:
                x['verdict'] = '样本不足'
            elif q < 0.05 and x['hit'] > x['p0']:
                x['verdict'] = '显著优于基准'
            elif q < 0.05 and x['hit'] < x['p0']:
                x['verdict'] = '显著劣于基准'
            else:
                x['verdict'] = '无显著差异'
        if sort_mode == 'confidence':
            rows.sort(key=lambda x: CONF_ORDER.index(x['bucket']) if x['bucket'] in CONF_ORDER else 99)
        elif sort_mode == 'tier':
            tier_rank = {'一': 1, '二': 2, '三': 3, '四': 4}
            rows.sort(key=lambda x: (tier_rank.get(x['bucket'][:1], 9), x['bucket']))
        elif sort_mode == 'gun':
            def gun_key(x):
                b = x['bucket'].replace('第', '').replace('枪', '')
                try:
                    return int(b)
                except Exception:
                    return 99
            rows.sort(key=gun_key)
        else:
            rows.sort(key=lambda x: -x['n'])
        out.append({'key': key, 'label': label, 'rows': rows})
    return out


# ============================================================
# 蒙特卡洛模拟
# ============================================================

def sim_flat(unit_returns, horizon, bankroll, iters, rng, stop_frac=0.20):
    """A. 平注 1 单位模拟"""
    finals = []
    dd_pct = []
    peaks = []
    streaks = []
    stop_hands = []
    ruin = 0
    hit_stop = 0
    for _ in range(iters):
        path = rng.choices(unit_returns, k=horizon)
        eq = bankroll
        peak = bankroll
        max_dd = 0.0
        ruined = False
        stopped = False
        stop_hand = 0
        cur_streak = 0
        max_streak = 0
        for h_i, r in enumerate(path, 1):
            eq += r
            if r < 0:
                cur_streak += 1
                if cur_streak > max_streak:
                    max_streak = cur_streak
            else:
                cur_streak = 0
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if eq <= (1.0 - stop_frac) * bankroll:
                if not stopped:
                    stopped = True
                    stop_hand = h_i
            if eq <= 0:
                ruined = True
                eq = 0.0
                break
        finals.append(eq - bankroll)
        dd_pct.append(max_dd)
        peaks.append(peak)
        streaks.append(max_streak)
        stop_hands.append(stop_hand)
        ruin += 1 if ruined else 0
        hit_stop += 1 if stopped else 0
    finals.sort()
    dd_pct.sort()
    peaks.sort()
    streaks.sort()
    stop_valid = sorted(v for v in stop_hands if v > 0)
    return {
        'final_p5': percentile(finals, 0.05),
        'final_p25': percentile(finals, 0.25),
        'final_p50': percentile(finals, 0.50),
        'final_p75': percentile(finals, 0.75),
        'final_p95': percentile(finals, 0.95),
        'final_mean': sum(finals) / len(finals),
        'p_profit': sum(1 for x in finals if x > 0) / len(finals),
        'dd_p50': percentile(dd_pct, 0.50),
        'dd_p95': percentile(dd_pct, 0.95),
        'peak_p50': percentile(peaks, 0.50),
        'peak_p95': percentile(peaks, 0.95),
        'streak_p50': percentile(streaks, 0.50),
        'streak_p95': percentile(streaks, 0.95),
        'stop_hand_med': percentile(stop_valid, 0.50) if stop_valid else None,
        'ruin': ruin / iters,
        'hit_stop': hit_stop / iters,
    }


def sim_session_blocks(session_returns, iters, rng):
    """会话块 bootstrap：重采样『会话级』总盈亏，估计 24 场总结果的分布"""
    n_blocks = len(session_returns)
    totals = []
    for _ in range(iters):
        total = 0.0
        for _ in range(n_blocks):
            total += rng.choice(session_returns)
        totals.append(total)
    totals.sort()
    return {
        'p5': percentile(totals, 0.05),
        'p50': percentile(totals, 0.50),
        'p95': percentile(totals, 0.95),
        'p_profit': sum(1 for x in totals if x > 0) / len(totals),
    }


def sim_fraction(pairs, start_cap, horizon, iters, rng, stop_frac=0.20):
    """B. 真实注码比例模拟：C_{t+1} = C_t * (1 + f_t * r_t)"""
    finals = []
    dd_pct = []
    stop_hands = []
    ruin_hands = []
    ruin = 0
    hit_stop = 0
    for _ in range(iters):
        cap = start_cap
        peak = start_cap
        max_dd = 0.0
        ruined = False
        stopped = False
        stop_hand = 0
        for h_i, (f, r) in enumerate(rng.choices(pairs, k=horizon), 1):
            cap = cap * (1.0 + f * r)
            if cap > peak:
                peak = cap
            dd = (peak - cap) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if cap <= (1.0 - stop_frac) * start_cap:
                if not stopped:
                    stopped = True
                    stop_hand = h_i
            if cap <= 1.0:
                ruined = True
                ruin_hands.append(h_i)
                cap = 0.0
                break
        finals.append(cap)
        dd_pct.append(max_dd)
        stop_hands.append(stop_hand)
        ruin += 1 if ruined else 0
        hit_stop += 1 if stopped else 0
    finals.sort()
    dd_pct.sort()
    stop_valid = sorted(v for v in stop_hands if v > 0)
    ruin_valid = sorted(ruin_hands)
    return {
        'final_p5': percentile(finals, 0.05),
        'final_p25': percentile(finals, 0.25),
        'final_p50': percentile(finals, 0.50),
        'final_p75': percentile(finals, 0.75),
        'final_p95': percentile(finals, 0.95),
        'p_loss': sum(1 for x in finals if x < start_cap) / len(finals),
        'dd_p50': percentile(dd_pct, 0.50),
        'dd_p95': percentile(dd_pct, 0.95),
        'stop_hand_med': percentile(stop_valid, 0.50) if stop_valid else None,
        'ruin_hand_med': percentile(ruin_valid, 0.50) if ruin_valid else None,
        'ruin': ruin / iters,
        'hit_stop': hit_stop / iters,
    }


def sim_progression(p_win, mode, horizon, bankroll, iters, rng):
    """负追对照模拟。mode='flat' 平注 1 单位；mode='martingale' 1-2-4 三枪。"""
    finals = []
    dd_pct = []
    ruin = 0
    for _ in range(iters):
        eq = bankroll
        peak = bankroll
        max_dd = 0.0
        step = 0  # 0=第1枪(1), 1=第2枪(2), 2=第3枪(4)
        for _ in range(horizon):
            bet = 1.0 if mode == 'flat' else float(2 ** step)
            if eq < bet:
                ruin += 1
                eq = 0.0
                break
            if rng.random() < p_win:
                eq += bet
                step = 0
            else:
                eq -= bet
                step = (step + 1) % 3 if mode == 'martingale' else 0
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if eq <= 0:
                ruin += 1
                eq = 0.0
                break
        finals.append(eq)
        dd_pct.append(max_dd)
    finals.sort()
    dd_pct.sort()
    return {
        'ruin': ruin / iters,
        'p50': percentile(finals, 0.50),
        'p5': percentile(finals, 0.05),
        'dd_p50': percentile(dd_pct, 0.50),
        'dd_p95': percentile(dd_pct, 0.95),
    }


# ============================================================
# 系统缆式定义（PROGRESSION_REGISTRY 镜像，来源：index.html）
# ============================================================

PROGRESSIONS_FALLBACK = {
    '两连孖宝缆': {'mode': 'parlay', 'sequence': [1, 1, 2, 2, 3, 4, 5, 6, 7, 9, 13], 'rules': {'parlayPassTarget': 3}},
    '四珠路孖宝缆': {'mode': 'parlay', 'sequence': [1, 1, 1, 2, 2, 3, 4, 5, 8, 10], 'rules': {'parlayPassTarget': 2}},
    '跳龙孖宝缆': {'mode': 'parlay', 'sequence': [1, 2, 3, 4], 'rules': {'parlayPassTarget': 1}},
    '微笑直缆': {'mode': 'martingale', 'sequence': [1, 2, 4, 8], 'rules': {'maxLossStreak': 4}},
    '双跳追踪缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {}},
    '三株分割缆': {'mode': 'martingale', 'sequence': [1, 2, 4, 8], 'rules': {}},
    '庄庄闲控码缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {}},
    '珠盘路直缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {}},
    '三闲打庄缆': {'mode': 'martingale', 'sequence': [1, 1, 3, 6], 'rules': {'maxLossStreak': 4}},
    '六株路楼梯缆': {'mode': 'stair', 'sequence': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 'rules': {'targetProfit': 5}},
    '微笑楼梯缆': {'mode': 'stair', 'sequence': [1, 2, 3, 4, 5], 'rules': {'targetProfit': 15}},
    '天下第一缆': {'mode': 'cycle', 'sequence': [1, 2, 3, 4, 5, 6, 7, 8, 9], 'rules': {'cycleMaxAttempts': 3}},
    '小三直缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {'maxLossStreak': 3}},
    'M型直缆': {'mode': 'martingale', 'sequence': [1, 3], 'rules': {'maxLossStreak': 2}},
    '锯齿直缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {'maxLossStreak': 3}},
    '抛物线直缆': {'mode': 'martingale', 'sequence': [1, 2, 4, 8], 'rules': {'maxLossStreak': 4}},
    '入侵胜进缆': {'mode': 'positive', 'sequence': [1, 3, 2, 4], 'rules': {'completeProfit': 10}},
    '白路直缆': {'mode': 'martingale', 'sequence': [1, 2, 4], 'rules': {'maxLossStreak': 3}},
    '1324微笑缆': {'mode': 'positive', 'sequence': [1, 3, 2, 4], 'rules': {'completeProfit': 10}},
}

MODE_LABEL = {
    'martingale': '负追（输进层/赢归零）',
    'stair': '楼梯（赢退1/输进1）',
    'parlay': '孖宝（两阶段胜进）',
    'cycle': '循环（每层重试N次）',
    'positive': '正序胜进',
    'fibonacci': '斐波那契（输进1/赢退2）',
}

# 经典注码法参考基线（不来自系统 PROGRESSION_REGISTRY，仅用于 §3E 对照）
# 来源思路：adequatica Punto Banco (2025) 的 1M 局策略对比 / anamarijapotokar/Baccarat 的注码法模拟
CLASSIC_PROGRESSIONS = {
    '经典马丁 1-2-4-8': {'mode': 'martingale', 'sequence': [1, 2, 4, 8], 'rules': {}},
    '反马丁(Paroli) 1-2-4': {'mode': 'positive', 'sequence': [1, 2, 4], 'rules': {}},
    "D'Alembert 1→10": {'mode': 'stair', 'sequence': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 'rules': {}},
    '1-3-2-6': {'mode': 'positive', 'sequence': [1, 3, 2, 6], 'rules': {}},
    '斐波那契 1-1-2-3-5-...-89': {'mode': 'fibonacci', 'sequence': [1, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89], 'rules': {}},
}


def load_progressions(html_path=None):
    """优先从同目录 index.html 的 PROGRESSION_REGISTRY 解析缆式定义（与系统保持同步），
    解析失败则使用内置快照。返回 (progressions_dict, source_desc)。"""
    if html_path is None:
        html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
    if html_path and os.path.exists(html_path):
        try:
            with open(html_path, 'r', encoding='utf-8') as f:
                text = f.read()
            start = text.find('PROGRESSION_REGISTRY = {')
            end = text.find('\n};', start) if start != -1 else -1
            if start != -1 and end != -1:
                block = text[start:end]
                pat = re.compile(
                    r"^\s*'([^']+)':\s*\{\s*mode:\s*'([^']+)',\s*sequence:\s*\[([^\]]*)\],\s*"
                    r"totalRisk:\s*\d+,\s*rules:\s*\{([^}]*)\}", re.M)
                out = {}
                for m in pat.finditer(block):
                    name, mode = m.group(1), m.group(2)
                    seq = [int(x) for x in m.group(3).split(',') if x.strip()]
                    rules = {}
                    for k, v in re.findall(r"(\w+):\s*(-?\d+)", m.group(4)):
                        rules[k] = int(v)
                    if seq:
                        out[name] = {'mode': mode, 'sequence': seq, 'rules': rules}
                if len(out) >= 10:
                    return out, f'{os.path.basename(html_path)}（解析到 {len(out)} 套）'
        except Exception:
            pass
    return dict(PROGRESSIONS_FALLBACK), f'内置快照（{len(PROGRESSIONS_FALLBACK)} 套）'


def sim_progression_cfg(cfg, p_win, horizon, bankroll, iters, rng):
    """按系统 ProgressionManager 的状态机模拟一套缆式（固定基码 1 单位）。
    返回破产概率、期末分位、回撤分位、到达破产中位手数。
    注：真实系统中基码按资金比例锁定（0.5%–3%）并有单注上限 15%/20%，此处为「固定基码 1 单位」的裸缆对比。"""
    seq = cfg['sequence']
    mode = cfg['mode']
    max_level = len(seq) - 1
    rules = cfg.get('rules') or {}
    target_profit = rules.get('targetProfit')
    parlay_target = rules.get('parlayPassTarget')
    cycle_max_attempts = rules.get('cycleMaxAttempts') or 3

    finals = []
    dds = []
    peaks = []
    loss_streaks = []
    ruin_hands = []
    ruin_count = 0

    for _ in range(iters):
        eq = float(bankroll)
        peak = eq
        max_dd = 0.0
        level = 0
        phase = 1 if mode == 'parlay' else None
        cycle_attempt = 1
        round_profit = 0.0
        parlay_passes = 0
        ruined = False
        cur_streak = 0
        max_streak = 0
        for h in range(1, horizon + 1):
            bet = seq[level] * (2 if (mode == 'parlay' and phase == 2) else 1)
            if eq < bet:
                ruined = True
                ruin_hands.append(h)
                eq = 0.0
                break
            is_win = rng.random() < p_win
            if is_win:
                cur_streak = 0
            else:
                cur_streak += 1
                if cur_streak > max_streak:
                    max_streak = cur_streak
            if mode == 'martingale':
                if is_win:
                    round_profit += bet
                    level = 0
                else:
                    round_profit -= bet
                    if level >= max_level:
                        level = 0
                        round_profit = 0.0
                    else:
                        level += 1
            elif mode == 'stair':
                if is_win:
                    round_profit += bet
                    level = max(0, level - 1)
                    if target_profit and round_profit >= target_profit:
                        level = 0
                        round_profit = 0.0
                else:
                    round_profit -= bet
                    if level >= max_level:
                        level = 0
                        round_profit = 0.0
                    else:
                        level += 1
            elif mode == 'parlay':
                if phase == 1:
                    if is_win:
                        round_profit += bet
                        phase = 2
                    else:
                        round_profit -= bet
                        phase = 1
                        if level >= max_level:
                            level = 0
                            round_profit = 0.0
                        else:
                            level += 1
                else:
                    if is_win:
                        round_profit += bet  # bet 已翻倍
                        parlay_passes += 1
                        level = 0
                        phase = 1
                        if parlay_target and parlay_passes >= parlay_target:
                            round_profit = 0.0
                    else:
                        round_profit -= bet
                        phase = 1
                        if level >= max_level:
                            level = 0
                            round_profit = 0.0
                        else:
                            level += 1
            elif mode == 'cycle':
                if is_win:
                    round_profit += bet
                    if level >= max_level:
                        level = 0
                        cycle_attempt = 1
                        round_profit = 0.0
                    else:
                        level += 1
                        cycle_attempt = 1
                else:
                    round_profit -= bet
                    cycle_attempt += 1
                    if cycle_attempt > cycle_max_attempts:
                        if level >= max_level:
                            level = 0
                            cycle_attempt = 1
                            round_profit = 0.0
                        else:
                            level += 1
                            cycle_attempt = 1
            elif mode == 'positive':
                if is_win:
                    round_profit += bet
                    if level >= max_level:
                        level = 0
                        round_profit = 0.0
                    else:
                        level += 1
                else:
                    round_profit -= bet
                    level = 0
            elif mode == 'fibonacci':
                # 斐波那契：输 → 进 1 档；赢 → 退 2 档；超过序列上限视为断缆归零
                if is_win:
                    round_profit += bet
                    level = max(0, level - 2)
                else:
                    round_profit -= bet
                    if level >= max_level:
                        level = 0
                        round_profit = 0.0
                    else:
                        level += 1
            eq += bet if is_win else -bet
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if eq <= 0:
                ruined = True
                ruin_hands.append(h)
                eq = 0.0
                break
        if ruined:
            ruin_count += 1
        finals.append(eq)
        dds.append(max_dd)
        peaks.append(peak)
        loss_streaks.append(max_streak)

    p_profit = sum(1 for x in finals if x > bankroll) / iters
    finals.sort()
    dds.sort()
    peaks.sort()
    loss_streaks.sort()
    ruin_hands.sort()
    return {
        'ruin': ruin_count / iters,
        'p50': percentile(finals, 0.50),
        'p5': percentile(finals, 0.05),
        'dd_p50': percentile(dds, 0.50),
        'dd_p95': percentile(dds, 0.95),
        'p_profit': p_profit,
        'peak_p50': percentile(peaks, 0.50),
        'peak_p95': percentile(peaks, 0.95),
        'ls_p50': percentile(loss_streaks, 0.50),
        'ls_p95': percentile(loss_streaks, 0.95),
        'ruin_hand_med': percentile(ruin_hands, 0.50) if ruin_hands else None,
        'ruin_hand_mean': (sum(ruin_hands) / len(ruin_hands)) if ruin_hands else None,
        'mean_final': sum(finals) / len(finals),
    }


# ============================================================
# 观察样本风险指标
# ============================================================

def observed_risk_metrics(unit_returns):
    """基于观察到的单位收益序列（平注 1 单位，含庄抽水）的风险指标"""
    n = len(unit_returns)
    if n == 0:
        return None
    wins = [x for x in unit_returns if x > 0]
    losses = [x for x in unit_returns if x < 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    net = sum(unit_returns)
    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    peak_at_dd = 0.0
    trough_at_dd = 0.0
    max_dd_at = 0
    for i, x in enumerate(unit_returns, 1):
        eq += x
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd
            max_dd_at = i
            peak_at_dd = peak
            trough_at_dd = eq
    streak = 0
    longest = 0
    for x in unit_returns:
        if x < 0:
            streak += 1
            if streak > longest:
                longest = streak
        else:
            streak = 0
    var = statistics.variance(unit_returns) if n > 1 else 0.0
    return {
        'n': n,
        'net': net,
        'mean': net / n,
        'gross_win': gross_win,
        'gross_loss': gross_loss,
        'profit_factor': (gross_win / gross_loss) if gross_loss > 0 else float('inf'),
        'max_dd': max_dd,
        'peak_at_dd': peak_at_dd,
        'trough_at_dd': trough_at_dd,
        'max_dd_at': max_dd_at,
        'recovery_factor': (net / max_dd) if max_dd > 0 else float('inf'),
        'longest_loss_streak': longest,
        'variance': var,
        'std': math.sqrt(var),
    }


# ============================================================
# 数学基准：8 副牌标准补牌规则模拟（理论概率与庄家优势）
# ============================================================

def simulate_math_baseline(hands, rng, decks=8):
    """8 副牌（416 张）标准补牌规则蒙特卡洛模拟，计算主要投注与边注的理论概率/庄家优势。
    口径：
      - 对子：前两张牌牌面完全相同（13 种牌面：A,2..9,10,J,Q,K 互不相同），赔 11:1
      - Dragon7：庄以 3 张牌组成 7 点获胜，赔 40:1
      - Panda8：闲以 3 张牌组成 8 点获胜，赔 25:1
      - 免佣庄（Super 6 / Punto 2000）：庄胜赔 1:1，但庄以 6 点获胜（任意牌数）只赔 0.5
      - 和局 8:1；庄（标准）赔 0.95；闲赔 1:1
      - 不模拟切牌丢弃（打满整靴再洗），对概率的影响可忽略
      - decks: 牌副数（默认 8；6 副亦可）
    """
    if hands <= 0:
        return None
    card_value = [1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 0, 0, 0]  # 13 种牌面 → 百家乐点数（10/J/Q/K=0）
    shoe = []
    for r in range(13):
        shoe.extend([r] * (4 * decks))  # decks 副 × 4 张/牌面
    deck_size = len(shoe)
    pos = deck_size
    dealt = 0
    counts = {k: 0 for k in ('B', 'P', 'T', 'bPair', 'pPair', 'dragon7', 'panda8', 'bwin6', 'n')}
    while dealt < hands:
        if deck_size - pos < 6:
            rng.shuffle(shoe)
            pos = 0
        p1 = shoe[pos]
        p2 = shoe[pos + 1]
        b1 = shoe[pos + 2]
        b2 = shoe[pos + 3]
        pos += 4
        pv = (card_value[p1] + card_value[p2]) % 10
        bv = (card_value[b1] + card_value[b2]) % 10
        p_pair = (p1 == p2)
        b_pair = (b1 == b2)
        pt, bt = pv, bv
        p_drew = False
        b_drew = False
        if pv < 8 and bv < 8:  # 双方均非例牌
            p3v = None
            if pv <= 5:
                p3v = card_value[shoe[pos]]
                pos += 1
                p_drew = True
                pt = (pv + p3v) % 10
            if not p_drew:
                if bv <= 5:
                    bt = (bv + card_value[shoe[pos]]) % 10
                    pos += 1
                    b_drew = True
            else:
                draw_b = False
                if bv <= 2:
                    draw_b = True
                elif bv == 3:
                    draw_b = (p3v != 8)
                elif bv == 4:
                    draw_b = (2 <= p3v <= 7)
                elif bv == 5:
                    draw_b = (4 <= p3v <= 7)
                elif bv == 6:
                    draw_b = (p3v == 6 or p3v == 7)
                if draw_b:
                    bt = (bv + card_value[shoe[pos]]) % 10
                    pos += 1
                    b_drew = True
        counts['n'] += 1
        if pt == bt:
            counts['T'] += 1
        elif bt > pt:
            counts['B'] += 1
        else:
            counts['P'] += 1
        if b_pair:
            counts['bPair'] += 1
        if p_pair:
            counts['pPair'] += 1
        if bt > pt and b_drew and bt == 7:
            counts['dragon7'] += 1
        if pt > bt and p_drew and pt == 8:
            counts['panda8'] += 1
        if bt > pt and bt == 6:
            counts['bwin6'] += 1  # 庄以 6 点获胜（任意牌数）→ Super 6 只赔 0.5
        dealt += 1

    n = counts['n']

    def pr(key):
        return counts[key] / n

    raw = {k: pr(k) for k in ('B', 'P', 'T', 'bPair', 'pPair', 'dragon7', 'panda8', 'bwin6')}
    se = 100.0 * math.sqrt(max(raw['B'] * (1 - raw['B']), 0.0001) / n)
    res = _build_math_result(raw, 'monte_carlo', hands=n, se_pct=se)
    res['decks'] = decks
    return res


def _build_math_result(raw, method, hands=None, se_pct=0.0):
    """由原始概率字典组装主注/边注表格行（精确枚举与蒙特卡洛共用）"""
    pB, pP, pT = raw['B'], raw['P'], raw['T']
    pBP, pPP = raw['bPair'], raw['pPair']
    pD7, pP8, pB6 = raw['dragon7'], raw['panda8'], raw['bwin6']
    main_rows = [
        {'name': '庄（5% 佣金）', 'payout': '1:0.95', 'prob': pB, 'prob_label': '庄胜（和局退回）',
         'ev': 0.95 * pB - pP, 'breakeven': 1.0 / 1.95},
        {'name': '闲', 'payout': '1:1', 'prob': pP, 'prob_label': '闲胜（和局退回）',
         'ev': pP - pB, 'breakeven': 0.5},
        {'name': '和', 'payout': '8:1', 'prob': pT, 'prob_label': '和局',
         'ev': 9.0 * pT - 1.0, 'breakeven': 1.0 / 9.0},
        {'name': '免佣庄（Super 6：6 点胜赔 0.5）', 'payout': '1:1（庄 6 点胜赔 0.5）', 'prob': pB,
         'prob_label': '庄胜（其中庄 6 点胜 %.2f%%）' % (pB6 * 100),
         'ev': pB - pP - 0.5 * pB6, 'breakeven': None},
    ]
    side_rows = [
        {'name': '庄对', 'payout': 11, 'prob': pBP, 'ev': 12.0 * pBP - 1.0, 'breakeven': 1.0 / 12.0},
        {'name': '闲对', 'payout': 11, 'prob': pPP, 'ev': 12.0 * pPP - 1.0, 'breakeven': 1.0 / 12.0},
        {'name': '龙 7（Dragon7）', 'payout': 40, 'prob': pD7, 'ev': 41.0 * pD7 - 1.0, 'breakeven': 1.0 / 41.0},
        {'name': '熊 8（Panda8）', 'payout': 25, 'prob': pP8, 'ev': 26.0 * pP8 - 1.0, 'breakeven': 1.0 / 26.0},
    ]
    for r in main_rows:
        r['house_edge'] = -r['ev']
    for r in side_rows:
        r['house_edge'] = -r['ev']
    return {
        'method': method,
        'hands': hands,
        'se_pct': se_pct,
        'main': main_rows,
        'side': side_rows,
        'raw': raw,
    }


def exact_math_baseline(decks=8):
    """8/6 副牌标准补牌规则的**精确概率**（穷举所有点数组合并按无放回超几何概率加权，非模拟、无抽样误差）。
    对子概率用解析式：13 × C(4×decks, 2) / C(52×decks, 2)。其余口径同 simulate_math_baseline。"""
    per_rank = 4 * decks               # 每种牌面（13 种）的张数
    total = 52 * decks                 # 总张数
    base = [0] * 10
    base[0] = 4 * per_rank             # 10/J/Q/K 四种牌面同算 0 点
    for v in range(1, 10):
        base[v] = per_rank
    acc = {'B': 0.0, 'P': 0.0, 'T': 0.0, 'dragon7': 0.0, 'panda8': 0.0, 'bwin6': 0.0}
    final_pt = {'B': [0.0] * 10, 'P': [0.0] * 10}   # 最终点数分布（庄/闲，占全部手）
    win_pt = {'B': [0.0] * 10, 'P': [0.0] * 10}     # 庄胜时庄点数 / 闲胜时闲点数（占全部手）

    def acc_outcome(q, pt, bt, p_drew, b_drew):
        final_pt['B'][bt] += q
        final_pt['P'][pt] += q
        if pt == bt:
            acc['T'] += q
        elif bt > pt:
            acc['B'] += q
            win_pt['B'][bt] += q
            if b_drew and bt == 7:
                acc['dragon7'] += q
            if bt == 6:
                acc['bwin6'] += q
        else:
            acc['P'] += q
            win_pt['P'][pt] += q
            if p_drew and pt == 8:
                acc['panda8'] += q

    cnt = base[:]
    for p1 in range(10):
        q1 = cnt[p1] / float(total)
        if q1 <= 0:
            continue
        cnt[p1] -= 1
        for p2 in range(10):
            q2 = cnt[p2] / float(total - 1)
            if q2 <= 0:
                continue
            cnt[p2] -= 1
            pv = (p1 + p2) % 10
            q12 = q1 * q2
            for b1 in range(10):
                q3 = cnt[b1] / float(total - 2)
                if q3 <= 0:
                    continue
                cnt[b1] -= 1
                for b2 in range(10):
                    q4 = cnt[b2] / float(total - 3)
                    if q4 <= 0:
                        continue
                    cnt[b2] -= 1
                    q0 = q12 * q3 * q4
                    bv = (b1 + b2) % 10
                    if pv < 8 and bv < 8:
                        if pv <= 5:
                            for p3 in range(10):
                                q5 = cnt[p3] / float(total - 4)
                                if q5 <= 0:
                                    continue
                                cnt[p3] -= 1
                                pt = (pv + p3) % 10
                                draw_b = (bv <= 2 or (bv == 3 and p3 != 8) or
                                          (bv == 4 and 2 <= p3 <= 7) or (bv == 5 and 4 <= p3 <= 7) or
                                          (bv == 6 and (p3 == 6 or p3 == 7)))
                                q05 = q0 * q5
                                if draw_b:
                                    for b3 in range(10):
                                        q6 = cnt[b3] / float(total - 5)
                                        if q6 <= 0:
                                            continue
                                        acc_outcome(q05 * q6, pt, (bv + b3) % 10, True, True)
                                else:
                                    acc_outcome(q05, pt, bv, True, False)
                                cnt[p3] += 1
                        elif bv <= 5:
                            for b3 in range(10):
                                q5 = cnt[b3] / float(total - 4)
                                if q5 <= 0:
                                    continue
                                acc_outcome(q0 * q5, pv, (bv + b3) % 10, False, True)
                        else:
                            acc_outcome(q0, pv, bv, False, False)
                    else:
                        acc_outcome(q0, pv, bv, False, False)
                    cnt[b2] += 1
                cnt[b1] += 1
            cnt[p2] += 1
        cnt[p1] += 1

    pair_p = 13.0 * (per_rank * (per_rank - 1) / 2.0) / (total * (total - 1) / 2.0)
    raw = {
        'B': acc['B'], 'P': acc['P'], 'T': acc['T'],
        'bPair': pair_p, 'pPair': pair_p,
        'dragon7': acc['dragon7'], 'panda8': acc['panda8'], 'bwin6': acc['bwin6'],
    }
    res = _build_math_result(raw, 'exact')
    res['decks'] = decks
    res['distributions'] = {
        'finalB': final_pt['B'], 'finalP': final_pt['P'],
        'winPointB': win_pt['B'], 'winPointP': win_pt['P'],
    }
    return res


def build_rule_variants(exact_by_decks):
    """由各牌副数的精确概率派生「规则变体」对照行：
    标准庄 5% 佣 vs 免佣 Super 6（庄 6 点胜赔 0.5），6 / 8 副牌。
    来源思路：xsgu/baccaratsim 的可配置规则模拟（牌副数、佣金、边注赔率）。"""
    rows = []
    for decks in sorted(exact_by_decks.keys()):
        raw = exact_by_decks[decks]['raw']
        pB, pP, pT = raw['B'], raw['P'], raw['T']
        pBP, pD7, pP8, pB6 = raw['bPair'], raw['dragon7'], raw['panda8'], raw['bwin6']
        base = {
            'pB': pB, 'pP': pP, 'pT': pT,
            'edge_player': pB - pP,
            'edge_tie': 1.0 - 9.0 * pT,
            'edge_pair': 1.0 - 12.0 * pBP,
            'edge_d7': 1.0 - 41.0 * pD7,
            'edge_p8': 1.0 - 26.0 * pP8,
        }
        rows.append(dict(base, rule=f'{decks} 副 · 标准（庄 5% 佣）', edge_banker=-(0.95 * pB - pP)))
        rows.append(dict(base, rule=f'{decks} 副 · 免佣 Super 6（庄 6 点胜赔 0.5）', edge_banker=-(pB - pP - 0.5 * pB6)))
    return rows


def math_variant_lines(variants, heading_prefix='##'):
    """规则变体对照表（math_baseline.md 与 risk_report §8 共用）"""
    L = []
    add = L.append
    add(f'{heading_prefix} 规则变体对照（精确枚举：6 / 8 副牌 × 标准 / 免佣 Super 6）')
    add('')
    add('| 规则 | 庄胜率 | 闲胜率 | 和胜率 | 庄注庄家优势 | 闲注 | 和(8:1) | 庄/闲对(11:1) | 龙7(40:1) | 熊8(25:1) |')
    add('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for v in variants:
        add('| {rule} | {pb} | {pp} | {pt} | {eb} | {ep} | {et} | {epair} | {ed7} | {ep8} |'.format(
            rule=v['rule'], pb=fmt_pct(v['pB'], 2), pp=fmt_pct(v['pP'], 2), pt=fmt_pct(v['pT'], 2),
            eb=fmt_pct(v['edge_banker'], 2), ep=fmt_pct(v['edge_player'], 2), et=fmt_pct(v['edge_tie'], 2),
            epair=fmt_pct(v['edge_pair'], 2), ed7=fmt_pct(v['edge_d7'], 2), ep8=fmt_pct(v['edge_p8'], 2)))
    add('')
    add('> 闲 / 和 / 边注的庄家优势只取决于牌副数；庄注优势取决于佣金规则（标准 5% 佣 vs 免佣 Super 6 的庄 6 点胜赔 0.5）。'
        '6 副与 8 副的差异很小（庄/闲/和 < 0.08pp；对子差异约 0.9pp）。')
    add('')
    return L

def math_distribution_lines(mb, heading_prefix='###'):
    """最终点数分布明细（精确枚举；来自 exact_math_baseline 的 distributions）"""
    dist = mb.get('distributions') if mb else None
    if not dist:
        return []
    decks = mb.get('decks', 8)
    L = []
    add = L.append
    add(f'{heading_prefix} 最终点数分布（{decks} 副牌精确枚举，占全部手比例）')
    add('')
    add('| 点数 | 庄最终点数 | 闲最终点数 | 庄胜时庄点数 | 闲胜时闲点数 |')
    add('|---:|---:|---:|---:|---:|')
    for pt in range(10):
        add(f'| {pt} | {fmt_pct(dist["finalB"][pt], 2)} | {fmt_pct(dist["finalP"][pt], 2)} | '
            f'{fmt_pct(dist["winPointB"][pt], 2)} | {fmt_pct(dist["winPointP"][pt], 2)} |')
    add('')
    b6 = dist['winPointB'][6]
    add(f'> 庄最终点数 0–9 之和 = 100%；庄胜时庄点数之和 = 庄胜率；其中「庄以 6 点获胜」占全部手 {fmt_pct(b6, 2)}'
        '（Super 6 免佣规则只对这部分降为赔 0.5）。点数分布反映「庄/闲各自最容易停在哪些点」'
        '（例牌 8/9 点直接停牌，0–5 点更易补牌改变）。')
    add('')
    return L


def math_baseline_lines(mb, heading_prefix='##'):
    """把数学基准结果渲染成 Markdown 行列表（risk_report §8 与 math_baseline.md 共用）"""
    L = []
    add = L.append
    decks = mb.get('decks', 8)
    if mb.get('method') == 'exact':
        mdesc = f'精确枚举 {decks} 副牌全部点数组合，无抽样误差'
        pcol = '精确概率'
    else:
        mdesc = f'模拟 {mb["hands"]:,} 手（{decks} 副牌）'
        pcol = '模拟概率'
    add(f'{heading_prefix} 主注：理论胜率与庄家优势（{decks} 副牌标准补牌规则 · {mdesc}）')
    add('')
    add(f'| 投注 | 赔率 | {pcol} | 每 1 手期望 EV | 庄家优势 | 盈亏平衡胜率 |')
    add('|---|---|---:|---:|---:|---:|')
    for r in mb['main']:
        be = fmt_pct(r['breakeven'], 2) if r['breakeven'] is not None else '—'
        add(f'| {r["name"]} | {r["payout"]} | {fmt_pct(r["prob"], 2)}<br><span style="font-size:11px;color:#888;">{r["prob_label"]}</span> | '
            f'{r["ev"]:+.4f} | {fmt_pct(r["house_edge"], 2)} | {be} |')
    add('')
    add(f'{heading_prefix} 边注：理论概率与庄家优势（{mdesc}）')
    add('')
    add(f'| 边注 | 赔率 | {pcol} | 每 1 手期望 EV | 庄家优势 | 盈亏平衡概率 |')
    add('|---|---:|---:|---:|---:|---:|')
    for r in mb['side']:
        add(f'| {r["name"]} | {r["payout"]}:1 | {fmt_pct(r["prob"], 2)} | {r["ev"]:+.4f} | '
            f'{fmt_pct(r["house_edge"], 2)} | {fmt_pct(r["breakeven"], 2)} |')
    add('')
    return L


def build_math_baseline_md(mb, args):
    """生成独立的 math_baseline.md 文档"""
    L = []
    add = L.append
    add('# 百家乐数学基准（8 副牌 · 标准补牌规则）')
    add('')
    add(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    if mb.get('method') == 'exact':
        add('- 方法: 8 副牌（416 张）标准补牌规则，穷举所有点数组合并按无放回超几何概率加权（**精确值**，无抽样误差）；'
            '对子概率用解析式 13×C(32,2)/C(416,2)')
        add('- 样本量: 不适用（精确枚举；可用 `--shoe-hands N` 改用蒙特卡洛模拟做交叉验证）')
    else:
        add('- 方法: 8 副牌（416 张）靴，标准补牌规则，打满整靴后重洗（不模拟切牌丢弃）')
        add(f'- 样本量: {mb["hands"]:,} 手；庄胜概率模拟标准误 ≈ ±{mb["se_pct"]:.3f}%（95%CI 约 ±{Z95 * mb["se_pct"]:.3f}%）')
    add('- 说明: 本文件由 `risk_sim.py` 自动生成，仅作数学参考，不构成任何投注建议。')
    add('')
    L.extend(math_baseline_lines(mb, '##'))
    if mb.get('distributions'):
        L.extend(math_distribution_lines(mb, '##'))
    if mb.get('variants'):
        L.extend(math_variant_lines(mb['variants'], '##'))
    add('## 口径定义')
    add('')
    add('- **庄（5% 佣金）**：庄胜赔 0.95（和局退回本金）；**闲**：闲胜赔 1；**和**：和局赔 8:1。')
    add('- **免佣庄（Super 6 / Punto 2000）**：庄胜赔 1:1，但庄以 6 点获胜（任意牌数）只赔 0.5。'
        '（EZ Baccarat 是另一种变体：庄以三张牌 7 点获胜改判和局，并另设 Dragon7/Panda8 边注，此处不采用该规则。）')
    add('- **庄对 / 闲对**：前两张牌**牌面完全相同**（A,2..9,10,J,Q,K 互不相同，即 13 种牌面），赔 11:1。'
        '若桌规把 10/J/Q/K 视为同一种「公仔对」，概率会不同，请以该桌规则为准。')
    add('- **龙 7（Dragon7）**：庄以 3 张牌组成 7 点获胜，赔 40:1。')
    add('- **熊 8（Panda8）**：闲以 3 张牌组成 8 点获胜，赔 25:1。')
    add('- **盈亏平衡胜率/概率** = 1 / (1 + 净赔率)；概率高于该线才有正期望。')
    add('- 参考对照：公开标准值（8 副牌精确理论）为 庄胜 45.86% / 闲胜 44.62% / 和 9.52%（庄 −1.06%、闲 −1.24%、和 −14.36%）；'
        'Dragon7 2.2534%、40:1 下庄家优势 7.61%；Panda8 3.4543%、25:1 下庄家优势 10.19%；Super 6 庄家优势约 1.46%。'
        '本表数值应与之一致（精确枚举时为完全一致）。')
    add('')
    return '\n'.join(L)


# ============================================================
# 数据完整性检测
# ============================================================

def data_quality_checks(data, sessions, recs):
    out = {}
    out['export_version'] = str(data.get('exportVersion') or '未标注')
    rec_decisive_all = [r for r in recs if r['rec'] is not None and r['actual'] in ('B', 'P')]
    # 只有 action 为 B/P 的推荐才是下注；观望类建议（action 为空）不计
    rec_decisive = [r for r in rec_decisive_all if r['rec'].get('action') in ('B', 'P')]
    out['n_rec_decisive'] = len(rec_decisive)
    out['n_rec_nonbet_advice'] = len(rec_decisive_all) - len(rec_decisive)

    # 1) isUserOverride / userFollowed 的语义（v2.0 旧版 / v2.1 新版 / 本地修补版）
    override_true = sum(1 for r in rec_decisive if r['rec'].get('isUserOverride'))
    override_eq_miss = sum(
        1 for r in rec_decisive
        if bool(r['rec'].get('isUserOverride')) == (r['rec'].get('action') != r['actual'])
    )
    followed_true = sum(1 for r in rec_decisive if r['userFollowed'] is True)
    followed_eq_win = sum(
        1 for r in rec_decisive
        if (r['userFollowed'] is True) == (r['rec'].get('action') == r['actual'])
    )
    followed_eq_bet = sum(
        1 for r in rec_decisive
        if (r['userFollowed'] is True) == (r['rec'].get('strategy') is not None)
    )
    out['override_true'] = override_true
    out['override_eq_miss'] = override_eq_miss
    out['followed_true'] = followed_true
    out['followed_eq_win'] = followed_eq_win
    out['followed_eq_bet'] = followed_eq_bet
    out['has_strategyhit'] = sum(1 for r in recs if r.get('hasStrategyHit'))
    out['strategyhit_consistent'] = sum(
        1 for r in rec_decisive
        if r.get('hasStrategyHit') and r.get('strategyHit') == (r['rec'].get('action') == r['actual'])
    )
    out['has_observation'] = sum(1 for r in recs if r.get('isObservation'))
    out['computed_losses'] = sum(1 for r in rec_decisive if r['rec'].get('action') != r['actual'])

    n = len(rec_decisive)
    out['legacy_bug_pattern'] = (n > 0 and override_true > 0 and override_eq_miss == n and followed_eq_win == n)
    out['local_patch_schema'] = (out['has_strategyhit'] > 0 and override_true == 0)
    out['v21_schema'] = (n > 0 and override_true == 0 and followed_eq_bet == n and out['has_strategyhit'] == 0)

    # 2) 导出数据 sessionStats.strategyStats 中的 losses / wins 一致性
    tot_w = tot_l = tot_c = 0
    mismatched_strats = []
    for s in sessions:
        ss = (s.get('sessionStats') or {}).get('strategyStats') or {}
        for k, v in ss.items():
            tot_w += v.get('wins', 0) or 0
            tot_l += v.get('losses', 0) or 0
            tot_c += v.get('count', 0) or 0
            if (v.get('losses', 0) or 0) == 0 and (v.get('count', 0) or 0) > 0:
                mismatched_strats.append(k)
    out['strategyStats_wins'] = tot_w
    out['strategyStats_losses'] = tot_l
    out['strategyStats_count'] = tot_c
    out['strategyStats_all_zero_losses'] = (tot_l == 0 and tot_c > 0)

    # 3) 负追枪号是否有记录
    out['gunNumber_non_null'] = sum(1 for r in recs if r.get('gunNumber') is not None)

    # 4) 账面小瑕疵
    out['override_zero_pi'] = sum(
        1 for r in recs
        if r['rec'] is not None and r['rec'].get('isUserOverride')
        and r['actual'] in ('B', 'P') and r['pi'] == 0
    )
    round_mismatch = 0
    for r in recs:
        rec = r['rec']
        if rec is None or r['actual'] == 'T':
            continue
        if rec.get('action') not in ('B', 'P'):
            continue
        # 本地修补版用 strategyHit 标记命中；旧版/新版看 userFollowed（旧版仅命中为 true，新版跟单即 true）
        hit_flag = r.get('strategyHit') if r.get('hasStrategyHit') else (r['userFollowed'] is True)
        if hit_flag is not True:
            continue
        bet = rec.get('betAmount') or 0
        if rec.get('action') == r['actual']:
            exp = bet if r['actual'] == 'P' else round(bet * BANKER_PAYOUT)
        else:
            exp = -bet
        if abs(exp - r['pi']) > 0:
            round_mismatch += 1
    out['round_mismatch'] = round_mismatch

    # 5) 无推荐、非铺牌的实战手（被记 -stake）
    live_norec = [r for r in recs if not r['preload'] and r['rec'] is None]
    out['live_norec'] = len(live_norec)
    out['live_norec_decisive'] = sum(1 for r in live_norec if r['actual'] in ('B', 'P'))
    out['live_norec_all_neg'] = all(
        r['pi'] < 0 for r in live_norec if r['actual'] in ('B', 'P')
    )
    out['preload'] = sum(1 for r in recs if r['preload'])
    return out


# ============================================================
# 报告生成
# ============================================================

def build_report(data_path, data, sessions, recs, args, strat_rows, q_b, sims, dq, math_base=None, sweeps=None):
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    L = []
    add = L.append

    add('# 百家乐系统风险与策略显著性报告')
    add('')
    add(f'- 生成时间: {now}')
    add(f'- 数据文件: `{os.path.basename(data_path)}`')
    add(f'- 模拟参数: iterations={args.iters}, seed={args.seed}, 单场手数={args.horizon}, 蒙特卡洛样本量=10,000')
    add('')

    # ---------- 摘要 ----------
    total_hand = len(recs)
    results = defaultdict(int)
    for r in recs:
        results[r['actual']] += 1
    decisive_rec = [r for r in recs if r['rec'] is not None and r['actual'] in ('B', 'P')]
    n_dec = len(decisive_rec)
    wins_all = sum(1 for r in decisive_rec if r['rec'].get('action') == r['actual'])
    hit_all = wins_all / n_dec if n_dec else 0.0
    wlo, whi = wilson_ci(wins_all, n_dec)
    unit_returns_all = [unit_pl(r['rec'].get('action'), r['actual']) for r in decisive_rec]
    ev_all = sum(unit_returns_all) / n_dec if n_dec else 0.0
    sd_all = statistics.stdev(unit_returns_all) if n_dec > 1 else 0.0
    se_all = sd_all / math.sqrt(n_dec) if n_dec else 0.0
    ev_lo, ev_hi = ev_all - Z95 * se_all, ev_all + Z95 * se_all
    z_all = ev_all / se_all if se_all else 0.0
    p_all = min(1.0, 2.0 * (1.0 - norm_cdf(abs(z_all)))) if se_all else 1.0

    add('## 0. 结论摘要')
    add('')
    add(f'- **推荐整体命中率（去和局）= {fmt_pct(hit_all)}**（{wins_all}/{n_dec}），Wilson 95% CI [{fmt_pct(wlo)}, {fmt_pct(whi)}]，'
        f"基准命中概率 {fmt_pct(q_b, 2)} 附近；总体单位均盈 **{ev_all:+.4f} 单位/注**（95% CI [{ev_lo:+.4f}, {ev_hi:+.4f}]，p={p_all:.3f}）。")
    pos_sig = [r for r in strat_rows if r['verdict'] == '显著为正（FDR 后）']
    neg_sig = [r for r in strat_rows if r['verdict'] == '显著为负（FDR 后）']
    add(f'- {len(strat_rows)} 个策略经二项检验 + EV 检验 + 置换检验 + BH-FDR 校正后（以置换检验 FDR 为主判据）：'
        f'显著为正 **{len(pos_sig)}** 个，显著为负 **{len(neg_sig)}** 个，其余与随机无显著差异、样本不足或检验不一致（见 §2）。')
    add(f'- 平注模拟（初始 50 单位、100 手、每手 1 单位，含庄抽水）：期末盈亏中位数 {sims["flat"]["final_p50"]:+.1f} 单位，'
        f'5% 分位 {sims["flat"]["final_p5"]:+.1f}，破产概率 {fmt_pct(sims["flat"]["ruin"])}，'
        f'触及 -20% 止损线概率 {fmt_pct(sims["flat"]["hit_stop"])}，最大回撤中位数 {fmt_pct(sims["flat"]["dd_p50"])}（95% 分位 {fmt_pct(sims["flat"]["dd_p95"])}）。')
    add(f'- 真实注码比例模拟（初始 10,000、100 手）：期末资金中位数 {fmt_num(sims["frac"]["final_p50"], 0)}，'
        f'5% 分位 {fmt_num(sims["frac"]["final_p5"], 0)}，95% 分位 {fmt_num(sims["frac"]["final_p95"], 0)}；'
        f'亏损概率 {fmt_pct(sims["frac"]["p_loss"])}，触及 -20% 止损线概率 {fmt_pct(sims["frac"]["hit_stop"])}，破产概率 {fmt_pct(sims["frac"]["ruin"])}。')
    add(f'- 实际数据：{len(sessions)} 个会话、{total_hand} 手，导出的 profitImpact 合计 **{fmt_num(sum(r["pi"] for r in recs), 0)}**（见 §4）。')
    obs = sims.get('obs')
    if obs:
        add(f'- 观察样本风险指标（平注 1 单位）：净盈亏 {obs["net"]:+.1f} 单位，profit factor {obs["profit_factor"]:.2f}，'
            f'最大回撤 {obs["max_dd"]:.1f} 单位，recovery factor {obs["recovery_factor"]:+.2f}，'
            f'最长连败 {obs["longest_loss_streak"]} 手（见 3F）。')
    prog19 = sims.get('prog19') or []
    if prog19:
        worst_p = max(prog19, key=lambda x: x['ruin'])
        best_p = min(prog19, key=lambda x: x['ruin'])
        n_sys = sum(1 for x in prog19 if x.get('source') == '系统')
        n_cls = len(prog19) - n_sys
        add(f'- 缆式对照（系统 {n_sys} 套 + 经典参考 {n_cls} 套；实测命中率 {fmt_pct(hit_all)} 下，初始 50 单位、{args.horizon} 手）：'
            f'破产概率最低「{best_p["name"]}」{fmt_pct(best_p["ruin"])}，最高「{worst_p["name"]}」{fmt_pct(worst_p["ruin"])}；'
            f'盈利场次比例最高 {fmt_pct(max(x["p_profit"] for x in prog19))}、最低 {fmt_pct(min(x["p_profit"] for x in prog19))}（见 3E）。')
    if math_base:
        m_main = {r['name']: r for r in math_base['main']}
        m_side = {r['name']: r for r in math_base['side']}
        mb_desc = '精确枚举' if math_base.get('method') == 'exact' else f'模拟 {math_base["hands"]:,} 手'
        add(f'- 数学基准（8 副牌{mb_desc}）：庄家优势 庄 {fmt_pct(m_main["庄（5% 佣金）"]["house_edge"], 2)}、'
            f'闲 {fmt_pct(m_main["闲"]["house_edge"], 2)}、和 {fmt_pct(m_main["和"]["house_edge"], 2)}；'
            f'边注 庄对/闲对 {fmt_pct(m_side["庄对"]["house_edge"], 2)}、龙7 {fmt_pct(m_side["龙 7（Dragon7）"]["house_edge"], 2)}、'
            f'熊8 {fmt_pct(m_side["熊 8（Panda8）"]["house_edge"], 2)}（见 §8 与 `math_baseline.md`）。')
    if sweeps:
        cnt_buckets = sum(len(d['rows']) for d in sweeps)
        sig_hi = sum(1 for d in sweeps for r in d['rows'] if r['verdict'] == '显著优于基准')
        sig_lo = sum(1 for d in sweeps for r in d['rows'] if r['verdict'] == '显著劣于基准')
        add(f'- 分层扫描（§9）：{len(sweeps)} 个维度共 {cnt_buckets} 个分组，组内 BH-FDR 校正后显著优于基准 {sig_hi} 个、'
            f'显著劣于基准 {sig_lo} 个（其余无显著差异或样本不足）。')
    add('')

    # ---------- 1. 数据概览 ----------
    add('## 1. 数据概览与口径')
    add('')
    add('| 项目 | 数值 |')
    add('|---|---:|')
    add(f'| 导出格式版本 | {dq["export_version"]} |')
    add(f'| 会话数（含未结束的当前会话） | {len(sessions)} |')
    add(f'| 总手数（路单长度） | {total_hand} |')
    add(f'| 庄 B / 闲 P / 和 T | {results["B"]} / {results["P"]} / {results["T"]} |')
    add(f'| 非和局中庄占比 | {fmt_pct(q_b, 2)}（理论 50.68%） |')
    add(f'| 有推荐的手数 | {sum(1 for r in recs if r["rec"] is not None)}（其中非和局可下注推荐 {n_dec}） |')
    add(f'| 观望类建议日志（action 为空/非 B/P） | {dq["n_rec_nonbet_advice"]} |')
    add(f'| 铺牌/观察模式手（isPreload，不计入投注统计） | {dq["preload"]}（其中观察模式带 recommendations: {dq["has_observation"]}） |')
    add(f'| 无推荐的实战手（观望，不计胜负） | {dq["live_norec"]} |')
    add('')
    add('口径说明：')
    add('- **命中** = `recommendation.action == actualResult`（不含和局），与导出数据里的 `userFollowed` / `isUserOverride` 无关（见 §6 检测）。')
    add('- **单位均盈** = 假设每手按推荐方向平注 1 单位：押中闲 +1.0、押中庄 +0.95（扣 5% 抽水）、押错 -1.0、和局 0。')
    add(f'- **基准命中概率** = 按策略自身庄/闲下注比例 × 牌局实际非和局庄占比（{fmt_pct(q_b, 2)}）加权，避免"策略爱押庄就天然命中率高"的偏差。')
    add('')

    # ---------- 2. 策略显著性 ----------
    add('## 2. 策略显著性检验（Wilson CI + 精确二项检验 + 置换检验 + BH-FDR）')
    add('')
    add('| 策略 | N(非和) | 胜/负 | 命中率 | Wilson 95% CI | 基准命中率 | 二项 p | FDR q(二项) | 单位均盈 | 95% CI | EV p | FDR q(EV) | 置换 p | FDR q(置换) | 判定 |')
    add('|---|---:|---:|---:|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---|')
    for r in strat_rows:
        add('| {name} | {n} | {w}/{l} | {hit} | [{lo}, {hi}] | {p0} | {pb:.3f} | {qb:.3f} | {ev:+.3f} | [{el:+.3f}, {eh:+.3f}] | {pe:.4f} | {qe:.4f} | {pp:.3f} | {qp:.3f} | {vd} |'.format(
            name=r['name'], n=r['n'], w=r['wins'], l=r['losses'],
            hit=fmt_pct(r['hit']), lo=fmt_pct(r['w_lo']), hi=fmt_pct(r['w_hi']),
            p0=fmt_pct(r['p0'], 1), pb=r['p_binom'], qb=r['q_binom'],
            ev=r['ev'], el=r['ev_lo'], eh=r['ev_hi'], pe=r['p_ev'], qe=r['q_ev'],
            pp=r['p_perm'], qp=r['q_perm'], vd=r['verdict']))
    add('')
    add('> 解读：置换检验把策略自己的『下注方向序列』与『实际结果序列』随机配对 10,000 次，'
        f'检验策略信号与结果是否存在真实关联；BH-FDR 控制 {len(strat_rows)} 个策略同时检验带来的假阳性。'
        '「判定」以置换检验的 FDR q 为主判据；若单一检验 FDR 后显著但置换检验不显著，标为「边缘信号（检验不一致）」。'
        '「样本不足」= N<30，置信区间过宽，任何结论都不可靠。')
    add('')

    # ---------- 3. 蒙特卡洛 ----------
    add('## 3. 蒙特卡洛风险模拟（bootstrap）')
    add('')
    add('### 3A. 平注 1 单位（从全部推荐非和局手重采样，含庄抽水）')
    add('')
    add(f'参数：初始资金 50 单位，单场 {args.horizon} 手，每手 1 单位，10,000 次模拟，破产 = 资金 ≤ 0，止损线 = 初始资金的 80%。')
    add('')
    sf = sims['flat']
    add('| 指标 | 结果 |')
    add('|---|---:|')
    add(f'| 期末盈亏 5% / 25% / 50% / 75% / 95% 分位 | {sf["final_p5"]:+.1f} / {sf["final_p25"]:+.1f} / {sf["final_p50"]:+.1f} / {sf["final_p75"]:+.1f} / {sf["final_p95"]:+.1f} 单位 |')
    add(f'| 期末为正的概率 | {fmt_pct(sf["p_profit"])} |')
    add(f'| 最大回撤中位数 / 95% 分位 | {fmt_pct(sf["dd_p50"])} / {fmt_pct(sf["dd_p95"])} |')
    add(f'| 峰值权益 中位 / 95% 分位 | {sf["peak_p50"]:.1f} / {sf["peak_p95"]:.1f} 单位（初始 50） |')
    add(f'| 最长连败 中位 / 95% 分位 | {sf["streak_p50"]:.0f} / {sf["streak_p95"]:.0f} 手 |')
    add(f'| 触及 -20% 止损线概率 | {fmt_pct(sf["hit_stop"])} |')
    if sf.get('stop_hand_med') is not None:
        add(f'| 触及 -20% 止损线的中位手数（仅统计触发路径） | {sf["stop_hand_med"]:.0f} 手 |')
    add(f'| 破产概率（资金 ≤ 0） | {fmt_pct(sf["ruin"])} |')
    add('')
    add('> 平注每手只占初始资金 2%，所以在这个参数下破产概率接近 0；放大风险的是按资金比例下注（3B）和负追（3D）。')
    add('')
    add('### 3B. 真实注码比例（按观察到的 (下注比例 f, 每注回报 r) 重采样）')
    add('')
    add(f'口径：从实战非铺牌、有注码且非和局的 {sims["frac_n"]} 手提取 f = betAmount / 该手前资金、r = profitImpact / betAmount，'
        f'模拟 C(t+1) = C(t) × (1 + f·r)。初始资金 10,000，单场 {args.horizon} 手，10,000 次。')
    add('')
    add(f'- 观察到的下注比例 f：最小 {fmt_pct(sims["f_min"])}，中位 {fmt_pct(sims["f_med"])}，最大 {fmt_pct(sims["f_max"])}。')
    add(f'- 观察到的每注回报 r：胜率（r>0）{fmt_pct(sims["r_win"])}，其中押闲赢 +100%、押庄赢 +95%、输 -100%。')
    add('')
    sfr = sims['frac']
    add('| 指标 | 结果 |')
    add('|---|---:|')
    add(f'| 期末资金 5% / 25% / 50% / 75% / 95% 分位 | {fmt_num(sfr["final_p5"], 0)} / {fmt_num(sfr["final_p25"], 0)} / {fmt_num(sfr["final_p50"], 0)} / {fmt_num(sfr["final_p75"], 0)} / {fmt_num(sfr["final_p95"], 0)} |')
    add(f'| 期末低于初始资金 10,000 的概率 | {fmt_pct(sfr["p_loss"])} |')
    add(f'| 最大回撤中位数 / 95% 分位 | {fmt_pct(sfr["dd_p50"])} / {fmt_pct(sfr["dd_p95"])} |')
    add(f'| 触及 -20% 止损线概率 | {fmt_pct(sfr["hit_stop"])} |')
    if sfr.get('stop_hand_med') is not None:
        add(f'| 触及 -20% 止损线的中位手数（仅统计触发路径） | {sfr["stop_hand_med"]:.0f} 手 |')
    if sfr.get('ruin_hand_med') is not None:
        add(f'| 破产（资金 ≤ 1）的中位手数 | {sfr["ruin_hand_med"]:.0f} 手 |')
    add(f'| 破产概率（资金 ≤ 1） | {fmt_pct(sfr["ruin"])} |')
    add('')
    add('> 注意：i.i.d. bootstrap 假设各手独立，会低估『负追加注 + 连败』的尾部风险；'
        '且样本里的 r 含 §6 提到的记账口径问题。该模拟刻画的是"按现有注码体系再打 100 手"的典型分布，不是最优策略预测。')
    add('')
    add('### 3C. 会话块 bootstrap：再打 24 场总盈亏的分布（单位：注）')
    add('')
    sb = sims['blocks']
    add(f'- 从 {sb["n_sessions"]} 个会话的『每场单位盈亏』中有放回重采样 24 场，10,000 次：')
    add(f'- 总盈亏 5% / 50% / 95% 分位：{sb["p5"]:+.1f} / {sb["p50"]:+.1f} / {sb["p95"]:+.1f} 单位；总盈亏为正的概率 {fmt_pct(sb["p_profit"])}。')
    add('')
    add('### 3D. 负追对照模拟（平注 vs 1-2-4 三枪负追）')
    add('')
    add(f'参数：初始 50 单位，单场 {args.horizon} 手，10,000 次。p=实测整体命中率（{fmt_pct(hit_all)}）；p=50% 为公平硬币对照。')
    add('')
    add('| 命中率假设 | 方案 | 破产概率 | 期末资金中位数 | 5% 分位 | 最大回撤中位数 | 最大回撤 95% 分位 |')
    add('|---|---|---:|---:|---:|---:|---:|')
    for label, prog in sims['prog'].items():
        for mode_name, mode in (('平注 1 单位', 'flat'), ('负追 1-2-4', 'martingale')):
            p = prog[mode]
            add(f'| {label} | {mode_name} | {fmt_pct(p["ruin"])} | {p["p50"]:.1f} | {p["p5"]:.1f} | {fmt_pct(p["dd_p50"])} | {fmt_pct(p["dd_p95"])} |')
    add('')

    # ---------- 3E. 系统 19 套缆式对照 ----------
    prog19 = sims.get('prog19') or []
    if prog19:
        n_sys = sum(1 for x in prog19 if x.get('source') == '系统')
        n_cls = len(prog19) - n_sys
        add(f'### 3E. 缆式对照模拟（系统 {n_sys} 套 PROGRESSION_REGISTRY + 经典注码法参考 {n_cls} 套）')
        add('')
        add(f'口径：按系统 `ProgressionManager` 状态机、（经典参考按其标准规则：斐波那契输进1档/赢退2档、1-3-2-6·Paroli 胜进归零、'
            f'D\'Alembert 楼梯 ±1 档）、固定基码 1 单位（未计基码按资金比例锁定与 15%/20% 单注上限）、'
            f'初始 50 单位、单场 {args.horizon} 手、命中率 p={fmt_pct(hit_all)}、{sims.get("prog_iters", 0):,} 次模拟。'
            f'系统缆式定义来源：{sims.get("prog_source", "")}。')
        add('')
        add('| 缆式 | 来源 | 模式 | 注码序列 | 破产概率 | 期末中位 | 盈利场次 | 峰值中位 | 回撤中位 | 回撤95% | 最长连败(中/P95) | 到达破产(中位/均值) |')
        add('|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|')
        for p in prog19:
            if p['ruin_hand_med'] is not None:
                rh = f'{p["ruin_hand_med"]:.0f}/{p.get("ruin_hand_mean", p["ruin_hand_med"]):.0f}'
            else:
                rh = '—'
            seq_str = '-'.join(str(x) for x in p['sequence'])
            add(f'| {p["name"]} | {p.get("source", "系统")} | {MODE_LABEL.get(p["mode"], p["mode"])} | {seq_str} | {fmt_pct(p["ruin"])} | '
                f'{p["p50"]:.1f} | {fmt_pct(p["p_profit"])} | {p["peak_p50"]:.1f} | {fmt_pct(p["dd_p50"])} | {fmt_pct(p["dd_p95"])} | '
                f'{p["ls_p50"]:.0f}/{p["ls_p95"]:.0f} | {rh} |')
        add('')
        fair = sims.get('prog19_fair') or []
        if fair:
            fr = [x['ruin'] for x in fair]
            add(f'> 公平硬币对照（p=50%，{sims.get("prog_fair_iters", 0):,} 次）：全部 {len(prog19)} 套缆式破产概率 {fmt_pct(min(fr))}–{fmt_pct(max(fr))}，'
                f'期末中位数 {min(x["p50"] for x in fair):.1f}–{max(x["p50"] for x in fair):.1f} 单位；'
                '平注 1 单位破产概率为 0%。缆式不改变每注期望，只改变破产概率与回撤的分布形状。')
            add('')

    # ---------- 3F. 观察样本风险指标 ----------
    obs = sims.get('obs')
    if obs:
        add('### 3F. 观察样本风险指标（平注 1 单位，含庄抽水）')
        add('')
        add('| 指标 | 数值 |')
        add('|---|---:|')
        add(f'| 有效注数 N | {obs["n"]} |')
        add(f'| 净盈亏 | {obs["net"]:+.2f} 单位（均值 {obs["mean"]:+.4f} / 注） |')
        add(f'| 总盈利 / 总亏损 | {obs["gross_win"]:.1f} / {obs["gross_loss"]:.1f} 单位 |')
        add(f'| **Profit Factor**（总盈利 ÷ 总亏损） | {obs["profit_factor"]:.3f} |')
        add(f'| **最大回撤** | {obs["max_dd"]:.2f} 单位（从峰值 {obs["peak_at_dd"]:.1f} 跌至谷底 {obs["trough_at_dd"]:.1f}，出现在第 {obs["max_dd_at"]} 注） |')
        add(f'| **Recovery Factor**（净盈亏 ÷ 最大回撤） | {obs["recovery_factor"]:+.3f} |')
        add(f'| 最长连败 | {obs["longest_loss_streak"]} 手 |')
        add(f'| 单注方差 / 标准差 | {obs["variance"]:.4f} / {obs["std"]:.4f} |')
        add('')
        add('> Profit Factor > 1 才盈利；Recovery Factor 为负表示样本期整体亏损且无法回补最大回撤。'
            '这两个指标与 3A 的蒙特卡洛互相印证：若 PF 明显 < 1，任何注码法都无法把期望翻正。')
        add('')

    # ---------- 4. 实际盈亏 ----------
    add('## 4. 实际盈亏概览（导出数据原样）')
    add('')
    sess_pi = []
    sess_sum = []
    for si, s in enumerate(sessions):
        sp = sum((l.get('profitImpact') or 0) for l in (s.get('sessionLog') or []))
        sess_sum.append(sp)
        start = (s.get('finalCapital') or 0) - sp
        sess_pi.append((si, len(s.get('road') or []), start, sp, s.get('finalCapital')))
    total_pi = sum(x[3] for x in sess_pi)
    pos_n = sum(1 for x in sess_pi if x[3] > 0)
    add('| 指标 | 数值 |')
    add('|---|---:|')
    add(f'| 所有会话 profitImpact 合计 | {fmt_num(total_pi, 0)} |')
    add(f'| 盈利会话数 / 总会话数 | {pos_n} / {len(sessions)} |')
    worst = min(sess_pi, key=lambda x: x[3])
    best = max(sess_pi, key=lambda x: x[3])
    add(f'| 最大单场亏损（会话 #{worst[0]}） | {fmt_num(worst[3], 0)} |')
    add(f'| 最大单场盈利（会话 #{best[0]}） | {fmt_num(best[3], 0)} |')
    add('')
    add('| 会话# | 手数 | 起始资金 | 本场盈亏 | 结束资金 |')
    add('|---:|---:|---:|---:|---:|')
    for si, n, start, sp, fin in sess_pi:
        add(f'| {si} | {n} | {fmt_num(start, 0)} | {fmt_num(sp, 0)} | {fmt_num(fin or 0, 0)} |')
    add('')
    add('> 起始资金由 `finalCapital - sum(profitImpact)` 反推得到，与系统内 `state.capital` 记账路径逐手一致。'
        '注意会话 16 起起始资金变为 30,000、会话 18 起变为 1,000,000（用户中途改了初始资金），不同资金规模的盈亏绝对值不可直接比较。')
    add('')

    # ---------- 5. 统计效能 ----------
    add('## 5. 统计效能：现有样本量能检测多大的优势？')
    add('')
    add(f'- 总样本 N = {n_dec} 注，单位回报标准差 σ ≈ {sd_all:.3f}，均值标准误 SE = σ/√N = {se_all:.4f}。')
    add(f'- 95% 置信区间半宽 ≈ ±{Z95 * se_all * 100:.1f}% / 注：观察到的优势需超过约 {Z95 * se_all * 100:.1f}%/注，95% CI 才不会跨 0；'
        f'按 80% 检验效能，当前样本量能检测的最小优势 ≈ {(Z95 + 0.8416) * se_all * 100:.1f}%/注。')
    for delta in (0.02, 0.05):
        n_req = ((Z95 + 0.8416) * sd_all / delta) ** 2
        add(f'- 若想以 80% 检验效能检测单注 {delta * 100:.0f}% 的真实优势，约需要 **{math.ceil(n_req):,}** 注（当前 {n_dec} 注）。')
    add('- 结论：这些策略里任何"看起来 60%+ 命中率"的小样本结果，都先看置信区间是否跨过 50%；'
        'N<30 的指标只能当参考，不能作为重注依据。')
    add('')

    # ---------- 6. 数据完整性 ----------
    add('## 6. 数据完整性 / 口径自动检测')
    add('')
    add('| 检测项 | 结果 |')
    add('|---|---|')
    add(f'| 导出格式版本 | {dq["export_version"]} |')
    add(f'| 非和局且有下注推荐（action∈B/P）的日志数 | {dq["n_rec_decisive"]} |')
    add(f'| 观望类建议（action 为空/非 B/P）日志数 | {dq["n_rec_nonbet_advice"]} |')
    add(f'| `recommendation.isUserOverride == True` 的数量 | {dq["override_true"]} |')
    add(f'| 其中 `isUserOverride == (action != actualResult)` 的条数 | {dq["override_eq_miss"]} / {dq["n_rec_decisive"]} |')
    add(f'| `userFollowed == True` 的数量 | {dq["followed_true"]} |')
    add(f'| 其中 `userFollowed == (action == actualResult)` 的条数（旧语义：仅命中为 true） | {dq["followed_eq_win"]} / {dq["n_rec_decisive"]} |')
    add(f'| 其中 `userFollowed == (strategy 非空)` 的条数（新语义：跟单即 true） | {dq["followed_eq_bet"]} / {dq["n_rec_decisive"]} |')
    add(f'| 导出 sessionStats.strategyStats 累计 wins / losses / count | {dq["strategyStats_wins"]} / {dq["strategyStats_losses"]} / {dq["strategyStats_count"]} |')
    add(f'| 日志口径计算出的未中数（action != actualResult） | {dq["computed_losses"]} |')
    add(f'| gunNumber 非空的日志数（负追枪号） | {dq["gunNumber_non_null"]} |')
    add(f'| isUserOverride 但 profitImpact==0 的异常条数 | {dq["override_zero_pi"]} |')
    add(f'| 跟单条目中 profitImpact 与公式的取整偏差条数 | {dq["round_mismatch"]} |')
    add(f'| 含 `strategyHit` 字段的日志条数（本地修补版格式） | {dq["has_strategyhit"]} |')
    add(f'| 其中 `strategyHit == (action == actualResult)` 的条数 | {dq["strategyhit_consistent"]} / {dq["n_rec_decisive"]} |')
    add(f'| 观察模式日志（isObservation / recommendations 数组） | {dq["has_observation"]} |')
    add(f'| 无推荐实战手（非和局）是否全部记为负 | {dq["live_norec_all_neg"]}（共 {dq["live_norec"]} 条，其中非和局 {dq["live_norec_decisive"]} 条；新版无推荐 = 观望，盈亏为 0） |')
    add('')
    if dq['legacy_bug_pattern']:
        add('**发现（高优先级，旧版数据）**：在全部非和局日志中，`isUserOverride=True` 与「推荐方向 ≠ 实际结果」完全等价，'
            '`userFollowed=True` 与「推荐方向 == 实际结果」完全等价。也就是说，旧版把**推荐错**记成了**用户覆盖**：'
            '`addResult(type)` 收到的是本局开奖结果，`type !== prevAdvice.action` 实际表示"推荐没中"，而不是"用户没跟随"。'
            '（GitHub 远端新版 index.html 已修复此问题；本报告的策略统计直接从 `recommendation.action` 与 `actualResult` 重新计算，不受影响。）')
        add('')
        add('连带影响（旧版）：')
        add('- `addResult()` 在 `isUserOverride` 分支把 `activeStrategyName=null`，导致**推荐失败的注单不计入 `strategyStats`** —— '
            f'导出数据里 `strategyStats.losses` 合计为 {dq["strategyStats_losses"]}（旧版「策略胜率排行榜」只会显示接近 100% 的胜率，没有参考价值）；')
        add('- `strategyRecentResults` 只在命中时写入 1，落败永远不会写入 0 → 旧版近 15 手滚动胜率恒为 100%，`confToTier` 的滚动衰退降级永远不会触发；')
        add('- 负追续追（`startOrContinueChase`）只在 `activeStrategyName` 非空时触发，而落败路径被置空 → 导出数据中 `gunNumber` 全为 null，负追从未记账；')
        add('- 旧版复盘里的「跟随率」实际上是**命中率**，「自行选择」实际上是**推荐失败次数**；'
            '`showSessionDetail()` 的「高概率策略失败偏差分析」过滤了 `!isUserOverride`，因此永远为空。')
    elif dq['local_patch_schema']:
        add('**格式判定：本地修补版（v2.1-dev）**。日志使用 `strategyHit` 标记推荐是否命中，不再写 `isUserOverride` / `userFollowed`。'
            f'`strategyHit` 与 `action == actualResult` 一致 {dq["strategyhit_consistent"]} / {dq["n_rec_decisive"]} 条；'
            f'负追枪号非空 {dq["gunNumber_non_null"]} 条。')
    elif dq['v21_schema']:
        add('**格式判定：v2.1 新版**（与 GitHub 远端 index.html 一致）。`addResult()` 已按「开奖结果 vs 推荐方向」判定命中：'
            '`isUserOverride` 恒为 false，`userFollowed=True` 表示跟随了推荐（命中与未中都为 true）。'
            f'`userFollowed == (strategy 非空)` 一致 {dq["followed_eq_bet"]} / {dq["n_rec_decisive"]} 条；'
            f'`strategyStats.losses` 合计 {dq["strategyStats_losses"]}，日志口径未中数 {dq["computed_losses"]}'
            '（差值来自观察模式会话/未结束会话的统计口径）；'
            f'负追枪号非空 {dq["gunNumber_non_null"]} 条。')
    else:
        add('注：`isUserOverride` / `userFollowed` 与推荐命中/失败的对应关系不完全一致，需人工核查。')
    add('')

    # ---------- 7. 方法 ----------
    add('## 7. 方法与假设')
    add('')
    add('- **Wilson 区间**：比例置信区间，小样本也稳定（优于 Wald）。')
    add('- **精确二项检验**：H0 为命中率等于「按该策略下注庄/闲比例加权的基准命中概率」，双侧。')
    add('- **置换检验**：固定策略的下注方向序列和实际结果序列的多重集，仅打乱配对 10,000 次，双侧 p 值。')
    add(f'- **BH-FDR**：控制 {len(strat_rows)} 个策略同时检验的假阳性率。')
    add('- **蒙特卡洛**：对历史单位回报 (3A/3D) 或 (f, r) 配对 (3B) 做 i.i.d. bootstrap；会话块 bootstrap (3C) 保留场次内的相关性。'
        '不含限红、停损锁定的中断效应、心理因素与抽水返水（rebateRate 未计入，系统设置里为 0.8%）。')
    add('- **缆式模拟（3E）**：按 `index.html` 中 `ProgressionRegistry / ProgressionManager` 的状态机（负追/楼梯/孖宝/循环/正序胜进 5 种模式）'
        '逐手复制，并补充 5 套经典注码法参考基线（马丁 1-2-4-8 / Paroli 1-2-4 / D\'Alembert 楼梯 / 1-3-2-6 / 斐波那契输进1赢退2）；'
        '每手独立按命中率 p 抽胜负；固定基码 1 单位，未计系统里「基码按资金比例锁定」与单注上限 15%/20%。'
        '峰值权益 = 路径内最高权益；最长连败 = 路径内最多连续未中手数；盈利场次 = 期末权益高于初始 50 单位的比例。'
        '到达破产(中位/均值) = 触发破产路径的统计；「下一手注码 > 当前权益」即判破产/断缆（保守口径，'
        '避免 adequatica 指出的"加注额超本金仍继续/仍以盈利离场"的模拟缺陷）。')
    add('- **观察样本风险指标（3F）**：Profit Factor = 总盈利 ÷ 总亏损；最大回撤 = 累计单位盈亏曲线从峰值到谷底的最大跌幅；'
        'Recovery Factor = 净盈亏 ÷ 最大回撤（正值表示已回补回撤）。')
    add('- **数学基准（§8 / math_baseline.md）**：8/6 副牌、标准补牌规则——默认穷举所有点数组合按无放回超几何概率加权（精确值），'
        '对子概率用解析式 13×C(4×decks,2)/C(52×decks,2)；规则变体对照覆盖 6/8 副牌 × 标准 5% 佣 / 免佣 Super 6；'
        '指定 `--shoe-hands N` 时改用 N 手蒙特卡洛模拟交叉验证。口径定义见 math_baseline.md。')
    add('- 所有结论只描述**这份历史样本**的统计特征，不构成任何盈利保证。')
    add('')

    # ---------- 8. 数学基准 ----------
    if math_base:
        add('## 8. 数学基准：8 副牌理论概率与庄家优势')
        add('')
        if math_base.get('method') == 'exact':
            add('8 副牌（416 张）标准补牌规则，穷举所有点数组合的**精确概率**（无抽样误差）；'
                '完整内容与口径定义见独立文档 `math_baseline.md`。')
        else:
            add(f'8 副牌（416 张）标准补牌规则，模拟 {math_base["hands"]:,} 手；庄胜概率模拟标准误 ≈ ±{math_base["se_pct"]:.3f}%。'
                '完整内容与口径定义见独立文档 `math_baseline.md`。')
        add('')
        L.extend(math_baseline_lines(math_base, '###'))
        if math_base.get('distributions'):
            L.extend(math_distribution_lines(math_base, '###'))
        if math_base.get('variants'):
            L.extend(math_variant_lines(math_base['variants'], '###'))
        add('口径：对子 = 前两张牌牌面完全相同（10/J/Q/K 互不相同）；龙7 = 庄以 3 张牌组成 7 点获胜；'
            '熊8 = 闲以 3 张牌组成 8 点获胜；免佣庄 = Super 6（庄胜赔 1:1，庄以 6 点获胜只赔 0.5）。')
        add('')

    # ---------- 9. 分层扫描（sweep） ----------
    if sweeps:
        add('## 9. 分层扫描（sweep）：按条件 / 信心 / 档位 / 枪号 / 三路分组')
        add('')
        add('口径：仅统计有下注推荐（action∈B/P）的非和局手；**基准 p0** = 按组内庄/闲下注比例加权的理论非和命中率；'
            'p = 精确二项检验（双侧）；q = 组内 BH-FDR 校正；样本 <30 手标「样本不足」；单位均盈 = 平注 1 单位含庄抽水。'
            '缺失条件的日志（如旧版无点数/三路字段）不会进入对应维度。')
        add('')
        add('| 维度 | 分组 | N | 胜/负 | 命中率 | Wilson 95% CI | 基准 p0 | 精确二项 p | FDR q | 单位均盈 | 判定 |')
        add('|---|---|---:|---:|---:|---|---:|---:|---:|---:|---|')
        for dim in sweeps:
            for r in dim['rows']:
                add('| {dim} | {bucket} | {n} | {w}/{l} | {hit} | [{lo}, {hi}] | {p0} | {p:.4f} | {q:.4f} | {ev:+.3f} | {vd} |'.format(
                    dim=dim['label'], bucket=r['bucket'], n=r['n'], w=r['wins'], l=r['losses'],
                    hit=fmt_pct(r['hit']), lo=fmt_pct(r['w_lo']), hi=fmt_pct(r['w_hi']),
                    p0=fmt_pct(r['p0'], 1), p=r['p'], q=r['q'], ev=r['ev'], vd=r['verdict']))
        add('')
        add('> 解读：分层扫描用于检查「某些条件下策略是否更准」——例如信心等级越高命中率是否越高、负追第 2/3 枪是否明显变差、'
            '双联龙/金手指/三路结论或风险等级下是否失灵。单组样本有限，个别分组「显著」不能直接当作可下注优势，'
            '需结合 §2 的策略整体结论与样本量判断。')
        add('')
    return '\n'.join(L)


# ============================================================
# 主流程
# ============================================================

def main():
    ap = argparse.ArgumentParser(description='百家乐系统风险与策略显著性分析（离线）')
    ap.add_argument('--data', default='baccarat-data.json', help='系统导出的 JSON 数据路径（默认 baccarat-data.json）')
    ap.add_argument('--iters', type=int, default=10000, help='置换检验/蒙特卡洛迭代次数')
    ap.add_argument('--seed', type=int, default=42, help='随机种子')
    ap.add_argument('--horizon', type=int, default=100, help='模拟单场手数')
    ap.add_argument('--out', default='risk_report.md', help='输出的 Markdown 报告路径')
    ap.add_argument('--math-out', default='math_baseline.md', help='数学基准文档输出路径（独立文件）')
    ap.add_argument('--shoe-hands', type=int, default=0, help='数学基准：0=精确枚举（默认，无抽样误差）；>0=改用该手数的 8 副牌蒙特卡洛模拟做交叉验证')
    ap.add_argument('--html', default=None, help='index.html 路径（解析 PROGRESSION_REGISTRY，默认同目录 index.html）')
    args = ap.parse_args()

    data_path = args.data
    if not os.path.isabs(data_path):
        data_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), data_path)
    if not os.path.exists(data_path):
        print(f'找不到数据文件: {data_path}')
        sys.exit(1)

    print(f'读取数据: {data_path}')
    data, sessions = load_data(data_path)
    recs = build_records(sessions)
    print(f'会话 {len(sessions)} 个, 手数 {len(recs)}')

    rng = random.Random(args.seed)

    # 2. 策略检验
    print('策略显著性检验中...')
    strat_rows, q_b = evaluate_strategies(recs, args.iters, rng)
    sweeps = evaluate_sweeps(recs, q_b)

    # 蒙特卡洛
    decisive_rec = [r for r in recs if r['rec'] is not None and r['actual'] in ('B', 'P')]
    unit_returns = [unit_pl(r['rec'].get('action'), r['actual']) for r in decisive_rec]

    print('蒙特卡洛模拟中...')
    flat = sim_flat(unit_returns, args.horizon, 50.0, args.iters, rng)

    # 会话块
    per_sess = defaultdict(float)
    for r in decisive_rec:
        per_sess[r['si']] += unit_pl(r['rec'].get('action'), r['actual'])
    session_returns = [per_sess.get(si, 0.0) for si in range(len(sessions))]
    blocks = sim_session_blocks(session_returns, args.iters, rng)
    blocks['n_sessions'] = len(sessions)

    # 比例模拟
    pairs = []
    for r in recs:
        if r['preload'] or r['rec'] is None:
            continue
        if r['actual'] == 'T' or r['pi'] == 0:
            continue
        if not r['stake'] or r['stake'] <= 0 or r['cap_before'] <= 0:
            continue
        f = r['stake'] / r['cap_before']
        rr = r['pi'] / r['stake']
        if 0 < f < 1 and -1.5 < rr < 1.5:
            pairs.append((f, rr))
    frac_sim = sim_fraction(pairs, 10000.0, args.horizon, args.iters, rng) if pairs else {}
    fs = sorted(p[0] for p in pairs)
    r_win = sum(1 for p in pairs if p[1] > 0) / len(pairs) if pairs else 0.0
    frac_sim.update({
        'frac_n': len(pairs),
        'f_min': fs[0] if fs else 0.0,
        'f_med': percentile(fs, 0.5) if fs else 0.0,
        'f_max': fs[-1] if fs else 0.0,
        'r_win': r_win,
    })

    # 负追对照
    n_dec = len(decisive_rec)
    hit_all = sum(1 for r in decisive_rec if r['rec'].get('action') == r['actual']) / n_dec if n_dec else 0.5
    prog = {}
    for label, p in (('实测命中率 p=' + fmt_pct(hit_all), hit_all), ('公平硬币 p=50%', 0.5)):
        prog[label] = {
            'flat': sim_progression(p, 'flat', args.horizon, 50.0, args.iters, rng),
            'martingale': sim_progression(p, 'martingale', args.horizon, 50.0, args.iters, rng),
        }

    # 3E. 缆式对照：系统 PROGRESSION_REGISTRY（19 套）+ 经典注码法参考（5 套）
    progressions, prog_source = load_progressions(args.html)
    all_progs = [(n, c, '系统') for n, c in progressions.items()] + \
                [(n, c, '经典参考') for n, c in CLASSIC_PROGRESSIONS.items()]
    prog_iters = max(500, min(args.iters, 3000))
    prog_fair_iters = max(500, min(args.iters, 1000))
    print(f'缆式对照模拟中（系统 {len(progressions)} 套 + 经典参考 {len(CLASSIC_PROGRESSIONS)} 套 × {prog_iters} 次 + 公平对照 {prog_fair_iters} 次）...')
    rng_prog = random.Random(args.seed + 1000)
    prog19 = []
    for pname, pcfg, psrc in all_progs:
        res = sim_progression_cfg(pcfg, hit_all, args.horizon, 50.0, prog_iters, rng_prog)
        res.update({'name': pname, 'mode': pcfg['mode'], 'sequence': pcfg['sequence'], 'source': psrc})
        prog19.append(res)
    rng_fair = random.Random(args.seed + 1001)
    prog19_fair = []
    for pname, pcfg, psrc in all_progs:
        res = sim_progression_cfg(pcfg, 0.5, args.horizon, 50.0, prog_fair_iters, rng_fair)
        res.update({'name': pname, 'mode': pcfg['mode'], 'sequence': pcfg['sequence'], 'source': psrc})
        prog19_fair.append(res)

    # 3F. 观察样本风险指标
    obs_metrics = observed_risk_metrics(unit_returns)

    # 8. 数学基准（8 副牌：默认精确枚举；--shoe-hands N 可改用蒙特卡洛模拟交叉验证）
    math_base = None
    exact8 = exact_math_baseline(8)
    exact6 = exact_math_baseline(6)
    variants = build_rule_variants({8: exact8, 6: exact6})
    if args.shoe_hands > 0:
        print(f'数学基准模拟中（8 副牌 {args.shoe_hands:,} 手）+ 规则变体精确枚举...')
        math_base = simulate_math_baseline(args.shoe_hands, random.Random(args.seed + 2000))
    else:
        print('数学基准计算中（8/6 副牌精确枚举 + 规则变体）...')
        math_base = exact8
    math_base['variants'] = variants
    if not math_base.get('distributions'):
        math_base['distributions'] = exact8.get('distributions')

    sims = {
        'flat': flat,
        'blocks': blocks,
        'frac': frac_sim,
        'prog': prog,
        'prog19': prog19,
        'prog19_fair': prog19_fair,
        'prog_source': prog_source,
        'prog_iters': prog_iters,
        'prog_fair_iters': prog_fair_iters,
        'obs': obs_metrics,
        'frac_n': len(pairs),
        'f_min': frac_sim.get('f_min', 0.0),
        'f_med': frac_sim.get('f_med', 0.0),
        'f_max': frac_sim.get('f_max', 0.0),
        'r_win': frac_sim.get('r_win', 0.0),
    }
    dq = data_quality_checks(data, sessions, recs)

    report = build_report(data_path, data, sessions, recs, args, strat_rows, q_b, sims, dq, math_base, sweeps)
    out_path = args.out if os.path.isabs(args.out) else os.path.join(os.path.dirname(os.path.abspath(__file__)), args.out)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(report)

    math_out_path = None
    if math_base:
        math_out_path = args.math_out if os.path.isabs(args.math_out) else os.path.join(os.path.dirname(os.path.abspath(__file__)), args.math_out)
        with open(math_out_path, 'w', encoding='utf-8') as f:
            f.write(build_math_baseline_md(math_base, args))

    # 控制台摘要
    print('\n' + '=' * 60)
    print('策略显著性（按样本量排序）')
    print('=' * 60)
    for r in strat_rows:
        print(f"{r['name']:<14} N={r['n']:>3} 命中={r['hit']*100:5.1f}% "
              f"CI[{r['w_lo']*100:4.1f},{r['w_hi']*100:4.1f}] "
              f"EV={r['ev']:+.3f} 二项p={r['p_binom']:.3f} q={r['q_binom']:.3f} "
              f"置换p={r['p_perm']:.3f} q={r['q_perm']:.3f} -> {r['verdict']}")
    if sweeps:
        print('\n分层扫描（sweep）:')
        for d in sweeps:
            print('  ' + d['label'] + ': ' + ' | '.join(
                f"{r['bucket']} N={r['n']} 命中={r['hit']*100:.1f}% p={r['p']:.3f} {r['verdict']}"
                for r in d['rows']))
    print('\n蒙特卡洛:')
    print(f"  平注 50单位/100手: 期末中位 {flat['final_p50']:+.1f}, 5%分位 {flat['final_p5']:+.1f}, "
          f"破产 {flat['ruin']*100:.2f}%, 触及止损 {flat['hit_stop']*100:.1f}%, 回撤中位 {flat['dd_p50']*100:.1f}%")
    if pairs:
        print(f"  真实注码比例 10000/100手: 期末中位 {frac_sim['final_p50']:,.0f}, 5%分位 {frac_sim['final_p5']:,.0f}, "
              f"亏损概率 {frac_sim['p_loss']*100:.1f}%, 止损概率 {frac_sim['hit_stop']*100:.1f}%, 破产概率 {frac_sim['ruin']*100:.2f}%")
    print(f"\n报告已写入: {out_path}")
    if math_out_path:
        print(f"数学基准已写入: {math_out_path}")


if __name__ == '__main__':
    main()
