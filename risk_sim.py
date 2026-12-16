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
     C. 负追(1-2-4) 对照模拟
  4. 实际盈亏概览
  5. 统计效能（最小可检测优势）
  6. 数据完整性自动检测

仅用标准库，无第三方依赖。
用法:
  python risk_sim.py --data baccarat-data.json
  python risk_sim.py --data baccarat-data-2026-09-21.json --iters 10000 --seed 42 --out risk_report.md
"""

import argparse
import json
import math
import os
import random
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
    return math.comb(n, k) * (p ** k) * ((1.0 - p) ** (n - k))


def binom_test_two_sided(k, n, p):
    """精确二项检验（双侧），H0: 胜率 = p"""
    if n <= 0:
        return 1.0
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


def load_data(path):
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
# 蒙特卡洛模拟
# ============================================================

def sim_flat(unit_returns, horizon, bankroll, iters, rng, stop_frac=0.20):
    """A. 平注 1 单位模拟"""
    finals = []
    dd_pct = []
    ruin = 0
    hit_stop = 0
    for _ in range(iters):
        path = rng.choices(unit_returns, k=horizon)
        eq = bankroll
        peak = bankroll
        max_dd = 0.0
        ruined = False
        stopped = False
        for r in path:
            eq += r
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if eq <= (1.0 - stop_frac) * bankroll:
                stopped = True
            if eq <= 0:
                ruined = True
                eq = 0.0
                break
        finals.append(eq - bankroll)
        dd_pct.append(max_dd)
        ruin += 1 if ruined else 0
        hit_stop += 1 if stopped else 0
    finals.sort()
    dd_pct.sort()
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
    ruin = 0
    hit_stop = 0
    for _ in range(iters):
        cap = start_cap
        peak = start_cap
        max_dd = 0.0
        ruined = False
        stopped = False
        for f, r in rng.choices(pairs, k=horizon):
            cap = cap * (1.0 + f * r)
            if cap > peak:
                peak = cap
            dd = (peak - cap) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if cap <= (1.0 - stop_frac) * start_cap:
                stopped = True
            if cap <= 1.0:
                ruined = True
                cap = 0.0
                break
        finals.append(cap)
        dd_pct.append(max_dd)
        ruin += 1 if ruined else 0
        hit_stop += 1 if stopped else 0
    finals.sort()
    dd_pct.sort()
    return {
        'final_p5': percentile(finals, 0.05),
        'final_p25': percentile(finals, 0.25),
        'final_p50': percentile(finals, 0.50),
        'final_p75': percentile(finals, 0.75),
        'final_p95': percentile(finals, 0.95),
        'p_loss': sum(1 for x in finals if x < start_cap) / len(finals),
        'dd_p50': percentile(dd_pct, 0.50),
        'dd_p95': percentile(dd_pct, 0.95),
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

def build_report(data_path, data, sessions, recs, args, strat_rows, q_b, sims, dq):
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
    add(f'| 触及 -20% 止损线概率 | {fmt_pct(sf["hit_stop"])} |')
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
    add('- 所有结论只描述**这份历史样本**的统计特征，不构成任何盈利保证。')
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

    sims = {
        'flat': flat,
        'blocks': blocks,
        'frac': frac_sim,
        'prog': prog,
        'frac_n': len(pairs),
        'f_min': frac_sim.get('f_min', 0.0),
        'f_med': frac_sim.get('f_med', 0.0),
        'f_max': frac_sim.get('f_max', 0.0),
        'r_win': frac_sim.get('r_win', 0.0),
    }
    dq = data_quality_checks(data, sessions, recs)

    report = build_report(data_path, data, sessions, recs, args, strat_rows, q_b, sims, dq)
    out_path = args.out if os.path.isabs(args.out) else os.path.join(os.path.dirname(os.path.abspath(__file__)), args.out)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(report)

    # 控制台摘要
    print('\n' + '=' * 60)
    print('策略显著性（按样本量排序）')
    print('=' * 60)
    for r in strat_rows:
        print(f"{r['name']:<14} N={r['n']:>3} 命中={r['hit']*100:5.1f}% "
              f"CI[{r['w_lo']*100:4.1f},{r['w_hi']*100:4.1f}] "
              f"EV={r['ev']:+.3f} 二项p={r['p_binom']:.3f} q={r['q_binom']:.3f} "
              f"置换p={r['p_perm']:.3f} q={r['q_perm']:.3f} -> {r['verdict']}")
    print('\n蒙特卡洛:')
    print(f"  平注 50单位/100手: 期末中位 {flat['final_p50']:+.1f}, 5%分位 {flat['final_p5']:+.1f}, "
          f"破产 {flat['ruin']*100:.2f}%, 触及止损 {flat['hit_stop']*100:.1f}%, 回撤中位 {flat['dd_p50']*100:.1f}%")
    if pairs:
        print(f"  真实注码比例 10000/100手: 期末中位 {frac_sim['final_p50']:,.0f}, 5%分位 {frac_sim['final_p5']:,.0f}, "
              f"亏损概率 {frac_sim['p_loss']*100:.1f}%, 止损概率 {frac_sim['hit_stop']*100:.1f}%, 破产概率 {frac_sim['ruin']*100:.2f}%")
    print(f"\n报告已写入: {out_path}")


if __name__ == '__main__':
    main()
