#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成中英文对照可视化报告 (Lieflat R09 数据故事仪表盘 · Porcelain 色系).

报告模板: R09 Data Story Dashboard (1080px, 4 图 + 6 KPI, Porcelain)
页内 4 图 (保留模板原图型, 换真实数据):
  图A F1 rung bars      → 4 状态平均持续月数
  图B F2 hairline line  → 健康度 80 月时序 (带正负)
  图C F4 tick donut     → 状态分布占比
  图D L15 ballot tally  → 验证四维可信度
"""
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.report_generator import calculate_state_duration_stats
from src.db import Database


def load_monthly():
    """读取归档月度状态，不调用会写库的状态机。"""
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    with Database(cfg["data"]["db_path"], read_only=True) as db:
        return db.load_monthly(), cfg


def build_data(monthly, cfg=None):
    vc = monthly["state"].value_counts()
    n = len(monthly)
    stats = calculate_state_duration_stats(monthly)
    states = ["EXPANSION", "OVERHEAT", "CONTRACTION", "BOTTOMING"]
    cur = monthly.iloc[-1]
    val = (cfg or {}).get("validation", {})
    spec = val.get("spec_version", "rev_mom_v1")
    status = val.get("status", "实验口径")
    return {
        "spec": spec,
        "status": status,
        "badge": f"口径: {spec} ({status}) · 信息图不参与验收",
        "n": n,
        "health": [round(float(v), 2) for v in monthly["health_score"].tolist()],
        "dates": [d.strftime("%y/%m") for d in monthly["trade_date"]],
        "duration": [round(stats.get(s, {"mean_duration": 0})["mean_duration"], 1) for s in states],
        "pct": [round(vc.get(s, 0) / n * 100) for s in ["OVERHEAT", "CONTRACTION", "EXPANSION", "BOTTOMING"]],
        "cur_state": cur["state"],
        "cur_health": int(cur["health_score"]),
        "cur_csad": round(float(cur["csad"]), 4),
        "cur_month": cur["trade_date"].strftime("%Y-%m"),
        "cur_hold": int(monthly.groupby((monthly["state"] != monthly["state"].shift()).cumsum()).size().iloc[-1]),
    }


# 验证四维可信度 (0-100, 经验打分, 非精确测量)
# 单一数据源: 修改需同步 docs/VALIDATION.md
# 注: 当前为营收 momentum 口径, 回撤优势已消失, 故不再显示 "RISK AVOIDED 83%"
VALIDATION = [
    ["PERMUTATION P<0.0001", 100],   # 置换检验: CSAD regime 3.66月 vs 随机 2.00月, 信号非噪音
    ["DIRECTION MATCH 0%", 0],       # 事件验证: 当前实测 ±2月窗口匹配率 0% (0/3/2)
    ["NO DOWNSIDE EDGE", 0],         # 回测: 当前回撤 -69.2% > 买入持有 -63.7%, 无下行优势
    ["OUT-OF-SAMPLE PENDING", 20],   # 样本外: 尚未做严格分段验证
]

# 状态显示名 (缩写 / 中文 / 英文)
STATE_LABEL = {
    "EXPANSION":   ("EXP", "扩张期", "Expansion"),
    "OVERHEAT":    ("OVH", "过热期", "Overheat"),
    "CONTRACTION": ("CON", "收缩期", "Contraction"),
    "BOTTOMING":   ("BTM", "筑底期", "Bottoming"),
}


def build_kpi(lang, d):
    """KPI 卡: 状态/健康度/CSAD/持续期从 d 实时生成, 验证结论用常驻数字."""
    st = d["cur_state"]
    abbr, zh_name, en_name = STATE_LABEL.get(st, (st[:3], st, st))
    health = f"{d['cur_health']:+d}" if d["cur_health"] != 0 else "0"
    csad = f"{d['cur_csad']:.4f}"
    hold = d["cur_hold"]
    growth = d.get("revenue_growth")
    growth_text = f"{growth:+.1f}%" if growth is not None else "N/A"
    coverage = d.get("revenue_coverage", "0")
    fraction = d.get("coverage_fraction", 0)
    period = d.get("revenue_period", "")
    if lang == "zh":
        return [
            ["当前状态", f"{st} {zh_name}", abbr, 0.85],
            ["健康度指数", "三维度打分 momentum+dispersion+credit", health, 1.0],
            ["行业分化度", "CSAD 横截面绝对离散度", csad, 0.3],
            ["营收增速", f"{period} 同比均值 · 覆盖 {coverage} 家", growth_text, fraction],
            ["状态持续", f"截至 {d['cur_month']}", f"{hold}月", min(hold / 9, 1.0)],
            ["置换显著性", "CSAD 信号非随机噪音", "p<0.0001", 1.0],
        ]
    return [
        ["Current state", f"{st} · {en_name}", abbr, 0.85],
        ["Health index", "momentum + dispersion + credit", health, 1.0],
        ["Dispersion", "CSAD cross-sectional abs. deviation", csad, 0.3],
        ["Revenue growth", f"{period} YoY · {coverage} firms", growth_text, fraction],
        ["State duration", f"as of {d['cur_month']}", f"{hold}mo", min(hold / 9, 1.0)],
        ["Permutation sig.", "CSAD signal non-random", "p<0.0001", 1.0],
    ]

TEXT = {
    "zh": {
        "title": "新能源行业景气度仪表盘",
        "topbar_l": "INDUSTRYPULSE / PORCELAIN",
        "topbar_r": "行业景气度与周期状态 · 2020-2026",
        "h1": "新能源行业，现在处于周期哪个位置？",
        "dek": "整合 30 家上市公司的分化度、信用环境与营收动量，用四状态机定位行业周期。",
        "meta_n": "80 个月度状态观测",
        "meta_d": "CSAD 分化度 · Phi 信用利差 · 营收动量<br><b>滚动历史分位数，财报按报告期对齐</b>",
        "flow": [["数据形状", 40], ["指标", 236], ["状态", 420], ["判断", 580]],
        "glance_h2": "AT A GLANCE",
        "glance_ex": "四张图回答：行业分化多大？健康度怎么走？状态怎么分布？信号可信吗？",
        "cell_a_claim": "四状态平均持续月数",
        "cell_a_micro": "ONE RUNG = ONE MONTH · 半马尔可夫记忆性",
        "cell_a_src": "F1 RUNG BARS · 状态持续期统计",
        "cell_b_claim": "健康度指数 80 月时序",
        "cell_b_micro": "ONE DOT = ONE MONTH · 红点=当前",
        "cell_b_src": "F2 HAIRLINE LINE · 健康度 -3~+3",
        "cell_c_claim": "状态分布占比",
        "cell_c_micro": "ONE TICK = ONE PERCENT · 顺时针读",
        "cell_c_src": "F4 TICK DONUT · 80 月状态构成",
        "cell_d_claim": "验证四维可信度",
        "cell_d_micro": "ONE TICK = 1% · 各维度独立 0-100",
        "cell_d_src": "L15 BALLOT TALLY · 多方法证据评级",
        "rail_h2": "归档研究说明",
        "rail_intro": "本页仅供内部诊断，不对外输出 PE/VC 周期建议。健康度由三个维度的分数相加得到。",
        "legend": [["主数据", "hero"], ["辅助数据", "aux"], ["空值/背景", "empty"], ["参考线", "ideal"]],
        "warn": "状态机是周期描述工具，非事件预测工具。",
        "warn_s": "CSAD 信号非随机（置换 p<0.0001），但状态-事件时点对应弱，价值在 regime 识别。",
        "src": "数据来源\n新浪行情(30家) · 中债信用利差 · 同花顺财务",
        "logo": "INDUSTRY\nPULSE",
    },
    "en": {
        "title": "New Energy Industry Pulse Dashboard",
        "topbar_l": "INDUSTRYPULSE / PORCELAIN",
        "topbar_r": "INDUSTRY CYCLE STATE · 2020-2026",
        "h1": "Where does new energy sit in its cycle?",
        "dek": "Dispersion, credit environment and revenue momentum across 30 listed firms, fused into a four-state cycle machine.",
        "meta_n": "80 monthly state observations",
        "meta_d": "CSAD dispersion · Phi credit spread · revenue momentum<br><b>Expanding quantiles, financials aligned by reporting period</b>",
        "flow": [["SHAPE", 40], ["METRIC", 236], ["STATE", 420], ["CALL", 580]],
        "glance_h2": "AT A GLANCE",
        "glance_ex": "Four charts: how dispersed? where is health? how are states distributed? how trustworthy?",
        "cell_a_claim": "Mean regime duration by state",
        "cell_a_micro": "ONE RUNG = ONE MONTH · semi-Markov memory",
        "cell_a_src": "F1 RUNG BARS · regime duration stats",
        "cell_b_claim": "Health index, 80-month series",
        "cell_b_micro": "ONE DOT = ONE MONTH · red = current",
        "cell_b_src": "F2 HAIRLINE LINE · health -3 to +3",
        "cell_c_claim": "State distribution share",
        "cell_c_micro": "ONE TICK = ONE PERCENT · clockwise",
        "cell_c_src": "F4 TICK DONUT · 80-month composition",
        "cell_d_claim": "Validation confidence, four axes",
        "cell_d_micro": "ONE TICK = 1% · independent 0-100",
        "cell_d_src": "L15 BALLOT TALLY · multi-method evidence",
        "rail_h2": "RESEARCH ARCHIVE",
        "rail_intro": "For internal research only. This experimental model provides no PE/VC investment guidance.",
        "legend": [["Primary", "hero"], ["Secondary", "aux"], ["Empty / bg", "empty"], ["Reference", "ideal"]],
        "warn": "The state machine describes cycles — it does not predict event timing.",
        "warn_s": "CSAD signal is non-random (permutation p<0.0001), but state-event correspondence is weak; value lies in regime identification.",
        "src": "Sources\nSina quotes (30 firms) · China credit spread · THS financials",
        "logo": "INDUSTRY\nPULSE",
    },
}


def render(lang, d):
    t = TEXT[lang]
    legend_items = "".join(
        '<span class="it"><span class="sw ' + c + '"></span>' + n + '</span>'
        for n, c in t["legend"]
    )
    html = HTML_TEMPLATE.replace("{{", "\x00").replace("}}", "\x01")  # 临时标记避免误伤
    html = html.replace("\x00", "{").replace("\x01", "}")  # 还原 JS/CSS 花括号
    return (html
        .replace("__LANG__", lang)
        .replace("__TITLE__", t["title"])
        .replace("__TOPBAR_L__", t["topbar_l"])
        .replace("__TOPBAR_R__", t["topbar_r"])
        .replace("__H1__", t["h1"])
        .replace("__DEK__", t["dek"])
        .replace("__META_N__", t["meta_n"])
        .replace("__META_D__", t["meta_d"])
        .replace("__FLOW_JSON__", json.dumps(t["flow"]))
        .replace("__GLANCE_H2__", t["glance_h2"])
        .replace("__GLANCE_EX__", t["glance_ex"])
        .replace("__CELL_A_CLAIM__", t["cell_a_claim"])
        .replace("__CELL_A_MICRO__", t["cell_a_micro"])
        .replace("__CELL_A_SRC__", t["cell_a_src"])
        .replace("__CELL_B_CLAIM__", t["cell_b_claim"])
        .replace("__CELL_B_MICRO__", t["cell_b_micro"])
        .replace("__CELL_B_SRC__", t["cell_b_src"])
        .replace("__CELL_C_CLAIM__", t["cell_c_claim"])
        .replace("__CELL_C_MICRO__", t["cell_c_micro"])
        .replace("__CELL_C_SRC__", t["cell_c_src"])
        .replace("__CELL_D_CLAIM__", t["cell_d_claim"])
        .replace("__CELL_D_MICRO__", t["cell_d_micro"])
        .replace("__CELL_D_SRC__", t["cell_d_src"] + " · " + d["badge"])
        .replace("__RAIL_H2__", t["rail_h2"])
        .replace("__RAIL_INTRO__", t["rail_intro"])
        .replace("__LEGEND_ITEMS__", legend_items)
        .replace("__KPI_JSON__", json.dumps(build_kpi(lang, d)))
        .replace("__WARN__", t["warn"])
        .replace("__WARN_S__", t["warn_s"] + f" · 口径 {d['spec']} ({d['status']}, 仅内部诊断)")
        .replace("__SRC__", t["src"])
        .replace("__LOGO__", t["logo"])
        .replace("__HEALTH_JSON__", json.dumps(d["health"]))
        .replace("__DATES_JSON__", json.dumps(d["dates"]))
        .replace("__DUR_JSON__", json.dumps(d["duration"]))
        .replace("__PCT_JSON__", json.dumps(d["pct"]))
        .replace("__VAL_JSON__", json.dumps(VALIDATION))
        .replace("__CAT4__", "['#081F5C','#334EAC','#7096D1','#BAD6EB']")
        .replace("__N__", str(d["n"])))


HTML_TEMPLATE = """<!doctype html>
<html lang="__LANG__">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>__TITLE__</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Noto+Sans+SC:wght@400;500;700;900&display=swap" rel="stylesheet">
<style>
  :root{{--bg:#F7F2EB;--txt:#081F5C;--mut:rgba(8,31,92,.60);--lab:rgba(8,31,92,.72);
    --faint:rgba(8,31,92,.32);--grid:rgba(8,31,92,.16);--data:#334EAC;--data2:#7096D1;
    --hero:#081F5C;--faintdata:#BAD6EB;--panel:rgba(8,31,92,.045)}}
  *{{margin:0;padding:0;box-sizing:border-box}}
  body{{background:var(--bg);color:var(--txt);font-family:'Inter','Noto Sans SC',sans-serif;
    -webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums lining-nums;
    display:flex;justify-content:center;padding:52px 28px}}
  .sheet{{width:1080px;max-width:1080px}}
  .topbar{{display:flex;justify-content:space-between;align-items:baseline;
    border-bottom:1px solid var(--txt);padding-bottom:12px}}
  .topbar .l{{font-size:14px;font-weight:800;letter-spacing:.18em}}
  .topbar .r{{font-size:10px;font-weight:600;letter-spacing:.2em;color:var(--mut)}}
  .hero{{display:grid;grid-template-columns:360px 1fr;gap:56px;margin-top:44px;align-items:center}}
  .hero h1{{font-size:48px;font-weight:900;line-height:1.32;letter-spacing:.02em}}
  .hero .dek{{font-size:13px;line-height:1.9;color:var(--lab);margin-top:20px;max-width:320px}}
  .hero .meta{{margin-top:26px}}
  .hero .meta .n{{font-size:15px;font-weight:700}}
  .hero .meta .d{{font-size:11px;color:var(--mut);line-height:1.8;margin-top:4px}}
  .hero .meta .d b{{color:var(--data);font-weight:700}}
  .fig svg{{width:100%;height:auto;display:block}}
  svg text{{font-family:'Inter','Noto Sans SC',sans-serif}}
  .dotrule{{border-top:1px dotted var(--faint);margin-top:44px}}
  .main{{display:grid;grid-template-columns:1fr 300px;gap:56px;margin-top:40px}}
  .glance>.ttl{{display:flex;align-items:baseline;gap:18px;border-bottom:1px solid var(--txt);padding-bottom:14px}}
  .glance>.ttl h2{{font-size:34px;font-weight:800;letter-spacing:.06em}}
  .glance>.ttl .ex{{font-size:11px;color:var(--mut);line-height:1.6}}
  .g2{{display:grid;grid-template-columns:1fr 1fr;gap:40px;margin-top:30px}}
  .cell .claim{{font-size:15px;font-weight:800;letter-spacing:.02em}}
  .cell .micro{{font-size:9.5px;font-weight:600;letter-spacing:.14em;color:var(--mut);margin:5px 0 10px}}
  .cell .panel{{background:var(--panel);padding:18px 14px 12px}}
  .cell .srcline{{font-size:9px;font-weight:600;letter-spacing:.12em;color:var(--faint);margin-top:9px}}
  .rail h2{{font-size:28px;font-weight:800;letter-spacing:.04em;line-height:1.2;
    border-bottom:1px solid var(--txt);padding-bottom:14px}}
  .rail .intro{{font-size:11.5px;line-height:1.95;color:var(--lab);margin-top:18px}}
  .legend{{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;margin-top:20px}}
  .legend .it{{display:flex;align-items:center;gap:7px;font-size:10.5px;font-weight:600}}
  .legend .sw{{width:13px;height:13px;flex:none}}
  .legend .sw.hero{{background:var(--hero)}}
  .legend .sw.aux{{background:var(--data2)}}
  .legend .sw.empty{{border:1.5px solid var(--hero);background:transparent}}
  .legend .sw.ideal{{border:1.5px dotted var(--data);background:transparent}}
  .kgrid{{display:grid;grid-template-columns:1fr 1fr;gap:26px 20px;margin-top:28px}}
  .kpi .h{{font-size:13px;font-weight:800;border-top:1px solid var(--txt);padding-top:8px}}
  .kpi .d{{font-size:9px;color:var(--mut);line-height:1.5;margin:3px 0 8px}}
  .kpi .box{{border:1.5px dotted var(--faint);padding:12px 12px 10px;position:relative}}
  .kpi .box .v{{font-size:20px;font-weight:800;text-align:right;letter-spacing:-.02em}}
  .kpi .box .bar{{height:11px;margin-top:10px;display:flex}}
  .kpi .box .bar i{{display:block;height:100%}}
  .foot{{margin-top:52px;border-top:1px solid var(--txt);padding-top:14px;
    display:grid;grid-template-columns:1fr 1fr 1fr;gap:20px;align-items:start}}
  .foot .warn{{font-size:10px;font-weight:700;color:var(--data);line-height:1.7}}
  .foot .warn small{{display:block;font-weight:500;color:var(--mut)}}
  .foot .src{{font-size:9.5px;color:var(--mut);line-height:1.7;letter-spacing:.06em;white-space:pre-line}}
  .foot .logo{{text-align:right;font-size:15px;font-weight:800;letter-spacing:.14em;line-height:1.5;white-space:pre-line}}
  .pop{{transform-box:fill-box;transform-origin:center;animation:pop .5s cubic-bezier(.2,.7,.3,1.3) both}}
  @keyframes pop{{from{{transform:scale(0)}}to{{transform:none}}}}
  .fade{{animation:fade .9s ease both}}
  @keyframes fade{{from{{opacity:0}}}}
  .draw{{stroke-dasharray:1;stroke-dashoffset:1;animation:draw 1s cubic-bezier(.4,0,.2,1) both}}
  @keyframes draw{{to{{stroke-dashoffset:0}}}}
  @media(max-width:640px){{body{{padding:24px 10px}}}}
  @media(prefers-reduced-motion:reduce){{.pop,.fade{{animation:none}}.draw{{animation:none;stroke-dasharray:none;stroke-dashoffset:0}}}}
</style>
</head>
<body>
<div class="sheet">
  <div class="topbar">
    <span class="l">__TOPBAR_L__</span>
    <span class="r">__TOPBAR_R__</span>
  </div>
  <div class="hero">
    <div>
      <h1>__H1__</h1>
      <div class="dek">__DEK__</div>
      <div class="meta">
        <div class="n">__META_N__</div>
        <div class="d">__META_D__</div>
      </div>
    </div>
    <div><div class="fig"><svg id="flow" viewBox="0 0 620 220" preserveAspectRatio="xMidYMid meet"></svg></div></div>
  </div>
  <div class="dotrule"></div>
  <div class="main">
    <div class="glance">
      <div class="ttl">
        <h2>__GLANCE_H2__</h2>
        <span class="ex">__GLANCE_EX__</span>
      </div>
      <div class="g2">
        <div class="cell">
          <div class="claim">__CELL_A_CLAIM__</div>
          <div class="micro">__CELL_A_MICRO__</div>
          <div class="panel fig"><svg id="rungs" viewBox="0 0 400 320" preserveAspectRatio="xMidYMid meet"></svg></div>
          <div class="srcline">__CELL_A_SRC__</div>
        </div>
        <div class="cell">
          <div class="claim">__CELL_B_CLAIM__</div>
          <div class="micro">__CELL_B_MICRO__</div>
          <div class="panel fig"><svg id="dayline" viewBox="0 0 400 320" preserveAspectRatio="xMidYMid meet"></svg></div>
          <div class="srcline">__CELL_B_SRC__</div>
        </div>
        <div class="cell">
          <div class="claim">__CELL_C_CLAIM__</div>
          <div class="micro">__CELL_C_MICRO__</div>
          <div class="panel fig"><svg id="tickdonut" viewBox="0 0 400 320" preserveAspectRatio="xMidYMid meet"></svg></div>
          <div class="srcline">__CELL_C_SRC__</div>
        </div>
        <div class="cell">
          <div class="claim">__CELL_D_CLAIM__</div>
          <div class="micro">__CELL_D_MICRO__</div>
          <div class="panel fig"><svg id="tally" viewBox="0 0 400 300" preserveAspectRatio="xMidYMid meet"></svg></div>
          <div class="srcline">__CELL_D_SRC__</div>
        </div>
      </div>
    </div>
    <div class="rail">
      <h2>__RAIL_H2__</h2>
      <div class="intro">__RAIL_INTRO__</div>
      <div class="legend">__LEGEND_ITEMS__</div>
      <div class="kgrid" id="kpis"></div>
    </div>
  </div>
  <div class="foot">
    <div class="warn">__WARN__<small>__WARN_S__</small></div>
    <div class="src">__SRC__</div>
    <div class="logo">__LOGO__</div>
  </div>
</div>
<script>
const NS='http://www.w3.org/2000/svg';
const el=(p,t,a)=>{{const n=document.createElementNS(NS,t);for(const k in a)n.setAttribute(k,a[k]);p.appendChild(n);return n}};
const txt=(p,a,s)=>{{const n=el(p,'text',a);n.textContent=s;return n}};
const tip=(n,s)=>{{const t=document.createElementNS(NS,'title');t.textContent=s;n.appendChild(t)}};
const rnd=(i,k)=>Math.abs(((i*73856093)^(k*19349663))%1000)/1000;
const D2R=Math.PI/180;
const pol=(cx,cy,r,deg)=>[cx+r*Math.cos(deg*D2R),cy+r*Math.sin(deg*D2R)];
const obsReveal=(id,fn)=>{{const n=document.getElementById(id);const go=()=>{{n.innerHTML='';fn(n)}};const io=new IntersectionObserver(es=>{{if(es[0].isIntersecting){{go();io.disconnect()}}}},{{threshold:.3}});io.observe(n);n.style.cursor='pointer';n.addEventListener('click',go)}};
const BG='#F7F2EB',TXT='#081F5C',MUT='rgba(8,31,92,.60)',LAB='rgba(8,31,92,.72)',FAINT='rgba(8,31,92,.32)';
const FLOOR='rgba(8,31,92,.24)',GRID='rgba(8,31,92,.16)';
const DATA='#334EAC',DATA2='#7096D1',HERO='#081F5C',FAINTDATA='#BAD6EB';
const CAT4=__CAT4__;

/* 刊头弧线流程装饰 */
const FLOW=__FLOW_JSON__;
(()=>{
obsReveal('flow',s=>{{
  const OY=178;
  el(s,'line',{{x1:16,y1:OY,x2:604,y2:OY,stroke:GRID,'stroke-width':.8,class:'fade'}});
  const O=FLOW[0][1];
  const arc=(toX,stroke,sw,op,dl)=>{{const r=(toX-O)/2,ry=Math.min(150,r);el(s,'path',{{d:`M${{O}} ${{OY}} A${{r}} ${{ry}} 0 0 1 ${{toX}} ${{OY}}`,fill:'none',stroke,'stroke-width':sw,opacity:op,pathLength:1,class:'draw',style:`animation-delay:${{dl}}s;animation-duration:1s`}})}};
  arc(FLOW[1][1],FAINTDATA,1.3,.95,.2);
  arc(FLOW[3][1],DATA2,1.1,.6,.35);
  arc(FLOW[2][1],DATA,3,1,.55);
  FLOW.forEach(([name,x],i)=>{{
    el(s,'circle',{{cx:x,cy:OY,r:i===0||i===3?4:2.6,fill:i===0||i===3?HERO:DATA,class:'pop',style:`animation-delay:${{.3+i*.12}}s`}});
    txt(s,{{x,y:OY+22,'font-size':9.5,'font-weight':700,fill:i===0||i===3?TXT:MUT,'text-anchor':'middle','letter-spacing':'.14em',class:'fade',style:`animation-delay:${{.4+i*.12}}s`}},name);
  }});
}});
}})();

/* 图A · F1 rung bars · 4 状态平均持续月数 */
const DUR=__DUR_JSON__;
const ST=['EXPANSION','OVERHEAT','CONTRACTION','BOTTOMING'];
(()=>{
obsReveal('rungs',s=>{{
  const x0=i=>56+i*72,base=266,step=6.5,HW=18;
  DUR.forEach((v,i)=>{{
    const x=x0(i);
    for(let k=0;k<v;k++){{
      const y=base-k*step,w=HW-1.5+rnd(k+1,i+2)*3;
      el(s,'line',{{x1:x-w,y1:y,x2:x+w,y2:y,stroke:DATA,'stroke-width':1.8,opacity:.85+rnd(k+2,i+4)*.15,class:'fade',style:`animation-delay:${{i*.08+k*.012}}s`}});
      if(k%5===4)el(s,'circle',{{cx:x+HW+4.5,cy:y,r:.8,fill:FAINT,class:'fade',style:`animation-delay:${{i*.08+k*.012}}s`}});
    }}
    const topY=base-(Math.max(v-1,0))*step;
    const num=txt(s,{{x,y:v>0?topY-10:base-10,'font-size':11,'font-weight':800,fill:TXT,'text-anchor':'middle',class:'fade',style:`animation-delay:${{.4+i*.08}}s`}},v);
    tip(num,ST[i]+' — '+v+' months mean');
    txt(s,{{x,y:base+18,'font-size':7,'font-weight':700,fill:MUT,'text-anchor':'middle','letter-spacing':'.08em',class:'fade',style:`animation-delay:${{i*.08}}s`}},ST[i]);
  }});
  el(s,'line',{{x1:28,y1:base+4,x2:372,y2:base+4,stroke:GRID,'stroke-width':.8,class:'fade'}});
  txt(s,{{x:200,y:306,'font-size':7,'font-weight':600,fill:FAINT,'text-anchor':'middle','letter-spacing':'.12em',class:'fade',style:'animation-delay:.9s'}},'ONE RUNG = ONE MONTH · DOT MARKS EVERY FIFTH');
}});
}})();

