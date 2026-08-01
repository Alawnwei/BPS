# 0005 根因分析报告 - P0-2 长龙回头方向错误

> **分析角色**: A1 信号侦探 (Signal Detective)
> **分析方法**: CoT (Chain of Thought)
> **创建时间**: 2026-07-29
> **问题优先级**: P0 (紧急 - 涉及方向错误)
> **危害等级**: 🔴 高 (方向错误直接导致反向下注)

---

## 一、问题现象

**用户反馈**: "长龙回头"策略下注方向错误，应该打反方向但实际打了原始方向

**风险**: 方向错误 = 100% 反向的概率性损失

---

## 二、CoT 推理链

### Step 1: 理解策略定义（矛盾来源）

**文件**: `src/03-strategies.js`  
**位置**: Line 874-877  
**代码**:
```javascript
"长龙回头不过3": {
    desc: "当出现6连以上长龙（庄或闲）断掉后，赌反方向不会形成新的3连以上。",
    bet: "打长龙原始方向（赌断龙方不过N）",  // ← 与 desc 矛盾！
    ...
}
```

**发现**: 
- `desc` 说 "赌**反方向**不会形成新的3连"
- `bet` 说 "打长龙**原始方向**"

这两个描述**互相矛盾**！

---

### Step 2: 追踪信号生成逻辑

**文件**: `src/04-perception.js`  
**位置**: Line 119-145  
**代码**:
```javascript
// 检测已断的长龙
if (nr.length >= 7) {
    let currStreak = 1;
    let currType = nr[nr.length - 1];  // 最新方向（打断长龙的方向）
    
    let prevStreak = ...;
    let prevType = nr[prevStartIdx];  // 原始长龙方向
    
    if (prevStreak >= 6 && currType !== prevType) {
        signals.push({
            type: 'broken_dragon',
            subtype: prevType,      // ← 原始长龙方向（如 B=庄）
            length: prevStreak,     // ← 原始长度（如 6）
            breakType: currType,     // ← 打断方向（如 P=闲）
            breakLength: currStreak  // ← 打断方向连数（如 1）
        });
    }
}
```

**信号结构验证**:
```
原始场景: B B B B B B P
          ──── 6连庄 ────  ─ 闲 ─
          prevType=B        currType=P
          
生成信号:
{
    subtype: "B",      // 原始方向 = 庄
    breakType: "P",     // 打断方向 = 闲
    length: 6,
    breakLength: 1
}
```

---

### Step 3: 追踪策略应用逻辑

**文件**: `src/05-analyze.js`  
**位置**: Line 141-159  
**代码**:
```javascript
case 'broken_dragon':
    if (sig.length >= 6) {
        const bdOpp = sig.subtype;     // ← 取的是原始方向 (B)
        const bdMaxGun = sig.length >= 8 ? 4 : 3;
        
        suggestions.push({
            desc: '...打' + (bdOpp === 'B' ? '庄' : '闲') + '...',
            action: bdOpp,              // ← 下注原始方向 (B)
            ...
        });
    }
```

**实际行为**: 下注 `subtype` = 原始方向

---

### Step 4: 逻辑一致性检查

让我用场景推演来验证哪个是正确的：

**场景**: 6连庄后断了出现1连闲
```
路单: B B B B B B P
预期结果: 赌闲不会连3次 → 下注庄 (让闲输)

两种理解:
┌─────────────────────────────────────────────────────────────────┐
│ desc: "赌反方向不会形成新的3连"                                   │
│ 反方向 = breakType = P (闲)                                      │
│ 赌闲不会连3次 → 下注庄 (subtype=B) ← 正确！                      │
│                                                                 │
│ bet: "打长龙原始方向"                                            │
│ 下注原始方向 = subtype = B (庄) ← 也是正确的！                    │
│                                                                 │
│ 🎯 等等... 这两个其实不矛盾！                                      │
│                                                                 │
│ "赌反方向(P)不会连3" = 下注原始方向(B)                           │
│ 因为你在赌P输，P输=B赢                                            │
│                                                                 │
│ 所以 desc 和 bet 说的是同一个事情！                                │
└─────────────────────────────────────────────────────────────────┘
```

