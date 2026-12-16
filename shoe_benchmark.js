#!/usr/bin/env node
// ============================================================
// shoe_benchmark.js — 真牌靴发牌模拟器 × 策略引擎随机基准对拍
// ------------------------------------------------------------
// 1) 按 8 副牌（416 张）+ 标准补牌规则生成随机牌靴（mulberry32 可复现随机）
// 2) 每手发牌前调用引擎 analyze()（经 replayAnalyzeRoad，与观察模式/复盘同一口径），
//    记录全部策略建议并与本手真实结果比对
// 3) 每策略输出：N、胜/负、命中率、Wilson 95%CI、基准命中率 p0（按押向比例加权）、
//    精确二项检验 p、BH-FDR q、含抽水单位均盈、庄/闲向命中率、判定
// 4) 输出 Markdown 报告（默认 shoe_benchmark_report.md）
//
// 用法:
//   node shoe_benchmark.js                         # 默认 80 靴
//   node shoe_benchmark.js --shoes 200 --seed 42
//   node shoe_benchmark.js --shoes 20 --cut 16 --out my_report.md
//
// 说明：对拍目的是检验「策略在纯随机牌靴上是否优于随机」。
// 百家乐是负期望游戏、每手近似独立，理论上除样本波动外任何形态策略都无法显著优于随机；
// 若某策略在随机牌靴上长期显著为负，说明其规则本身与牌路无关（或反向）。
// ============================================================

var fs = require('fs');
var path = require('path');

// ---------------- 参数解析 ----------------
var argv = process.argv.slice(2);
function argVal(name, def) {
  for (var i = 0; i < argv.length; i++) {
    if (argv[i] === name && i + 1 < argv.length) return argv[i + 1];
    if (argv[i].indexOf(name + '=') === 0) return argv[i].slice(name.length + 1);
  }
  return def;
}
var CFG = {
  shoes: parseInt(argVal('--shoes', '500'), 10) || 500,
  seed: parseInt(argVal('--seed', '42'), 10) || 42,
  cut: parseInt(argVal('--cut', '16'), 10),
  out: argVal('--out', 'shoe_benchmark_report.md'),
  html: argVal('--html', path.join(__dirname, 'index.html'))
};
if (CFG.cut < 0) CFG.cut = 0;
var QUIET = argv.indexOf('--quiet') >= 0;

// ---------------- 加载引擎（index.html 脚本 + 最小 DOM mock） ----------------
var html = fs.readFileSync(CFG.html, 'utf8');
var match = html.match(/<script>([\s\S]*)<\/script>/);
if (!match) { console.error('No <script> tag found in ' + CFG.html); process.exit(1); }

function mkEl() { return { style: {}, textContent: '', innerHTML: '', value: '', className: '', checked: false, scrollTop: 0, scrollLeft: 0, scrollHeight: 0, scrollWidth: 0, display: '', href: '', download: '', type: '', accept: '', files: null, classList: { add: function(){}, remove: function(){}, toggle: function(){}, contains: function(){ return false; } }, addEventListener: function(){}, removeEventListener: function(){}, querySelectorAll: function(){ return []; }, querySelector: function(){ return null; }, appendChild: function(){}, setAttribute: function(){}, getAttribute: function(){ return null; }, closest: function(){ return null; }, focus: function(){}, blur: function(){}, insertAdjacentHTML: function(){}, replaceChildren: function(){}, click: function(){} }; }
global.document = { getElementById: mkEl, querySelector: function(){ return null; }, querySelectorAll: function(){ return []; }, createElement: mkEl, createTextNode: function(t){ return { textContent: t, nodeType: 3 }; }, body: { appendChild: function(){}, style: {}, scrollTop: 0 }, addEventListener: function(){}, head: { appendChild: function(){} } };
global.localStorage = { getItem: function(k){ return this._d ? this._d[k] || null : null; }, setItem: function(k, v){ if (!this._d) this._d = {}; this._d[k] = v; }, removeItem: function(k){ if (this._d) delete this._d[k]; }, _d: {} };
var mw = { addEventListener: function(){}, removeEventListener: function(){}, showSaveFilePicker: null, showOpenFilePicker: null, location: { href: '', reload: function(){} }, navigator: {}, performance: { now: function(){ return Date.now(); } }, requestAnimationFrame: function(fn){ return setTimeout(fn, 0); }, cancelAnimationFrame: function(id){ clearTimeout(id); }, alert: function(){}, confirm: function(){ return true; }, Blob: function(){}, URL: { createObjectURL: function(){ return ''; }, revokeObjectURL: function(){} }, fetch: function(){ return Promise.reject(new Error()); }, indexedDB: null, localStorage: global.localStorage, document: global.document };
mw.self = mw; global.window = mw;
for (var mk in mw) { if (!global[mk]) global[mk] = mw[mk]; }
global.setTimeout = setTimeout; global.setInterval = setInterval; global.clearInterval = clearInterval;
global.showSaveFilePicker = null; global.showOpenFilePicker = null;