/* 图B · F2 hairline line · 健康度 80 月时序 (带正负) */
const HEALTH=__HEALTH_JSON__;
const DATES=__DATES_JSON__;
(()=>{
obsReveal('dayline',s=>{{
  const N=HEALTH.length,x=i=>30+i*(346/(N-1)),base=160,map=v=>base-v*24;
  for(let i=0;i<N;i++)el(s,'line',{{x1:x(i),y1:base,x2:x(i),y2:base-(HEALTH[i]>=0?7:-7),stroke:FLOOR,'stroke-width':.6,class:'fade',style:`animation-delay:${{i*.005}}s`}});
  el(s,'line',{{x1:24,y1:base,x2:376,y2:base,stroke:GRID,'stroke-width':.8,class:'fade'}});
  el(s,'line',{{x1:24,y1:map(3),x2:376,y2:map(3),stroke:FAINTDATA,'stroke-width':.6,'stroke-dasharray':'2 3',class:'fade'}});
  el(s,'line',{{x1:24,y1:map(-3),x2:376,y2:map(-3),stroke:FAINTDATA,'stroke-width':.6,'stroke-dasharray':'2 3',class:'fade'}});
  const top=[...HEALTH.keys()].sort((a,b)=>HEALTH[b]-HEALTH[a]).slice(0,3);
  const pts=HEALTH.map((v,i)=>x(i)+' '+map(v)).join(' L ');
  el(s,'path',{{d:'M'+pts,fill:'none',stroke:DATA,'stroke-width':2,pathLength:1,class:'draw',style:'animation-duration:1.2s'}});
  HEALTH.forEach((v,i)=>{{
    const big=top.includes(i),last=i===N-1;
    const dot=el(s,'circle',{{cx:x(i),cy:map(v),r:last?4.5:big?3.5:1.8,fill:last?HERO:(big?HERO:DATA),stroke:last?HERO:DATA,'stroke-width':0,class:'pop',style:`animation-delay:${{.2+i*.012}}s`}});
    tip(dot,DATES[i]+' — health '+v);
    if(big||last)txt(s,{{x:x(i),y:map(v)-10,'font-size':9,'font-weight':800,fill:TXT,'text-anchor':'middle',style:`paint-order:stroke;stroke:${{BG}};stroke-width:3px;animation-delay:${{1+i*.005}}s`,class:'fade'}},v);
  }});
  [[0,DATES[0]],[Math.floor(N/2),DATES[Math.floor(N/2)]],[N-1,DATES[N-1]]].forEach(([i,m])=>txt(s,{{x:x(i),y:base+18,'font-size':7,'font-weight':600,fill:MUT,'text-anchor':'middle','letter-spacing':'.08em',class:'fade'}},m));
  txt(s,{{x:200,y:306,'font-size':7,'font-weight':600,fill:FAINT,'text-anchor':'middle','letter-spacing':'.12em',class:'fade',style:'animation-delay:1.1s'}},'ONE DOT = ONE MONTH · DASHED = ±3 BOUND · RED = CURRENT');
}});
}})();