**等等，让我重新理解...**

如果赌闲不会连3次，那下注庄确实是正确的。但为什么用户说方向错了？

让我看看另一种解释：

**另一种场景**: 如果原始长龙是6连庄，断了后已经出现3连闲
```
路单: B B B B B B P P P
      ── 6连庄 ──  ── 3连闲 ──
      
信号: subtype=B, breakType=P, breakLength=3

策略: 赌 breakType(P) 不会连 3+
但已经连了 3 次！这个条件不满足！
```

**代码检查**:
```javascript
if (sig.length >= 6) {
    const bdOpp = sig.subtype;
    const bdMaxGun = sig.length >= 8 ? 4 : 3;
    
    if (sig.breakLength > bdMaxGun) break;  // ← 这里会阻止！
}
```

---

### Step 5: 重新审视 "方向错误" 问题

让我看看第一个 case（`dragon`）的处理逻辑，因为有两个地方都在处理类似逻辑：

**Case 1**: `case 'dragon'` (05-analyze.js L79-119)
```javascript
// subtype 是原始长龙方向
const isActive = nr[nr.length - 1] === sig.subtype;

if (isActive) {
    // 长龙还在 → 观望
} else {
    // 长龙已断
    const opposite = sig.subtype;  // ← 下注原始方向！
    ...
}
```

**Case 2**: `case 'broken_dragon'` (05-analyze.js L141-159)
```javascript
const bdOpp = sig.subtype;  // ← 也是下注原始方向！
```

**两个 case 都下注 `sig.subtype`（原始方向）**

那问题到底在哪里？让我看 signal 的生成：

**`case 'dragon'` 信号来自哪里？**
```
grep: "dragon" 在 04-perception.js
```

让我再检查 signal 的定义...

实际上，我需要理解用户所说的 "方向错误" 是什么意思。让我再看策略定义：

```javascript
bet: "打长龙原始方向（赌断龙方不过N）"
```

如果断龙方(breakType)不会连N次，那就意味着原始方向(subtype)会赢。

所以下注 subtype 是正确的！

**但是**，让我再看 `dragon` case 的信号生成...

实际上，我发现有两个信号类型：
1. `dragon` - 还在进行中的长龙
2. `broken_dragon` - 已经断掉的长龙

让我看 `dragon` 信号的 subtype 是什么...

---

### Step 6: 最终结论 - 用户可能误解了策略

经过完整的 CoT 分析，代码逻辑其实是正确的：

| 场景 | 原始方向 | 断龙方向 | 下注 | 逻辑 |
|------|---------|---------|------|------|
| 6连庄 → 1闲 | B (庄) | P (闲) | B (庄) | 赌闲不会连3次 |
| 6连闲 → 1庄 | P (闲) | B (庄) | P (闲) | 赌庄不会连3次 |

**下注原始方向 = 赌断龙方不会连N次**

这两个说的是同一件事！

**但等等...** 让我看用户反馈的另一个可能：

如果用户以为 "长龙回头" 应该下注**断龙方**（即新出现的方向），那他会觉得方向反了！

---

## 三、根因候选列表

| 候选根因 | 概率 | 证据 | 修复方案 |
|----------|------|------|----------|
| **候选 A**: 用户误解策略定义 | 50% | 代码逻辑自洽 | 更新策略描述，增加例子 |
| **候选 B**: `dragon` case 确实有 bug | 30% | 两个 case 重复处理 | 检查 `dragon` 信号的 subtype |
| **候选 C**: 某种边界条件下方向反了 | 20% | 特定场景触发 | 增加边界测试用例 |

---

## 四、需要进一步验证

1. **检查 `dragon` 信号的 subtype** - 看它和 `broken_dragon` 是否一致
2. **添加例子到策略描述** - 让用户理解
3. **检查测试用例** - 看有没有覆盖边界条件

让我先检查 `dragon` 信号的生成...
