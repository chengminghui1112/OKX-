"""
OKX 永续合约 BTC-USDT-SWAP 十二时辰四价查询工具（单文件，零第三方依赖）。

启动后浏览器打开 http://127.0.0.1:8765
输入：日期 + 12 个时辰的自定义起止时间（默认按标准时辰）+ 勾选是否查询
输出：全时段 + 勾选时辰的 OHLC + 走势方向描述。
"""

import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---- 配置 --------------------------------------------------------------

INST_ID = "BTC-USDT-SWAP"        # OKX 永续合约 BTC-USDT
BASE_URL = "https://www.okx.com"
BAR = "1m"                       # 底部周期，1 分钟最细
LIMIT = 100                      # OKX 单次最多 100 根
import os

PORT = int(os.environ.get("PORT", 8765))
TIMEOUT = 15                     # 秒

# OKX /api/v5/market/history-candles 返回字段顺序：
# [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
IDX_TS, IDX_O, IDX_H, IDX_L, IDX_C = 0, 1, 2, 3, 4

# 标准十二时辰（默认值）
SHICHEN_DEFAULT = [
    ("子时", "23:00", "01:00"),
    ("丑时", "01:00", "03:00"),
    ("寅时", "03:00", "05:00"),
    ("卯时", "05:00", "07:00"),
    ("辰时", "07:00", "09:00"),
    ("巳时", "09:00", "11:00"),
    ("午时", "11:00", "13:00"),
    ("未时", "13:00", "15:00"),
    ("申时", "15:00", "17:00"),
    ("酉时", "17:00", "19:00"),
    ("戌时", "19:00", "21:00"),
    ("亥时", "21:00", "23:00"),
]


def _ts_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000)


def fetch_candles(start_ms: int, end_ms: int) -> list[list[str]]:
    """
    拉取 [start_ms, end_ms) 区间内的 1 分钟 K 线原始数据（升序返回）。
    """
    out: list[list[str]] = []
    cursor = end_ms
    max_pages = 200
    for _ in range(max_pages):
        params = {
            "instId": INST_ID,
            "bar": BAR,
            "after": str(cursor),
            "limit": str(LIMIT),
        }
        url = f"{BASE_URL}/api/v5/market/history-candles?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 OKX-OHLC"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise RuntimeError(f"请求 OKX 失败: {e}")

        if payload.get("code") != "0":
            raise RuntimeError(f"OKX 返回错误: code={payload.get('code')} msg={payload.get('msg')}")

        data = payload.get("data") or []
        if not data:
            break

        out.extend(data)
        oldest_ts = int(data[-1][IDX_TS])
        if oldest_ts <= start_ms:
            break
        cursor = oldest_ts
        if cursor <= 0:
            break

    out.sort(key=lambda r: int(r[IDX_TS]))
    in_range = [r for r in out if start_ms <= int(r[IDX_TS]) < end_ms]
    return in_range


def aggregate_ohlc(rows: list[list[str]], start_ms: int, end_ms: int) -> dict:
    """把区间内的 1m K 线聚合为区间 OHLC + 走势描述。"""
    if not rows:
        return {
            "rows": 0,
            "open": None, "high": None, "low": None, "close": None,
            "first_ts": None, "last_ts": None,
            "direction": "无数据",
        }
    opens = [float(r[IDX_O]) for r in rows]
    highs = [float(r[IDX_H]) for r in rows]
    lows = [float(r[IDX_L]) for r in rows]
    closes = [float(r[IDX_C]) for r in rows]
    first_ts = int(rows[0][IDX_TS])
    last_ts = int(rows[-1][IDX_TS])

    o, h, l, c = opens[0], max(highs), min(lows), closes[-1]
    direction = describe_direction(opens, highs, lows, closes)
    return {
        "rows": len(rows),
        "open": o, "high": h, "low": l, "close": c,
        "first_ts": _from_ms(first_ts).strftime("%H:%M:%S"),
        "last_ts": _from_ms(last_ts).strftime("%H:%M:%S"),
        "direction": direction,
    }