var _log = console.log, _warn = console.warn, _err = console.error;
if (QUIET) { console.log = function(){}; console.warn = function(){}; console.error = function(){}; }
var jsCode = match[1].replace(/\blet\b/g, 'var').replace(/\bconst\b/g, 'var');
eval(jsCode);
console.log = _log; console.warn = _warn; console.error = _err;

initState();
// 随机基准应对全部策略启用（含默认关闭的策略）
var enabledCount = 0;
for (var skey in STRATEGIES) { state.strategyEnabled[skey] = true; enabledCount++; }
state.observationMode = false;
state.isLiveMode = false;

// ---------------- 随机数（mulberry32，可复现） ----------------
function makeRng(seed) {
  var a = seed >>> 0;
  return function() {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
var rng = makeRng(CFG.seed);

// ---------------- 8 副牌发牌器（标准补牌规则） ----------------
// 13 种牌面（A,2..9,10,J,Q,K），8 副 × 4 张 = 32 张/牌面；点数：A=1..9，10/J/Q/K=0
var CARD_VALUE = [1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 0, 0, 0];
function buildShoeCards() {
  var shoe = [];
  for (var r = 0; r < 13; r++) {
    for (var i = 0; i < 32; i++) shoe.push(r);
  }
  return shoe;
}
function shuffle(arr, rnd) {
  for (var i = arr.length - 1; i > 0; i--) {
    var j = Math.floor(rnd() * (i + 1));
    var t = arr[i]; arr[i] = arr[j]; arr[j] = t;
  }
}
function dealOneShoe(rnd, cutRemain) {
  var shoe = buildShoeCards();
  shuffle(shoe, rnd);
  var pos = 0;
  var road = [];
  var counts = { n: 0, B: 0, P: 0, T: 0 };
  while (shoe.length - pos > cutRemain && shoe.length - pos >= 6) {
    var p1 = shoe[pos], p2 = shoe[pos + 1], b1 = shoe[pos + 2], b2 = shoe[pos + 3];
    pos += 4;
    var pv = (CARD_VALUE[p1] + CARD_VALUE[p2]) % 10;
    var bv = (CARD_VALUE[b1] + CARD_VALUE[b2]) % 10;
    var pt = pv, bt = bv, p3v = null;
    if (pv < 8 && bv < 8) { // 双方均非例牌
      if (pv <= 5) {
        p3v = CARD_VALUE[shoe[pos]];
        pos++;
        pt = (pv + p3v) % 10;
      }
      var drawB = false;
      if (p3v === null) {
        drawB = (bv <= 5);
      } else if (bv <= 2) {
        drawB = true;
      } else if (bv === 3) {
        drawB = (p3v !== 8);
      } else if (bv === 4) {
        drawB = (p3v >= 2 && p3v <= 7);
      } else if (bv === 5) {
        drawB = (p3v >= 4 && p3v <= 7);
      } else if (bv === 6) {
        drawB = (p3v === 6 || p3v === 7);
      }
      if (drawB) {
        bt = (bv + CARD_VALUE[shoe[pos]]) % 10;
        pos++;
      }
    }
    var out = (pt === bt) ? 'T' : (bt > pt ? 'B' : 'P');
    road.push(out);
    counts.n++;
    counts[out]++;
  }
  return { road: road, counts: counts };
}

// ---------------- 统计工具（与 risk_sim.py / StatsAnalyzer 同口径） ----------------
function lgammaJS(x) {
  var cof = [76.18009172947146, -86.50532032941677, 24.01409824083091, -1.231739572450155, 0.1208650973866179e-2, -0.5395239384953e-5];
  var y = x, tmp = x + 5.5;
  tmp -= (x + 0.5) * Math.log(tmp);
  var ser = 1.000000000190015;
  for (var j = 0; j < 6; j++) { y += 1; ser += cof[j] / y; }
  return -tmp + Math.log(2.5066282746310005 * ser / x);
}
function binomLogPmf(k, n, p) {
  return lgammaJS(n + 1) - lgammaJS(k + 1) - lgammaJS(n - k + 1) + k * Math.log(p) + (n - k) * Math.log(1 - p);
}
function exactBinomialTest(k, n, p0) {
  if (!n || n <= 0) return 1.0;
  if (p0 === undefined) p0 = 0.5;
  if (p0 <= 0 || p0 >= 1) return 1.0;
  var d = binomLogPmf(k, n, p0);
  var tot = 0;
  for (var i = 0; i <= n; i++) {
    var lp = binomLogPmf(i, n, p0);
    if (lp <= d + 1e-7) tot += Math.exp(lp);
  }
  return Math.min(1, tot);
}
function wilsonCI(k, n, z) {
  z = z || 1.959964;
  if (!n || n <= 0) return [0, 0];
  var p = k / n;
  var den = 1 + z * z / n;
  var center = (p + z * z / (2 * n)) / den;
  var half = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den;
  return [Math.max(0, center - half), Math.min(1, center + half)];
}
function bhQvalues(pvals) {
  var m = pvals.length;
  var order = [];
  for (var i = 0; i < m; i++) order.push(i);
  order.sort(function(a, b) { return pvals[a] - pvals[b]; });
  var q = new Array(m);
  var prev = 1.0;
  for (var rank = m; rank >= 1; rank--) {
    var idx = order[rank - 1];
    var val = Math.min(prev, pvals[idx] * m / rank);
    q[idx] = val;
    prev = val;
  }
  return q;
}
function fmtPct(x, nd) { return (x * 100).toFixed(nd === undefined ? 1 : nd) + '%'; }
function fmt3(x) { return x.toFixed(3); }

// 8 副牌理论：非和局中庄占比 qB = P(B)/(P(B)+P(P)) ≈ 0.50686（精确枚举：45.8597% / 44.6247%）
var QB_THEORY = 0.458597 / (0.458597 + 0.446247);

// ---------------- 主流程：发牌 → 引擎对拍 ----------------
var t0 = Date.now();
var agg = {}; // strategy -> {total,wins,losses,ties,bTotal,bWins,bLosses,bTies,pTotal,pWins,pLosses,pTies}
var shoeStats = { shoes: 0, hands: 0, B: 0, P: 0, T: 0, minHands: 1e9, maxHands: 0 };

for (var si = 0; si < CFG.shoes; si++) {
  var sh = dealOneShoe(rng, CFG.cut);
  shoeStats.shoes++;
  shoeStats.hands += sh.counts.n;
  shoeStats.B += sh.counts.B;
  shoeStats.P += sh.counts.P;
  shoeStats.T += sh.counts.T;
  if (sh.counts.n < shoeStats.minHands) shoeStats.minHands = sh.counts.n;
  if (sh.counts.n > shoeStats.maxHands) shoeStats.maxHands = sh.counts.n;

  var arr;
  try {
    arr = replayAnalyzeRoad(sh.road);
  } catch (e) {
    console.error('靴 #' + si + ' 重放异常，已跳过: ' + e.message);
    continue;
  }
  for (var ai = 0; ai < arr.length; ai++) {
    var r = arr[ai];
    var key = r.strategy;
    if (!agg[key]) {
      agg[key] = { total: 0, wins: 0, losses: 0, ties: 0,
        bTotal: 0, bWins: 0, bLosses: 0, bTies: 0,
        pTotal: 0, pWins: 0, pLosses: 0, pTies: 0 };
    }
    var a = agg[key];
    a.total += r.total; a.wins += r.wins; a.losses += r.losses; a.ties += r.ties;
    a.bTotal += r.bTotal; a.bWins += r.bWins; a.bLosses += r.bLosses; a.bTies += r.bTies;
    a.pTotal += r.pTotal; a.pWins += r.pWins; a.pLosses += r.pLosses; a.pTies += r.pTies;
  }
  if (!QUIET && ((si + 1) % 10 === 0 || si === CFG.shoes - 1)) {
    console.log('  ' + (si + 1) + '/' + CFG.shoes + ' 靴, 累计 ' + shoeStats.hands + ' 手, ' +
      ((Date.now() - t0) / 1000).toFixed(1) + 's');
  }
}
var elapsed = (Date.now() - t0) / 1000;

// ---------------- 汇总统计 ----------------
var rows = [];
var names = Object.keys(agg).sort();
for (var ni = 0; ni < names.length; ni++) {
  var name = names[ni];
  var s = agg[name];
  var n = s.wins + s.losses; // 非和局
  var bDec = s.bWins + s.bLosses;
  var pDec = s.pWins + s.pLosses;
  var nB = s.bTotal, nP = s.pTotal;
  var hit = n > 0 ? s.wins / n : 0;
  var ci = wilsonCI(s.wins, n);
  var p0 = n > 0 ? (bDec * QB_THEORY + pDec * (1 - QB_THEORY)) / n : 0.5;
  var pval = n > 0 ? exactBinomialTest(s.wins, n, p0) : 1;
  // 含庄抽水的单位均盈（平注 1 单位，非和局计）
  var ev = n > 0 ? (s.bWins * 0.95 + s.pWins * 1.0 - (s.bLosses + s.pLosses)) / n : 0;
  rows.push({
    name: name, total: s.total, n: n, wins: s.wins, losses: s.losses, ties: s.ties,
    hit: hit, ciLo: ci[0], ciHi: ci[1], p0: p0, p: pval, ev: ev,
    bN: bDec, bHit: bDec > 0 ? s.bWins / bDec : null,
    pN: pDec, pHit: pDec > 0 ? s.pWins / pDec : null,
    nB: nB, nP: nP, _q: 1
  });
}
var qs = bhQvalues(rows.map(function(x) { return x.p; }));
for (var qi = 0; qi < rows.length; qi++) {
  var rw = rows[qi];
  rw.q = qs[qi];
  if (rw.n < 30) rw.verdict = '样本不足';
  else if (rw.q < 0.05 && rw.hit > rw.p0) rw.verdict = '显著优于随机';
  else if (rw.q < 0.05 && rw.hit < rw.p0) rw.verdict = '显著劣于随机';
  else rw.verdict = '与随机无显著差异';
}
rows.sort(function(a, b) { return b.n - a.n; });

// ---------------- 控制台输出 ----------------
var sigPos = rows.filter(function(r) { return r.verdict === '显著优于随机'; });
var sigNeg = rows.filter(function(r) { return r.verdict === '显著劣于随机'; });
var insuf = rows.filter(function(r) { return r.verdict === '样本不足'; });
var bShare = shoeStats.hands ? shoeStats.B / shoeStats.hands : 0;
var pShare = shoeStats.hands ? shoeStats.P / shoeStats.hands : 0;
var tShare = shoeStats.hands ? shoeStats.T / shoeStats.hands : 0;

console.log('\n' + '='.repeat(64));
console.log('真牌靴随机基准对拍  靴数=' + shoeStats.shoes + '  总手数=' + shoeStats.hands +
  '  耗时=' + elapsed.toFixed(1) + 's');
console.log('庄 ' + fmtPct(bShare, 2) + ' / 闲 ' + fmtPct(pShare, 2) + ' / 和 ' + fmtPct(tShare, 2) +
  '（理论 45.86% / 44.62% / 9.52%）');
console.log('策略 ' + rows.length + ' 个：显著优于随机 ' + sigPos.length + ' · 显著劣于随机 ' + sigNeg.length +
  ' · 样本不足 ' + insuf.length);
console.log('='.repeat(64));
for (var pi = 0; pi < rows.length; pi++) {
  var rr = rows[pi];
  console.log(
    (rr.name + '                    ').slice(0, 18) +
    ' N=' + String(rr.n).padStart(4) +
    ' 命中=' + (rr.n ? (rr.hit * 100).toFixed(1) + '%' : '   -').padStart(6) +
    ' CI[' + (rr.ciLo * 100).toFixed(1).padStart(5) + ',' + (rr.ciHi * 100).toFixed(1).padStart(5) + ']' +
    ' p=' + rr.p.toFixed(4) + ' q=' + rr.q.toFixed(4) +
    ' EV=' + (rr.ev >= 0 ? '+' : '') + rr.ev.toFixed(3) + ' -> ' + rr.verdict
  );
}

// ---------------- Markdown 报告 ----------------
var L = [];
function add(s) { L.push(s); }
var now = new Date();
add('# 真牌靴随机基准对拍报告（8 副牌 · 标准补牌规则）');
add('');
add('- 生成时间: ' + now.toISOString().slice(0, 19).replace('T', ' '));
add('- 牌靴数: ' + shoeStats.shoes + '（每靴 8 副牌 416 张，标准补牌规则，剩余 ≤ ' + CFG.cut + ' 张时切靴；每靴 ' +
  shoeStats.minHands + '–' + shoeStats.maxHands + ' 手）');
add('- 总手数: ' + shoeStats.hands.toLocaleString() + '；庄 / 闲 / 和 = ' + shoeStats.B + ' / ' + shoeStats.P + ' / ' + shoeStats.T +
  '（' + fmtPct(bShare, 2) + ' / ' + fmtPct(pShare, 2) + ' / ' + fmtPct(tShare, 2) + '，理论 45.86% / 44.62% / 9.52%）');
add('- 随机种子: ' + CFG.seed + '（同一 seed 结果可复现）');
add('- 引擎: `' + path.basename(CFG.html) + '` 的 `analyze()`（' + enabledCount + ' 个策略全部启用；经 `replayAnalyzeRoad` 逐手重放，与观察模式/复盘同一口径）');
add('- 耗时: ' + elapsed.toFixed(1) + ' 秒');
add('');
add('## 1. 牌靴分布校验');
add('');
var seB = Math.sqrt(bShare * (1 - bShare) / Math.max(shoeStats.hands, 1));
add('| 结果 | 模拟占比 | 理论值 | 偏差（标准误数） |');
add('|---|---:|---:|---:|');
add('| 庄 | ' + fmtPct(bShare, 2) + ' | 45.86% | ' + ((bShare - 0.4586) / seB).toFixed(2) + 'σ |');
add('| 闲 | ' + fmtPct(pShare, 2) + ' | 44.62% | ' + ((pShare - 0.4462) / seB).toFixed(2) + 'σ |');
add('| 和 | ' + fmtPct(tShare, 2) + ' | 9.52% | ' + ((tShare - 0.0952) / seB).toFixed(2) + 'σ |');
add('');
add('> 发牌器分布应与理论值一致（|偏差| 一般 < 2σ），说明随机牌靴生成正确。');
add('');
add('## 2. 策略命中率 vs 随机基准');
add('');
add('口径：命中 = 建议方向与开奖结果一致（和局不计）；**基准 p0** = 按该策略庄/闲下注比例加权的理论非和命中概率（押庄 50.69% / 押闲 49.31%）；'
  + 'p = 精确二项检验（双侧）；q = BH-FDR 校正（' + rows.length + ' 个策略）；**单位均盈** = 平注 1 单位含庄 5% 抽水的每注平均盈亏。');
add('');
add('| 策略 | N(非和) | 胜/负 | 命中率 | Wilson 95%CI | 基准 p0 | 精确二项 p | FDR q | 单位均盈 | 庄向命中率 (n) | 闲向命中率 (n) | 判定 |');
add('|---|---:|---:|---:|---|---:|---:|---:|---:|---|---|---|');
for (var ri = 0; ri < rows.length; ri++) {
  var r2 = rows[ri];
  var ci = r2.n > 0 ? '[' + (r2.ciLo * 100).toFixed(1) + '%, ' + (r2.ciHi * 100).toFixed(1) + '%]' : '—';
  var bStr = r2.bN > 0 ? (r2.bHit * 100).toFixed(1) + '% (' + r2.bN + ')' : '—';
  var pStr = r2.pN > 0 ? (r2.pHit * 100).toFixed(1) + '% (' + r2.pN + ')' : '—';
  add('| ' + r2.name + ' | ' + r2.n + ' | ' + r2.wins + '/' + r2.losses + ' | ' + (r2.n > 0 ? fmtPct(r2.hit) : '—') +
    ' | ' + ci + ' | ' + (r2.n > 0 ? fmtPct(r2.p0, 1) : '—') + ' | ' + r2.p.toFixed(4) + ' | ' + r2.q.toFixed(4) +
    ' | ' + (r2.n > 0 ? (r2.ev >= 0 ? '+' : '') + r2.ev.toFixed(3) : '—') + ' | ' + bStr + ' | ' + pStr + ' | ' + r2.verdict + ' |');
}
add('');
add('## 3. 结论摘要');
add('');
add('- 共测试 **' + rows.length + '** 个策略（至少触发过 1 次建议）；经 BH-FDR 校正后：**显著优于随机 ' + sigPos.length +
  ' 个**、**显著劣于随机 ' + sigNeg.length + ' 个**、与随机无显著差异 ' +
  (rows.length - sigPos.length - sigNeg.length - insuf.length) + ' 个、样本不足(N<30) ' + insuf.length + ' 个。');
if (sigPos.length > 0) {
  add('- ⚠️ 显著优于随机的策略：' + sigPos.map(function(r) { return r.name + '（' + fmtPct(r.hit) + ', N=' + r.n + ', q=' + r.q.toFixed(3) + '）'; }).join('、') +
    ' —— 在随机牌靴上为正通常意味着样本波动或规则内含可用形态；请用更多靴数复核后再判断。');
} else {
  add('- 没有任何策略在随机牌靴上显著优于随机（符合「牌路形态不含预测信息、长期期望为负」的数学预期）。');
}
if (sigNeg.length > 0) {
  add('- 显著劣于随机的策略：' + sigNeg.map(function(r) { return r.name + '（' + fmtPct(r.hit) + ', N=' + r.n + '）'; }).join('、') +
    ' —— 这些策略的规则在纯随机牌靴上系统性低于基准。');
}
add('- 样本不足的策略：' + (insuf.length ? insuf.map(function(r) { return r.name + '(' + r.n + ')'; }).join('、') : '无') +
  '；可加大 `--shoes` 或换 `--seed` 增加样本。');
add('');
add('## 4. 方法与口径');
add('');
add('- **发牌器**：8 副牌 416 张（13 种牌面各 32 张）；标准补牌规则（例牌停牌、闲 0-5 补、庄按闲第三张牌规则补牌）；'
  + '剩余 ≤ ' + CFG.cut + ' 张切靴换新靴（与赌场切牌类似，不模拟烧牌——对概率无影响）。');
add('- **对拍方式**：每靴生成完整庄/闲/和路单后，用 `replayAnalyzeRoad(road)` 从第 4 手起逐手调用 `analyze()` 取全部建议，'
  + '与本手真实结果比对；与观察模式 `recommendations` 统计口径一致（`长龙观望` 等带方向的提示型建议也按建议方向计入）。');
add('- **统计**：Wilson 95%CI；精确二项检验 H0 为基准命中概率 p0；BH-FDR 控制多重比较假阳性；'
  + '不涉及策略评分/仲裁后的最终下注建议，测的是每个策略的原始命中率。');
add('- 本报告只描述策略在随机牌靴上的统计表现，不构成任何盈利保证；百家乐每手近似独立、期望为负。');
add('');

var outPath = path.isAbsolute(CFG.out) ? CFG.out : path.join(__dirname, CFG.out);
fs.writeFileSync(outPath, L.join('\n'), 'utf8');
console.log('\n报告已写入: ' + outPath);
process.exit(0); // 引擎脚本自带 setInterval 定时器，这里显式退出