/* 图C · F4 tick donut · 状态分布占比 */
const PCT=__PCT_JSON__;
const SL=[['OVERHEAT',PCT[0],CAT4[0]],['CONTRACTION',PCT[1],CAT4[1]],['EXPANSION',PCT[2],CAT4[2]],['BOTTOMING',PCT[3],CAT4[3]]];
(()=>{
obsReveal('tickdonut',s=>{{
  const cx=200,cy=148,R0=64;let k0=0;
  SL.forEach(([name,v,shade],si)=>{{
    for(let k=0;k<v;k++){{
      const idx=k0+k,a=idx*3.6-90,len=12+rnd(idx+1,si+2)*6;
      const [x1,y1]=pol(cx,cy,R0,a),[x2,y2]=pol(cx,cy,R0+len,a);
      el(s,'line',{{x1,y1,x2,y2,stroke:shade,'stroke-width':1.9,class:'fade',style:`animation-delay:${{idx*.012}}s`}});
      if(idx%10===0){{const [dx,dy]=pol(cx,cy,R0-5,a);el(s,'circle',{{cx:dx,cy:dy,r:.8,fill:FAINT,class:'fade',style:`animation-delay:${{idx*.012}}s`}})}}
    }}
    if(v>0){{const mid=(k0+v/2)*3.6-90,[lx,ly]=pol(cx,cy,R0+38,mid),[gx,gy]=pol(cx,cy,R0+20,mid);el(s,'line',{{x1:gx,y1:gy,x2:lx,y2:ly,stroke:FAINT,'stroke-width':.7,'stroke-dasharray':'1 3',class:'fade',style:`animation-delay:${{.6+si*.1}}s`}});const anc=Math.cos(mid*D2R)>0.3?'start':Math.cos(mid*D2R)<-0.3?'end':'middle';const lab=txt(s,{{x:lx,y:ly+3,'font-size':8,'font-weight':800,fill:shade,'text-anchor':anc,'letter-spacing':'.06em',style:`paint-order:stroke;stroke:${{BG}};stroke-width:3px;animation-delay:${{.65+si*.1}}s`,class:'fade'}},name+' · '+v);tip(lab,name+' — '+v+'% of months')}}
    k0+=v;
  }});
  txt(s,{{x:cx,y:cy-2,'font-size':22,'font-weight':800,fill:TXT,'text-anchor':'middle',class:'fade',style:'animation-delay:.9s'}},String(__N__));
  txt(s,{{x:cx,y:cy+14,'font-size':7,'font-weight':600,fill:MUT,'text-anchor':'middle','letter-spacing':'.1em',class:'fade',style:'animation-delay:.9s'}},'MONTHS · ONE TICK = 1%');
  txt(s,{{x:200,y:296,'font-size':7,'font-weight':600,fill:FAINT,'text-anchor':'middle','letter-spacing':'.12em',class:'fade',style:'animation-delay:1.1s'}},'TWELVE O’CLOCK IS ZERO · DOT MARKS EVERY TENTH · CLOCKWISE');
}});
}})();