def describe_direction(opens, highs, lows, closes) -> str:
    """
    基于 20 分钟移动平均线 (MA20) 的拐点描述涨跌过程。
    拐点定义：MA20 方向改变（上涨→下跌 或 下跌→上涨）且该拐点与上一拐点价差 > 100 USDT。
    输出格式：开盘初期下跌 XX USDT，反弹 XX USDT，随后回落 XX USDT...
    """
    if not opens:
        return "无数据"
    n = len(closes)
    if n < 21:
        return f"数据不足（需≥21根K线计算MA20，当前{n}根）"

    o, c = opens[0], closes[-1]

    # 计算 MA20：从第20根K线(索引19)开始，每根对应前20根收盘价均值
    ma20 = []
    for i in range(19, n):
        ma20.append(sum(closes[i-19:i+1]) / 20)

    ma_len = len(ma20)
    if ma_len < 3:
        return "MA20 数据点不足"

    # 计算 MA20 的一阶差分（斜率）
    diff = [ma20[i] - ma20[i-1] for i in range(1, ma_len)]

    # 标记趋势方向：1=上涨, -1=下跌, 0=横盘(忽略微小变化)
    trend = []
    for d in diff:
        if d > 0.05:
            trend.append(1)
        elif d < -0.05:
            trend.append(-1)
        else:
            trend.append(0)

    # 寻找拐点：趋势方向改变 且 与上一拐点价差 > 100 USDT
    # 拐点位于趋势改变的那个位置（即 diff 变号的位置）
    turns = []  # 每项: (ma20索引, 价格, 该拐点前的趋势方向)
    last_turn_price = ma20[0]
    last_turn_dir = 0  # 0=未确定, 1=上涨, -1=下跌

    for i, t in enumerate(trend):
        if t == 0:
            continue
        if last_turn_dir == 0:
            last_turn_dir = t
            continue
        if t != last_turn_dir:
            # 方向发生改变，拐点在 ma20[i+1] 处
            curr_price = ma20[i+1]
            price_diff = abs(curr_price - last_turn_price)
            if price_diff > 100:
                turns.append((i+1, curr_price, 'up' if last_turn_dir == 1 else 'down'))
                last_turn_price = curr_price
                last_turn_dir = t

    # 生成描述
    segments = []

    if not turns:
        total_change = c - o
        if abs(total_change) < 10:
            return f"全时段横盘震荡，开盘 {o:.1f} → 收盘 {c:.1f}，涨跌幅 < 10 USDT"
        direction = "上涨" if total_change > 0 else "下跌"
        return f"全时段单边{direction} {abs(total_change):.1f} USDT（{o:.1f} → {c:.1f}），无有效拐点(波动<100USDT)"

    # 有拐点：从开盘到第一个拐点
    first_turn_idx, first_turn_price, first_turn_dir = turns[0]
    change_first = first_turn_price - o
    if abs(change_first) >= 10:
        if change_first > 0:
            segments.append(("上涨", change_first))
        else:
            segments.append(("下跌", abs(change_first)))

    # 中间拐点
    for idx in range(1, len(turns)):
        prev_idx, prev_price, prev_dir = turns[idx-1]
        curr_idx, curr_price, curr_dir = turns[idx]
        change = curr_price - prev_price
        if abs(change) < 10:
            continue
        # 根据实际价格变化方向命名
        if change > 0:
            segments.append(("上涨", change))
        else:
            segments.append(("下跌", abs(change)))

    # 最后一个拐点到收盘
    last_turn_idx, last_turn_price, last_turn_dir = turns[-1]
    final_change = c - last_turn_price
    if abs(final_change) >= 10:
        if final_change > 0:
            segments.append(("上涨", final_change))
        else:
            segments.append(("下跌", abs(final_change)))

    # 合并连续同方向
    merged = []
    for action, amount in segments:
        if merged and merged[-1][0] == action:
            merged[-1] = (action, merged[-1][1] + amount)
        else:
            merged.append((action, amount))

    # 生成描述字符串（根据位置添加前缀）
    desc_parts = []
    for i, (action, amt) in enumerate(merged):
        prefix = ""
        if i == 0:
            prefix = "开盘初期"
        elif i == len(merged) - 1:
            prefix = "尾盘"
        else:
            prefix = ""

        if action == "上涨":
            if prefix:
                desc_parts.append(f"{prefix}上涨 {amt:.1f} USDT")
            else:
                desc_parts.append(f"反弹 {amt:.1f} USDT")
        else:
            if prefix:
                desc_parts.append(f"{prefix}下跌 {amt:.1f} USDT")
            else:
                desc_parts.append(f"回落 {amt:.1f} USDT")

    # 汇总
    total_change = c - o
    desc = "，".join(desc_parts)
    desc += f"，全时段{'上涨' if total_change > 0 else '下跌' if total_change < 0 else '平盘'} {abs(total_change):.1f} USDT（{o:.1f}→{c:.1f}）"

    return desc


