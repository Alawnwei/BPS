# 0009 根因分析报告 - P1-4 信号消失时注码保持

> **执行角色**: A1 (根因分析师)
> **分析方法**: 代码追踪 + 因果链分析
> **完成时间**: 2026-07-29
> **问题性质**: 注码计算不一致 (Data Inconsistency)

---

## 一、问题定义

| 项目 | 内容 |
|------|------|
| **问题代码** | 信号减弱/消失后，注码建议未同步降级 |
| **影响范围** | 实战模式、注码建议显示 |
| **严重程度** | P1 (中高) - 可能导致过注 |
| **触发条件** | 高信心信号存在后，信号减弱但未完全消失 |

---

## 二、问题场景

### 场景 1: 信号减弱 (最常见)
```
时间线:
T0: 3连庄 → "等龙打法" 信号 → confidence="中" → 注码 4%
T1: 4连庄 → "等龙打法" 信号 → confidence="中" → 注码 4%
T2: 断了！出闲 → 新信号 = "单跳" → confidence="低" → 注码 3%
                                                    ↑ 这里正确降级

但如果 T2 信号弱，进入"时间衰减":
T0: 3连庄 → "等龙打法" → confidence="中"
T1: 过了2手才出结果 → timeDecayMultiplier = 0.6
                              ↓
    期望: confToTier("中") × 0.6 = 2.4%
    实际: confToTier("中") = 4% (没有应用衰减!)
```

### 场景 2: 信号完全消失
```
T0: 5连庄 → "追趋势" → confidence="高" → 注码 4%
T1: 路单乱了，无清晰信号 → addFallback → confidence="低" 或 "极低"
                              ↓
    这部分代码是正确的 (有回退机制)
```

---

## 三、根因代码定位

### 3.1 时间衰减机制存在但未完整应用

**位置 1: [05-analyze.js](file:///C:/AlanAIWorld/BPS/src/05-analyze.js#L1086-L1103)**
```javascript
// ✅ 时间衰减计算正确 (Line 1086-1103)
var timeDecayMultiplier = 1.0;
for (var tdi = 0; tdi < signals.length; tdi++) {
    // ... 根据信号延迟计算衰减系数
    // 范围: 1.0 (及时) → 0.5 (延迟5手以上)
}
```

**位置 2: [06-render.js](file:///C:/AlanAIWorld/BPS/src/06-render.js#L479)**
```javascript
// ✅ 渲染层应用了衰减 (Line 479)
var finalMultiplier = analysis.betSizeMultiplier || 1.0;
// 用于显示建议注码
```

**位置 3: [06-render.js](file:///C:/AlanAIWorld/BPS/src/06-render.js#L987)**
```javascript
// ❌ 这里没有应用衰减! (Line 987)
const tier = confToTier(analysis.betAdvice.confidence, analysis.betAdvice.strategy);
const rec = Math.round(state.capital * tier.pct);
// 期望: tier.pct * timeDecayMultiplier
// 实际: tier.pct (直接用!)
```

### 3.2 confToTier 函数签名设计缺陷

**位置: [06-render.js](file:///C:/AlanAIWorld/BPS/src/06-render.js#L378)**
```javascript
// 当前签名: 只接收 confidence 和 strategyName
function confToTier(confidence, strategyName) {
    // ... 不接收任何衰减系数
}
```

---

## 四、因果链分析

```mermaid
graph LR
    A[信号产生<br/>confidence=高] --> B[时间延迟<br/>timeDecayMultiplier=0.6]
    B --> C[路径1: render显示<br/>应用了衰减 ✓]
    B --> D[路径2: 注码建议<br/>未应用衰减 ✗]
    C --> E[UI显示:<br/>建议注码×0.6]
    D --> F[输入框显示:<br/>推荐注码=完整值]
    E --> G[用户可能理解为小注]
    F --> H[用户可能按完整值下注]
    G --> I[安全✓]
    H --> J[过注风险✗]
```

---

## 五、影响分析

| 影响维度 | 当前状态 | 风险 | 出现概率 |
|---------|---------|------|---------|
| **显示一致性** | 不一致 (渲染层 vs 建议层) | 低 | 100% (每次衰减都触发) |
| **用户决策** | 可能误判注码大小 | 中 | 中 (用户看输入框) |
| **实际下注** | 如果用户手动输入 | 低 | 低 (多数用户按建议) |
| **系统信誉** | 显示不一致降低信任 | 中 | 高 |

---

## 六、代码证据汇总

### 正确应用衰减的路径
```
analyze() → betSizeMultiplier = timeDecayMultiplier × riskAdjustment
    ↓
renderBetAdvice() → 显示建议注码 (已乘 finalMultiplier) ✓
```

### 未应用衰减的路径
```
analyze() → betAdvice.confidence (原始值)
    ↓
renderBetInput() → confToTier(confidence) → 显示推荐值 (未乘衰减) ✗
```

### 关键代码片段

**06-render.js Line 460-480 (正确路径):**
```javascript
var tier = confToTier(sug.confidence, sug.strategy);
// tier.pct = 0.04 (高)

// ... 
var recommendedBet = Math.round(state.capital * tier.pct);
// ...

// ✅ 应用了衰减
var finalMultiplier = analysis.betSizeMultiplier || 1.0;
recommendedBet = Math.round(recommendedBet * finalMultiplier);
```

**06-render.js Line 987 (错误路径):**
```javascript
// ❌ 没有应用 analysis.betSizeMultiplier!
const tier = confToTier(analysis.betAdvice.confidence, analysis.betAdvice.strategy);
const rec = Math.round(state.capital * tier.pct);
// rec = capital * 0.04 (完整值，应该乘以衰减系数)
```

---

## 七、问题分类

| 类型 | 描述 | 修复难度 |
|------|------|---------|
| **A. 显示不一致** | UI 两处显示的注码不同 | 低 |
| **B. 设计缺陷** | confToTier 不考虑上下文 | 中 |
| **C. 防御性缺失** | 没有强制衰减检查 | 低 |

---

## 八、修复优先级

| 优先级 | 修复点 | 说明 |
|--------|--------|------|
| **P0** | Line 987 添加衰减 | 最直接的问题 |
| **P1** | confToTier 支持衰减参数 | 长期架构改进 |
| **P2** | 添加单元测试覆盖 | 防止回归 |

---

## 九、后续步骤

等待 A2 (方案设计师) 提出具体修复方案。