/* 图D · L15 ballot tally · 验证四维可信度 */
const ASK=__VAL_JSON__;
(()=>{
obsReveal('tally',s=>{{
  ASK.forEach(([name,v],i)=>{{
    const base=68+i*60;
    txt(s,{{x:26,y:base-26,'font-size':7,'font-weight':700,fill:MUT,'letter-spacing':'.08em',class:'fade',style:`animation-delay:${{i*.1}}s`}},name);
    el(s,'line',{{x1:26,y1:base,x2:374,y2:base,stroke:GRID,'stroke-width':.8,class:'fade',style:`animation-delay:${{i*.1}}s`}});
    for(let k=0;k<100;k++){{
      const x=26+k*3.48,picked=k<v;
      const h=picked?12+rnd(k+1,i+2)*5:4.5+rnd(k+1,i+5)*2;
      el(s,'line',{{x1:x,y1:base,x2:x,y2:base-h,stroke:picked?(i===0?HERO:DATA):FAINTDATA,'stroke-width':picked?1.6:1,opacity:picked?1:.85,class:'fade',style:`animation-delay:${{i*.1+k*.006}}s`}});
      if(k%10===0)el(s,'circle',{{cx:x,cy:base+4.5,r:.9,fill:FAINTDATA,class:'fade',style:`animation-delay:${{i*.1+k*.006}}s`}});
    }}
    const lab=txt(s,{{x:26+(v-1)*3.48+9,y:base-11,'font-size':11,'font-weight':800,fill:i===0?HERO:DATA,style:`paint-order:stroke;stroke:${{BG}};stroke-width:3px;animation-delay:${{.5+i*.1}}s`,class:'fade'}},v);
    tip(lab,v+' of 100 — '+name);
  }});
  txt(s,{{x:200,y:292,'font-size':7,'font-weight':600,fill:FAINT,'text-anchor':'middle','letter-spacing':'.12em',class:'fade',style:'animation-delay:1.1s'}},'ONE TICK = 1% · DOT MARKS EVERY TENTH');
}});
}})();