def query_ohlc(date_str: str, t_start: str, t_end: str) -> dict:
    """
    date_str: 'YYYY-MM-DD'
    t_start / t_end: 'HH:MM'
    用户输入的结束时间 t_end 代表"截至该分钟结束"，即包含 t_end 那根 K 线。
    例如 07:32-09:32 表示包含 07:32 到 09:32 共 121 根 1m K 线。
    """
    date_str = date_str.strip()
    t_start = t_start.strip()
    t_end = t_end.strip()
    day = datetime.strptime(f"{date_str} {t_start}", "%Y-%m-%d %H:%M")
    end = datetime.strptime(f"{date_str} {t_end}", "%Y-%m-%d %H:%M")
    if end <= day:
        end = end + timedelta(days=1)

    # 结束时间往后推 1 分钟，使区间包含用户指定的结束那分钟
    end = end + timedelta(minutes=1)

    start_ms = _ts_ms(day)
    end_ms = _ts_ms(end)
    rows = fetch_candles(start_ms, end_ms)
    agg = aggregate_ohlc(rows, start_ms, end_ms)
    return {
        "instId": INST_ID,
        "bar": BAR,
        "query": {
            "range_start": day.strftime("%Y-%m-%d %H:%M"),
            "range_end": (end - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"),
        },
        **agg,
    }


# ---- HTTP 服务 --------------------------------------------------------

HTML_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>OKX BTC-USDT 永续 · 十二时辰四价</title>
<style>
  :root{
    --bg:#0b0e11; --card:#141a21; --line:#232b36; --txt:#e7ebee;
    --dim:#8b95a1; --accent:#f0b90b; --green:#16c784; --red:#ea3943;
    --blue:#4da3ff; --purple:#c084fc;
  }
  *{box-sizing:border-box;}
  body{margin:0;font-family:-apple-system,"Segoe UI","PingFang SC",sans-serif;
       background:var(--bg);color:var(--txt);line-height:1.5;}
  .wrap{max-width:1100px;margin:0 auto;padding:24px 16px 60px;}
  h1{font-size:18px;font-weight:600;margin:0 0 4px;}
  .sub{color:var(--dim);font-size:13px;margin-bottom:20px;}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px;}
  .grid-inputs{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;}
  .shichen{display:flex;align-items:center;gap:8px;padding:8px 10px;background:#0f1318;border:1px solid var(--line);border-radius:8px;transition:border-color .2s;}
  .shichen:hover{border-color:var(--accent);}
  .shichen input[type="checkbox"]{width:16px;height:16px;accent-color:var(--accent);cursor:pointer;flex-shrink:0;}
  .shichen .name{font-weight:600;color:var(--accent);min-width:44px;font-size:13px;}
  .shichen .time-inputs{display:flex;gap:6px;flex:1;}
  .shichen input[type="time"]{flex:1;padding:6px 8px;background:#0b0e11;border:1px solid var(--line);color:var(--txt);border-radius:4px;font-size:12px;}
  .shichen input[type="time"]:focus{outline:none;border-color:var(--accent);}
  .shichen .sep{color:var(--dim);font-size:12px;}
  .actions{display:flex;gap:10px;margin-top:16px;flex-wrap:wrap;align-items:center;}
  button{padding:10px 20px;background:var(--accent);color:#1a1203;border:none;border-radius:6px;font-weight:600;font-size:14px;cursor:pointer;}
  button:hover{filter:brightness(1.05);}
  button:disabled{opacity:.5;cursor:default;}
  button.secondary{background:#2a3340;color:var(--txt);}
  .err{color:var(--red);font-size:13px;margin-top:12px;white-space:pre-wrap;}
  .hint{color:var(--dim);font-size:12px;margin-top:8px;line-height:1.6;}
  .date-row{display:flex;gap:12px;align-items:flex-end;margin-bottom:16px;padding-bottom:16px;border-bottom:1px solid var(--line);}
  .date-field{flex:1;max-width:200px;}
  .date-field label{display:block;font-size:12px;color:var(--dim);margin-bottom:6px;}
  .date-field input{width:100%;padding:8px 10px;background:#0b0e11;border:1px solid var(--line);color:var(--txt);border-radius:6px;font-size:14px;}
  .date-field input:focus{outline:none;border-color:var(--accent);}

  /* 结果区 */
  .result-block{margin-top:20px;}
  .result-title{font-size:14px;font-weight:600;color:var(--accent);margin-bottom:12px;padding-bottom:8px;border-bottom:1px solid var(--line);}
  .output{font-family:"SF Mono","Fira Code",monospace;font-size:13px;line-height:1.8;white-space:pre-wrap;word-break:break-word;}
  .output .label{color:var(--purple);}
  .output .price{color:var(--txt);font-variant-numeric:tabular-nums;}
  .output .dir-up{color:var(--green);}
  .output .dir-down{color:var(--red);}
  .output .dir-flat{color:var(--dim);}
  .output .full-range{color:var(--accent);font-weight:600;}
  .spinner{display:inline-block;width:14px;height:14px;border:2px solid #444;border-top-color:var(--accent);border-radius:50%;animation:s .7s linear infinite;vertical-align:-3px;margin-right:8px;}
  @keyframes s{to{transform:rotate(360deg);}}
  .copy-btn{font-size:12px;padding:6px 12px;}
  .batch-status{color:var(--dim);font-size:12px;margin-top:8px;}
  .legend{display:flex;gap:16px;margin-top:8px;padding-top:8px;border-top:1px solid var(--line);font-size:12px;color:var(--dim);flex-wrap:wrap;}
  .legend span{display:flex;align-items:center;gap:4px;}
  .legend .dot{width:8px;height:8px;border-radius:50%;}
  .legend .dot-up{background:var(--green);}
  .legend .dot-down{background:var(--red);}
  .legend .dot-flat{background:var(--dim);}
</style>
</head>
<body>
  <div class="wrap">
    <h1>OKX 永续 BTC-USDT · 十二时辰四价查询</h1>
    <div class="sub">交易对：<span style="color:var(--accent)">BTC-USDT-SWAP</span> · 底部周期 1m · 区间聚合</div>

    <div class="card">
      <!-- 日期选择 -->
      <div class="date-row">
        <div class="date-field">
          <label>查询日期</label>
          <input type="date" id="queryDate" />
        </div>
        <div class="date-field">
          <label>全时段起始</label>
          <input type="time" id="fullStart" value="07:32" step="60" />
        </div>
        <div class="date-field">
          <label>全时段结束</label>
          <input type="time" id="fullEnd" value="23:32" step="60" />
        </div>
        <div style="margin-left:auto;">
          <button class="secondary" onclick="autoFillFullRange()">自动填充全时段</button>
        </div>
      </div>

      <!-- 12 时辰网格 -->
      <div class="grid-inputs" id="shichenGrid"></div>

      <div class="actions">
        <button id="btnQuery" onclick="runQuery()"><span id="spinner" class="spinner" style="display:none"></span>查询选中时辰</button>
        <button class="secondary" id="btnReset" onclick="resetTimes()">重置为标准时辰</button>
        <button class="secondary" onclick="selectAll(true)">全选</button>
        <button class="secondary" onclick="selectAll(false)">全不选</button>
        <button class="secondary copy-btn" id="btnCopy" onclick="copyAll()" style="display:none">复制全部结果</button>
      </div>
      <div class="hint">每个时辰可自定义起止时间（格式 HH:MM）。勾选复选框表示查询该时辰。结束早于开始视为跨日。全时段默认取最早勾选时辰的开始到最晚勾选时辰的结束，也可手动修改。</div>
      <div class="legend">
        <span>方向现描述涨跌全过程（如：早盘上涨至高点回落，随后震荡下行，尾盘加速下跌）</span>
      </div>
      <div id="err" class="err"></div>
      <div id="status" class="batch-status"></div>
    </div>

    <div id="resultArea" class="result-block" style="display:none"></div>
  </div>
<script>
const SHICHEN = [
  {name:"子时", defStart:"23:00", defEnd:"01:00"},
  {name:"丑时", defStart:"01:00", defEnd:"03:00"},
  {name:"寅时", defStart:"03:00", defEnd:"05:00"},
  {name:"卯时", defStart:"05:00", defEnd:"07:00"},
  {name:"辰时", defStart:"07:32", defEnd:"09:32"},
  {name:"巳时", defStart:"09:32", defEnd:"11:32"},
  {name:"午时", defStart:"11:32", defEnd:"13:32"},
  {name:"未时", defStart:"13:32", defEnd:"15:32"},
  {name:"申时", defStart:"15:32", defEnd:"17:32"},
  {name:"酉时", defStart:"17:32", defEnd:"19:32"},
  {name:"戌时", defStart:"19:32", defEnd:"21:32"},
  {name:"亥时", defStart:"21:32", defEnd:"23:32"},
];

function initGrid(){
  const grid=document.getElementById('shichenGrid');
  grid.innerHTML='';
  SHICHEN.forEach((sc,i)=>{
    const div=document.createElement('div');
    div.className='shichen';
    div.dataset.index=i;
    div.innerHTML=`
      <input type="checkbox" id="chk${i}" checked>
      <span class="name">${sc.name}</span>
      <div class="time-inputs">
        <input type="time" id="s${i}" value="${sc.defStart}" step="60">
        <span class="sep">-</span>
        <input type="time" id="e${i}" value="${sc.defEnd}" step="60">
      </div>
    `;
    grid.appendChild(div);
  });
}
initGrid();

function resetTimes(){ initGrid(); }

function selectAll(checked){
  SHICHEN.forEach((_,i)=>{
    document.getElementById(`chk${i}`).checked=checked;
  });
}

function autoFillFullRange(){
  // 找到最早勾选的开始时间和最晚勾选的结束时间
  let minStart=null, maxEnd=null;
  SHICHEN.forEach((_,i)=>{
    const chk=document.getElementById(`chk${i}`);
    if(chk.checked){
      const s=document.getElementById(`s${i}`).value;
      const e=document.getElementById(`e${i}`).value;
      if(!minStart || s < minStart) minStart=s;
      if(!maxEnd || e > maxEnd) maxEnd=e;
    }
  });
  if(minStart) document.getElementById('fullStart').value=minStart;
  if(maxEnd) document.getElementById('fullEnd').value=maxEnd;
}

function fmtPrice(v){ return v==null?'—':Number(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6}); }
function fmtDir(txt){
  const cls = txt.includes('上涨')||txt.includes('上行') ? 'dir-up' : (txt.includes('下跌')||txt.includes('下行') ? 'dir-down' : 'dir-flat');
  return `<span class="${cls}">${txt}</span>`;
}

function buildOutput(label, data, isFullRange=false){
  if(data.error || data.rows===0){
    return `<div class="label${isFullRange?' full-range':''}">${label}</div>无数据或查询失败`;
  }
  const prefix = isFullRange ? '<span class="full-range">全时段 </span>' : '';
  return `<div class="label${isFullRange?' full-range':''}">${prefix}${label}</div>开盘价：<span class="price">${fmtPrice(data.open)}</span> USDT，最高价：<span class="price">${fmtPrice(data.high)}</span> USDT，最低价：<span class="price">${fmtPrice(data.low)}</span> USDT，收盘价：<span class="price">${fmtPrice(data.close)}</span> USDT，方向：${fmtDir(data.direction)}`;
}

async function runQuery(){
  const dateInput=document.getElementById('queryDate');
  const dateStr=dateInput.value;
  if(!dateStr){
    alert('请选择查询日期');
    return;
  }

  // 收集勾选的时辰
  const tasks=[];
  // 全时段
  const fullStart=document.getElementById('fullStart').value;
  const fullEnd=document.getElementById('fullEnd').value;
  const fullLabel=`${fullStart}-${fullEnd}`;
  tasks.push({label:fullLabel, start:fullStart, end:fullEnd, isFull:true});

  // 12 时辰
  SHICHEN.forEach((sc,i)=>{
    const chk=document.getElementById(`chk${i}`);
    if(chk.checked){
      tasks.push({label:sc.name, start:document.getElementById(`s${i}`).value, end:document.getElementById(`e${i}`).value, isFull:false});
    }
  });

  if(tasks.length===1){
    alert('请至少勾选一个时辰');
    return;
  }

  const errBox=document.getElementById('err');
  const status=document.getElementById('status');
  const resultArea=document.getElementById('resultArea');
  const btn=document.getElementById('btnQuery');
  const spinner=document.getElementById('spinner');
  const copyBtn=document.getElementById('btnCopy');

  errBox.textContent='';
  resultArea.style.display='none';
  resultArea.innerHTML='';
  copyBtn.style.display='none';
  btn.disabled=true; spinner.style.display='inline-block';
  status.textContent=`正在并行查询 ${tasks.length} 个区间...`;

  const results=[];
  try{
    await Promise.all(tasks.map(async (t,idx)=>{
      const url='/api/ohlc?'+new URLSearchParams({date:dateStr,t_start:t.start,t_end:t.end});
      const r=await fetch(url).then(r=>r.json());
      results[idx]={label:t.label, data:r, isFull:t.isFull};
    }));
    // 按原顺序拼接输出
    let out='';
    results.forEach(r=>{
      out+=buildOutput(r.label, r.data, r.isFull)+'\n\n';
    });
    resultArea.innerHTML=`<div class="result-title">查询日期：${dateStr}</div><div class="output">${out.trim()}</div>`;
    resultArea.style.display='block';
    copyBtn.style.display='inline-block';
    status.textContent='查询完成。';
  }catch(e){
    errBox.textContent='请求失败：'+e;
    status.textContent='';
  }finally{
    btn.disabled=false; spinner.style.display='none';
  }
}

function copyAll(){
  const text=document.getElementById('resultArea').innerText;
  navigator.clipboard.writeText(text).then(()=>{
    const btn=document.getElementById('btnCopy');
    const old=btn.textContent;
    btn.textContent='已复制！';
    setTimeout(()=>btn.textContent=old,1500);
  });
}

// // 默认日期 = 昨天
  (function(){
    const y=new Date(); y.setDate(y.getDate()-1);
    const dateInput = document.getElementById('queryDate');
    dateInput.value=y.toISOString().slice(0,10);
    // 限制最大可选日期为昨天
    dateInput.max = y.toISOString().slice(0, 10);
  })();
</script>
</body>
</html>
"""


HANDLER_ROUTES = {"/": None, "/api/ohlc": None}


class Handler(BaseHTTPRequestHandler):
    def _json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/ohlc":
            qs = urllib.parse.parse_qs(parsed.query)
            date = (qs.get("date") or [""])[0]
            ts = (qs.get("t_start") or [""])[0]
            te = (qs.get("t_end") or [""])[0]
            try:
                result = query_ohlc(date, ts, te)
                self._json(200, {"ok": True, **result})
            except Exception as e:
                self._json(200, {"ok": False, "error": str(e)})
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *a):
        pass


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"OKX 永续 BTC-USDT 十二时辰四价查询工具已启动:")
    print(f"  监听地址 -> http://0.0.0.0:{PORT}")
    print("  Ctrl+C 退出")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
        srv.shutdown()


if __name__ == "__main__":
    main()