/* 右栏 KPI 卡 */
const KPI=__KPI_JSON__;
(()=>{
const box=document.getElementById('kpis');
KPI.forEach(([h,d,v,fill])=>{{
  const k=document.createElement('div');k.className='kpi';
  k.innerHTML=`<div class="h">${{h}}</div><div class="d">${{d}}</div><div class="box"><div class="v">${{v}}</div><div class="bar"><i style="width:${{fill*100}}%;background:${{DATA}}"></i><i style="width:${{(1-fill)*72}}%;background:${{FAINTDATA}}"></i></div></div>`;
  box.appendChild(k);
}});
}})();
</script>
<script>
(()=>{
  const sheet=document.querySelector('.sheet');const W=1080;
  const fit=()=>{{const cs=getComputedStyle(document.body);const avail=document.documentElement.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight);sheet.style.zoom=Math.min(1,avail/W)}};
  fit();addEventListener('resize',fit);
}})();
</script>
</body>
</html>
"""


def render_to_html(lang, d):
    """render → 完整 HTML (替换占位符)."""
    t = TEXT[lang]
    raw = render(lang, d)
    # render 已用 format 注入; 但模板里 JS 的 {{ }} 已被 format 转义, 需还原
    # 实际 render 用 .format 时 {{ }} → { }, 这里直接返回 render 结果
    return raw


def revenue_snapshot(cfg):
    """展示样本截止日内最近报告期的等权均值及实际覆盖数。"""
    with Database(cfg["data"]["db_path"], read_only=True) as db:
        if not db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='financials'"
        ).fetchone():
            return {}
        fin = db.load_financials()
    if "revenue_growth" not in fin:
        return {}
    valid = fin.loc[fin["report_date"] <= cfg["data"]["end_date"]].dropna(subset=["revenue_growth"])
    if valid.empty:
        return {}
    period = valid["report_date"].max()
    latest = valid.loc[valid["report_date"] == period]
    covered = latest["code"].nunique()
    total = len(cfg["industry"]["stock_pool"])
    return {
        "coverage_fraction": covered / total if total else 0,
        "revenue_growth": latest["revenue_growth"].mean(),
        "revenue_period": period[:7],
        "revenue_coverage": f"{covered}/{total}",
    }


def write_dashboards(monthly, cfg, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    d = build_data(monthly, cfg)
    d.update(revenue_snapshot(cfg))
    stem = f"industrypulse_{cfg['industry']['name']}_{cfg['data']['end_date'].replace('-', '')}"
    for lang in ("zh", "en"):
        path = output / f"{stem}.{lang}.html"
        path.write_text(render(lang, d), encoding="utf-8")
        print(f"[OK] {lang.upper()}: {path}")


def main():
    monthly, cfg = load_monthly()
    write_dashboards(monthly, cfg, "report")


if __name__ == "__main__":
    main()
