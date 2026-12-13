const EMPTY_STATE = {
  system: {
    source: '--',
    updatedAt: '--:--:--',
    nodeOnline: 0,
    nodeTotal: 0,
    count: 0,
    countConfidence: 0,
    reliable: true,
    calibrating: false,
    calibrationProgress: 0,
    note: '',
    aiAvailable: false,
    aiActive: 0,
    aiTotal: 0,
  },
  nodes: [],
  people: [],
  zones: [],
  zoneById: {},
  events: [],
  rescueQueue: [],
};

let state = EMPTY_STATE;
let wsConnected = false;
let selectedPersonId = null;
let openNodeId = null;
const nodeTrends = {};

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const pct = value => Math.round(clamp(Number(value) || 0, 0, 1) * 100);
const nodeName = node => node ? String(node.key || node.id) : '--';
const zoneLabel = zone => zone ? `${zone.key} 区` : '--';

function hexToRgb(hex) {
  const value = String(hex || '#2f6fed').replace('#', '');
  const normalized = value.length === 3
    ? value.split('').map(char => char + char).join('')
    : value.padEnd(6, '0').slice(0, 6);
  return [
    parseInt(normalized.slice(0, 2), 16),
    parseInt(normalized.slice(2, 4), 16),
    parseInt(normalized.slice(4, 6), 16),
  ];
}

function levelClass(zone) {
  if (!zone || !zone.occupied) return 'low';
  if (zone.score < 50) return 'high';
  if (zone.score < 75) return 'mid';
  return 'low';
}

function personStatus(person) {
  if (person.status === 'danger') return 'danger';
  if (person.status === 'warn') return 'warn';
  return 'good';
}

function setConnectionStatus(status) {
  wsConnected = Boolean(status && status.connected);
  renderConnectionBanner();
  renderHealth();
}

function renderConnectionBanner() {
  const source = String(state.system.source || '').toLowerCase();
  const chip = document.getElementById('systemChip');
  const text = document.getElementById('systemChipText');
  const dataBadge = document.getElementById('dataBadge');
  let mode = 'live';
  let label = '实时数据 · ESP32';
  if (!wsConnected || (source && source !== 'ruview')) {
    mode = 'reconnecting';
    label = wsConnected ? '等待真实数据源' : '重新连接中';
  }
  chip.className = `status-chip ${mode}`;
  text.textContent = label;
  dataBadge.className = `live-badge ${mode === 'live' ? '' : 'reconnecting'}`.trim();
  dataBadge.textContent = mode === 'live' ? 'LIVE' : 'WAIT';
}

function applySnapshot(raw) {
  state = window.RescueDataAdapter.normalize(raw);
  if (!state.people.some(person => person.id === selectedPersonId)) {
    selectedPersonId = state.people.length ? state.people[0].id : null;
  }
  state.nodes.forEach(node => {
    if (!node.online) return;
    const trend = nodeTrends[node.id] || { breath: [], heart: [] };
    if (node.breathing_bpm > 0) trend.breath.push(node.breathing_bpm);
    if (node.heart_rate_bpm > 0) trend.heart.push(node.heart_rate_bpm);
    if (trend.breath.length > 40) trend.breath.shift();
    if (trend.heart.length > 40) trend.heart.shift();
    nodeTrends[node.id] = trend;
  });
  renderAll();
}

function renderAll() {
  renderHeader();
  renderSummary();
  renderRoom();
  renderPeople();
  renderCharts();
  renderEvents();
  renderNodes();
  renderNodeModal();
  renderInsight();
  renderHealth();
  renderConnectionBanner();
  tickEcg(0); // 数据到达后同步重绘节律波形，保持与快照一致
}

function renderHeader() {
  const system = state.system;
  document.getElementById('sourceLabel').textContent = system.source || '--';
  document.getElementById('nodeSummary').textContent = `${system.nodeOnline} / ${system.nodeTotal}`;
  document.getElementById('lastUpdate').textContent = system.updatedAt || '--:--:--';
}

function renderSummary() {
  const system = state.system;
  const occupiedZones = state.zones.filter(zone => zone.occupied);
  const priority = occupiedZones.slice().sort((a, b) => a.score - b.score)[0];
  const validTargets = state.people.filter(person => person.confidence >= 0.55).length;
  const measuredTargets = state.people.filter(person =>
    person.breathing_bpm > 0 || person.heart_rate_bpm > 0
  ).length;

  let overall = '未检出';
  if (system.calibrating) overall = '基线校准中';
  else if (system.count > 0 || occupiedZones.length) overall = '可能存在';
  document.getElementById('overallStatus').textContent = overall;
  document.getElementById('overallConfidence').textContent = `${pct(system.countConfidence)}%`;
  document.getElementById('overallSub').textContent = system.reliable
    ? '多节点融合判断 · 粗粒度筛查'
    : '人数较多，结果需人工复核';

  renderPeopleEstimate();
  document.getElementById('validTargets').textContent = validTargets;
  document.getElementById('priorityZone').textContent = priority ? zoneLabel(priority) : '--';
  document.getElementById('priorityLevel').textContent = priority ? ` · ${priority.level}` : '';
  document.getElementById('onlineNodes').textContent = system.nodeOnline;
  document.getElementById('nodeTotal').textContent = ` / ${system.nodeTotal}`;
  document.getElementById('aiStatus').textContent = system.aiAvailable
    ? `${system.aiActive} / ${system.aiTotal}`
    : '未启用';
  document.getElementById('validTargetMetric').textContent = validTargets;
  document.getElementById('measuredTargetMetric').textContent = measuredTargets;
  document.getElementById('consistencyMetric').textContent = `${pct(system.countConfidence)}%`;
}

function renderPeopleEstimate() {
  const system = state.system;
  const estimate = document.getElementById('peopleEstimate');
  const subtitle = document.getElementById('peopleEstimateSub');
  const unreliable = system.reliable === false;
  estimate.textContent = unreliable ? `${system.count}+` : `${system.count}`;
  estimate.classList.toggle('unreliable', unreliable);
  subtitle.textContent = unreliable
    ? '后端可靠上限为 2 人，2+ 表示可能更多'
    : '后端融合结果，仅供救援筛查';
}

function fitRoom() {
  const wrap = document.querySelector('.room-wrap');
  const scaleBox = document.getElementById('roomScale');
  const room = document.getElementById('squareRoom');
  if (!wrap || !scaleBox || !room) return;
  const scale = Math.min(1, Math.max(0.48, (wrap.clientWidth - 4) / 520));
  scaleBox.style.width = `${520 * scale}px`;
  scaleBox.style.height = `${420 * scale}px`;
  room.style.transform = `scale(${scale})`;
}

function renderRoom() {
  fitRoom();
  const zonesByKey = Object.fromEntries(state.zones.map(zone => [zone.key, zone]));
  document.querySelectorAll('.zone').forEach(element => {
    const zone = zonesByKey[element.dataset.zone];
    const count = zone ? zone.count : 0;
    element.querySelector('.zone-count').textContent = count;
    element.classList.remove('level-high', 'level-mid', 'level-low');
    element.classList.add(`level-${zone ? levelClass(zone) : 'low'}`);
  });

  const heatLayer = document.getElementById('zoneHeatLayer');
  heatLayer.innerHTML = state.zones.filter(zone => ['A', 'B', 'C', 'D'].includes(zone.key)).map(zone => {
    const grid = zone.grid || [0, 0, 1, 1];
    const left = grid[0] * 50;
    const top = grid[1] * 50;
    const level = levelClass(zone);
    const [r, g, b] = hexToRgb(zone.color);
    const opacity = level === 'high' ? 0.56 : level === 'mid' ? 0.40 : 0.12;
    return `<div class="zone-heat level-${level}" style="left:${left}%;top:${top}%;width:${grid[2] * 50}%;height:${grid[3] * 50}%;background:radial-gradient(circle,rgba(${r},${g},${b},${opacity}) 0%,rgba(${r},${g},${b},.10) 48%,rgba(${r},${g},${b},0) 76%)" title="${zone.name} · ${zone.count} 人 · 存在概率 ${pct(zone.prob)}%"></div>`;
  }).join('');

  const roomFloor = document.querySelector('.room-floor');
  const roomStage = document.getElementById('squareRoom');
  const floorRect = roomFloor.getBoundingClientRect();
  const stageRect = roomStage.getBoundingClientRect();
  const toRoomX = value => {
    if (!stageRect.width) return value;
    return ((floorRect.left - stageRect.left) + value / 100 * floorRect.width) / stageRect.width * 100;
  };
  const toRoomY = value => {
    if (!stageRect.height) return value;
    return ((floorRect.top - stageRect.top) + value / 100 * floorRect.height) / stageRect.height * 100;
  };

  const nodePins = document.getElementById('nodePins');
  nodePins.innerHTML = state.nodes.map(node => {
    const warn = node.signal_quality < 0.65;
    return `<div class="node-pin ${node.presence ? 'has-target' : ''} ${warn ? 'warn' : ''} ${node.online ? '' : 'offline'}" style="left:${toRoomX(node.x)}%;top:${toRoomY(node.y)}%">
      <b>${nodeName(node)}</b><span>${node.zone} 区 · ${pct(node.signal_quality)}%</span>
    </div>`;
  }).join('');

  const priority = state.rescueQueue[0];
  const zone = priority ? state.zoneById[priority.zone] : null;
  document.getElementById('zoneResult').textContent = zone
    ? `${zoneLabel(zone)} · ${zone.level} · ${zone.count} 人`
    : (state.system.calibrating ? '空房基线采集中' : '当前未检出目标');
  const support = zone
    ? state.nodes.filter(node => node.zoneId === zone.id).map(nodeName).join(' / ')
    : '等待实时数据';
  document.getElementById('fusionSupport').textContent = support || '等待节点数据';

  document.getElementById('zoneProbList').innerHTML = state.zones.map(zoneItem => {
    const level = levelClass(zoneItem);
    return `<div class="zone-row level-${level}">
      <span class="zone-name"><i class="lg ${level === 'high' ? 'danger' : level === 'mid' ? 'warning' : 'normal'}"></i>${zoneItem.key} 区</span>
      <span class="zone-count-col">${zoneItem.count} 人</span>
      <span class="zone-density-col">${zoneItem.count === 0 ? '低' : zoneItem.count === 1 ? '中' : '高'}</span>
      <span class="zone-prob-col"><i><em style="width:${pct(zoneItem.prob)}%"></em></i>${pct(zoneItem.prob)}%</span>
    </div>`;
  }).join('');
}

function personCardHtml(person) {
  const source = state.nodes.find(node => node.id === person.source_node);
  const status = personStatus(person);
  return `<article class="person-card ${status} ${selectedPersonId === person.id ? 'selected' : ''}" data-person-card="${person.id}">
    <div class="person-head">
      <div class="person-title">候选人员 ${person.id}</div>
      <div class="person-zone">${person.zone} 区 · ${nodeName(source)}</div>
    </div>
    <div class="presence-prob">
      <div class="row"><span>存在概率</span><b data-role="presence">${pct(person.presence_probability)}%</b></div>
      <div class="presence-bar"><i data-role="presence-bar" style="width:${pct(person.presence_probability)}%"></i></div>
    </div>
    <div class="person-vitals">
      <div><span>呼吸率</span><b data-role="breath">${person.breathing_bpm > 0 ? person.breathing_bpm.toFixed(1) + ' BPM' : '--'}</b></div>
      <div><span>心率</span><b data-role="heart">${person.heart_rate_bpm > 0 ? Math.round(person.heart_rate_bpm) + ' BPM' : '--'}</b></div>
    </div>
    <div class="person-ecg">
      <div class="person-ecg-head">
        <span>心率节律</span>
        <span class="person-ecg-flag" title="波形由后端心率按标准 PQRST 模板合成，节拍随实时心率变化；非 CSI 实测心电信号">派生波形</span>
      </div>
      <canvas class="ecg-strip" id="personEcg-${person.id}" height="52"></canvas>
    </div>
    <div class="person-foot">
      <span>区域融合置信度 ${pct(person.confidence)}%</span>
      <span>${person.level}</span>
    </div>
  </article>`;
}

function renderPeople() {
  const list = document.getElementById('peopleList');
  const ids = state.people.map(person => person.id).sort((a, b) => a - b).join(',');
  if (list.dataset.ids !== ids) {
    list.dataset.ids = ids;
    list.innerHTML = state.people.length
      ? state.people.map(personCardHtml).join('')
      : '<div class="empty-state">当前未检出具备生命体征的候选目标</div>';
  } else {
    state.people.forEach(person => {
      const card = list.querySelector(`[data-person-card="${person.id}"]`);
      if (!card) return;
      const status = personStatus(person);
      card.className = `person-card ${status} ${selectedPersonId === person.id ? 'selected' : ''}`;
      card.querySelector('[data-role="presence"]').textContent = `${pct(person.presence_probability)}%`;
      card.querySelector('[data-role="presence-bar"]').style.width = `${pct(person.presence_probability)}%`;
      card.querySelector('[data-role="breath"]').textContent = person.breathing_bpm > 0 ? `${person.breathing_bpm.toFixed(1)} BPM` : '--';
      card.querySelector('[data-role="heart"]').textContent = person.heart_rate_bpm > 0 ? `${Math.round(person.heart_rate_bpm)} BPM` : '--';
    });
  }

  const valid = state.people.filter(person => person.confidence >= 0.55).length;
  renderPeopleEstimate();
  document.getElementById('validTargets').textContent = valid;
  document.getElementById('validTargetMetric').textContent = valid;
}

function prepareCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width || canvas.clientWidth));
  const height = Math.max(1, Math.round(rect.height || canvas.clientHeight));
  const dpr = window.devicePixelRatio || 1;
  const pixelWidth = Math.max(1, Math.round(width * dpr));
  const pixelHeight = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  const context = canvas.getContext('2d');
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { context, width, height };
}

function drawTrendChart(canvasId, data, min, max, color, fill) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const { context, width, height } = prepareCanvas(canvas);
  const padding = 24;
  context.clearRect(0, 0, width, height);
  context.strokeStyle = '#e8edf3';
  context.lineWidth = 1;
  for (let index = 0; index < 5; index += 1) {
    const y = padding + (height - padding * 2) * index / 4;
    context.beginPath();
    context.moveTo(padding, y);
    context.lineTo(width - padding, y);
    context.stroke();
  }

  const clean = data.filter(value => Number.isFinite(value));
  if (clean.length < 2) {
    context.fillStyle = '#8b96a3';
    context.font = '12px "Microsoft YaHei"';
    context.textAlign = 'center';
    context.fillText('等待后端历史数据', width / 2, height / 2);
    return;
  }
  const points = clean.map((value, index) => ({
    x: padding + (width - padding * 2) * index / (clean.length - 1),
    y: height - padding - clamp((value - min) / (max - min), 0, 1) * (height - padding * 2),
  }));
  context.beginPath();
  context.moveTo(points[0].x, points[0].y);
  points.slice(1).forEach(point => context.lineTo(point.x, point.y));
  context.lineTo(points[points.length - 1].x, height - padding);
  context.lineTo(points[0].x, height - padding);
  context.closePath();
  context.fillStyle = fill;
  context.fill();
  context.beginPath();
  context.moveTo(points[0].x, points[0].y);
  points.slice(1).forEach(point => context.lineTo(point.x, point.y));
  context.strokeStyle = color;
  context.lineWidth = 2.5;
  context.lineJoin = 'round';
  context.stroke();
}

/* ==== ECG-CORE-BEGIN ==== */
/* ================================================================
 * 心率节律波形（派生示意）
 *
 * 能力边界（重要，勿删）：
 *   WiFi CSI 只能估计心率数值（次/分），无法测量心电电位曲线。
 *   因此这里的波形 = 用「后端的真实心率」当节拍 + 标准 PQRST 模板合成，
 *   用途是表达心跳节奏快慢/是否停搏，属于节律示意（rhythm strip），
 *   不是实测心电图。UI 上必须保留「派生波形」标记，否则会被误读为实测 ECG。
 *
 * 本区段为纯计算、不依赖 DOM，可被 node 直接抽取做数值断言
 * （抽取脚本 tools/verify-ecg.js，按 ECG-CORE-BEGIN / ECG-CORE-END 切片）。
 * ================================================================ */

// 单个心动周期内的波形分量：at 为相位(0~1)，amp 为相对幅度，width 为高斯宽度
// 相位比例参照标准心电图：P 波 ~0.20、QRS 复合波 ~0.35-0.41、T 波 ~0.63
const ECG_WAVES = [
  { at: 0.200, amp: 0.16, width: 0.0300 }, // P 波
  { at: 0.345, amp: -0.14, width: 0.0095 }, // Q 波（R 波的高斯尾部会抬高此处，故取值偏深）
  { at: 0.375, amp: 1.00, width: 0.0130 }, // R 波（主峰）
  { at: 0.410, amp: -0.28, width: 0.0140 }, // S 波
  { at: 0.625, amp: 0.30, width: 0.0620 }, // T 波
];

const ECG_PX_PER_SEC = 260; // 走纸速度（像素/秒）：约每屏 4-6 个心动周期
const ECG_SUB_SAMPLES = 3;  // 每像素子采样数：R 波很尖，直接按像素采样会丢峰
const ECG_BASELINE = 0.62;  // 基线在画布高度的位置（0=顶，1=底）
const ECG_GAIN = 0.42;      // 幅值到画布高度的增益
const ecgTracks = new Map();

function ecgSampleUnit(unit) {
  let value = 0;
  for (let index = 0; index < ECG_WAVES.length; index += 1) {
    const wave = ECG_WAVES[index];
    const delta = (unit - wave.at) / wave.width;
    if (Math.abs(delta) > 4) continue;
    value += wave.amp * Math.exp(-0.5 * delta * delta);
  }
  return value;
}

function ecgTrackFor(id) {
  let track = ecgTracks.get(id);
  if (!track) {
    track = {
      buf: new Array(256).fill(0), phase: 0, width: 256,
      rrJitter: 0,       // 当前跳的 RR 间期抖动（秒），模拟心率变异性
      ampJitter: 1.0,    // 当前跳的幅度系数，模拟每跳形态微差
    };
    ecgTracks.set(id, track);
  }
  return track;
}

// 推进缓冲：按走纸速度写入采样值，bpm<=0 时输出带噪声的平线（表示无心搏）
function stepEcgTrack(track, bpm, dt) {
  const steps = Math.max(1, Math.round(dt * ECG_PX_PER_SEC));
  const dtPerStep = dt / steps;
  const active = bpm > 0 && Number.isFinite(bpm);
  const period = active ? 60 / bpm : 1;
  for (let step = 0; step < steps; step += 1) {
    let peak = 0;
    for (let sub = 0; sub < ECG_SUB_SAMPLES; sub += 1) {
      let value;
      if (active) {
        track.phase += dtPerStep / ECG_SUB_SAMPLES;
        const beatPeriod = period + track.rrJitter;
        if (track.phase >= beatPeriod) {
          track.phase -= beatPeriod;
          // 每跳重新抽取：RR 间期 ±8% 抖动 + 幅度 0.80~1.20 抖动，模拟自然心搏变异
          track.rrJitter = (Math.random() - 0.5) * period * 0.16;
          track.ampJitter = 0.80 + Math.random() * 0.40;
        }
        value = ecgSampleUnit(track.phase / beatPeriod) * track.ampJitter;
      } else {
        track.phase = 0;
        value = 0;
      }
      if (Math.abs(value) > Math.abs(peak)) peak = value;
    }
    track.buf.push(peak);
    if (track.buf.length > track.width) track.buf.shift();
  }
}

/* ==== ECG-CORE-END ==== */

function drawEcgGrid(context, width, height) {
  const unit = Math.max(5, height / 6);
  const paint = (step, color) => {
    context.beginPath();
    for (let x = width % step; x < width; x += step) {
      context.moveTo(Math.floor(x) + 0.5, 0);
      context.lineTo(Math.floor(x) + 0.5, height);
    }
    for (let y = height % step; y < height; y += step) {
      context.moveTo(0, Math.floor(y) + 0.5);
      context.lineTo(width, Math.floor(y) + 0.5);
    }
    context.strokeStyle = color;
    context.lineWidth = 1;
    context.stroke();
  };
  paint(unit, '#fbeaea');
  paint(unit * 5, '#f4d6d6');
  const baseY = Math.floor(height * ECG_BASELINE) + 0.5;
  context.beginPath();
  context.moveTo(0, baseY);
  context.lineTo(width, baseY);
  context.strokeStyle = '#f0c9c9';
  context.stroke();
}

// 首帧与窗口尺寸变化时，按当前心率把整屏波形一次性补齐。
// 目的：刷新后立刻看到完整节律，而不是等几秒从右往左爬满。
function primeEcgTrack(track, bpm, width) {
  const active = bpm > 0 && Number.isFinite(bpm);
  track.width = width;
  track.buf = new Array(width).fill(0);
  track.primed = true;
  track.primedActive = active;
  if (!active) return;
  const period = 60 / bpm;
  const subSpan = 1 / (ECG_PX_PER_SEC * 4);
  for (let x = 0; x < width; x += 1) {
    const secondsAgo = (width - 1 - x) / ECG_PX_PER_SEC;
    let peak = 0;
    for (let sub = 0; sub < 4; sub += 1) {
      const phaseSeconds = track.phase - secondsAgo + (sub - 1.5) * subSpan;
      const unit = (((phaseSeconds % period) + period) % period) / period;
      // 用 beatIndex 做确定性伪随机，让首屏每跳幅度也有微差，避免整齐划一
      const beatIndex = Math.floor(phaseSeconds / period);
      const seed = Math.sin(beatIndex * 127.1 + beatIndex * beatIndex * 0.013) * 43758.5453;
      const ampJitter = 0.80 + (seed - Math.floor(seed)) * 0.40;
      const value = ecgSampleUnit(unit) * ampJitter;
      if (Math.abs(value) > Math.abs(peak)) peak = value;
    }
    track.buf[x] = peak;
  }
}

function drawEcgStrip(canvas, track, bpm) {
  const { context, width, height } = prepareCanvas(canvas);
  const targetWidth = Math.max(8, Math.round(width));
  const active = bpm > 0 && Number.isFinite(bpm);
  if (!track.primed || track.width !== targetWidth || track.primedActive !== active) {
    primeEcgTrack(track, bpm, targetWidth);
  }

  context.clearRect(0, 0, width, height);
  drawEcgGrid(context, width, height);

  const baseY = height * ECG_BASELINE;
  const gain = height * ECG_GAIN;

  if (!active) {
    context.strokeStyle = '#c3ccd6';
    context.lineWidth = 1.5;
    context.setLineDash([4, 4]);
    context.beginPath();
    context.moveTo(0, baseY);
    context.lineTo(width, baseY);
    context.stroke();
    context.setLineDash([]);
    context.fillStyle = '#8b96a3';
    context.font = `${Math.max(9, Math.round(height * 0.16))}px "Microsoft YaHei"`;
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.fillText('未检出心搏节律', width / 2, height * 0.3);
    return;
  }

  context.beginPath();
  for (let x = 0; x < track.width; x += 1) {
    const y = baseY - track.buf[x] * gain;
    if (x === 0) context.moveTo(x, y);
    else context.lineTo(x, y);
  }
  context.strokeStyle = '#17202a';
  context.lineWidth = 1.6;
  context.lineJoin = 'round';
  context.stroke();

  // 波头光标：监护仪惯例，指示当前正在写入的位置
  const headY = baseY - track.buf[track.width - 1] * gain;
  context.beginPath();
  context.arc(width - 1.5, headY, 2.2, 0, Math.PI * 2);
  context.fillStyle = '#17202a';
  context.fill();
}

let ecgLastTs = 0;
function tickEcg(dt) {
  const alive = new Set();
  state.people.forEach(person => {
    alive.add(person.id);
    const canvas = document.getElementById(`personEcg-${person.id}`);
    if (!canvas) return;
    const track = ecgTrackFor(person.id);
    stepEcgTrack(track, person.heart_rate_bpm, dt);
    drawEcgStrip(canvas, track, person.heart_rate_bpm);
  });
  Array.from(ecgTracks.keys()).forEach(id => {
    if (id !== 'strip' && !alive.has(id)) ecgTracks.delete(id);
  });

  const strip = document.getElementById('heartStripChart');
  if (strip) {
    const selected = state.people.find(person => person.id === selectedPersonId) || state.people[0];
    const bpm = selected ? selected.heart_rate_bpm : 0;
    const track = ecgTrackFor('strip');
    stepEcgTrack(track, bpm, dt);
    drawEcgStrip(strip, track, bpm);
    const label = document.getElementById('heartStripNow');
    if (label) label.textContent = bpm > 0 ? `${Math.round(bpm)} BPM` : '--';
  }
}

function startEcgLoop() {
  tickEcg(0); // 先同步画一次，首屏不等 rAF
  const frame = ts => {
    if (!ecgLastTs) ecgLastTs = ts;
    const dt = Math.min(0.2, (ts - ecgLastTs) / 1000); // 切标签页回来时限幅，避免暴走
    ecgLastTs = ts;
    tickEcg(dt);
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

function renderCharts() {
  const selected = state.people.find(person => person.id === selectedPersonId) || state.people[0];
  const zone = selected ? state.zoneById[selected.zoneId] : null;
  document.getElementById('trendTitle').textContent = selected
    ? `候选人员 ${selected.id} · ${selected.zone} 区`
    : '等待有效目标';
  document.getElementById('breathNow').textContent = zone && zone.breathing > 0
    ? `${zone.breathing.toFixed(1)} BPM`
    : '--';
  drawTrendChart(
    'breathChart',
    zone ? zone.history.breath.map(Number) : [],
    6,
    30,
    '#2f6fed',
    'rgba(47,111,237,.10)'
  );
}

function renderNodes() {
  const grid = document.getElementById('nodeGrid');
  if (!state.nodes.length) {
    grid.innerHTML = '<div class="empty-state">等待节点数据</div>';
    return;
  }
  grid.innerHTML = state.nodes.map(node => {
    const warn = node.online && node.signal_quality < 0.65;
    const stateText = node.online ? (warn ? '信号弱' : '在线') : '离线';
    return `<article class="node-card ${warn ? 'warn' : ''} ${openNodeId === node.id ? 'open' : ''}">
      <div class="node-top">
        <div class="node-name">${nodeName(node)}
          <button class="node-toggle ${openNodeId === node.id ? 'open' : ''}" data-node-id="${node.id}" title="展开或收起节点详情">${openNodeId === node.id ? '▲' : '▼'}</button>
        </div>
        <span class="node-state ${warn || !node.online ? 'warn' : ''}">${stateText}</span>
      </div>
      <div class="node-ip">${node.key} · ${node.zone} 区 · ${node.name}</div>
      <div class="node-presence"><span>节点在场判断</span><b class="${node.presence ? 'yes' : 'no'}">${node.presence ? '可能存在' : '未检出'}</b></div>
      <div class="node-kpis">
        <div><span>呼吸</span><b>${node.breathing_bpm > 0 ? node.breathing_bpm.toFixed(1) + ' BPM' : '--'}</b></div>
        <div><span>心率</span><b>${node.heart_rate_bpm > 0 ? Math.round(node.heart_rate_bpm) + ' BPM' : '--'}</b></div>
        <div><span>置信度</span><b>${pct(node.confidence)}%</b></div>
        <div><span>活动</span><b>${node.motion_energy.toFixed(2)}</b></div>
      </div>
      <div class="quality">
        <div class="quality-head"><span>信号置信</span><b>${pct(node.signal_quality)}%</b></div>
        <div class="quality-bar"><i style="width:${pct(node.signal_quality)}%"></i></div>
      </div>
      <div class="node-time">RSSI ${node.rssi} dBm</div>
    </article>`;
  }).join('');
}

function drawNodeScene(node, people) {
  const canvas = document.getElementById('nodeSceneCanvas');
  if (!canvas) return;
  const context = canvas.getContext('2d');
  const width = canvas.width;
  const height = canvas.height;
  context.clearRect(0, 0, width, height);
  const rx = 34;
  const ry = 30;
  const rw = 252;
  const rh = 126;
  context.fillStyle = '#f7f9fb';
  context.strokeStyle = '#bdc7d3';
  context.fillRect(rx, ry, rw, rh);
  context.strokeRect(rx, ry, rw, rh);
  context.font = '11px "Microsoft YaHei"';
  context.fillStyle = '#7d8793';
  context.textAlign = 'center';
  const zoneCounts = people.reduce((counts, person) => {
    counts[person.zone] = (counts[person.zone] || 0) + 1;
    return counts;
  }, {});
  [['A', rx, ry], ['B', rx + rw / 2, ry], ['C', rx, ry + rh / 2], ['D', rx + rw / 2, ry + rh / 2]].forEach(item => {
    context.strokeStyle = '#d7dee7';
    context.strokeRect(item[1], item[2], rw / 2, rh / 2);
    const count = zoneCounts[item[0]] || 0;
    if (count) {
      context.fillStyle = 'rgba(37,99,235,.08)';
      context.fillRect(item[1], item[2], rw / 2, rh / 2);
      context.fillStyle = '#2563eb';
    } else {
      context.fillStyle = '#7d8793';
    }
    context.fillText(`${item[0]} 区 · ${count} 人`, item[1] + rw / 4, item[2] + rh / 4);
  });

  const nx = rx + node.x / 100 * rw;
  const ny = ry + node.y / 100 * rh;
  context.beginPath();
  context.arc(nx, ny, 5, 0, Math.PI * 2);
  context.fillStyle = node.presence ? '#d64545' : '#22a06b';
  context.fill();
  context.font = 'bold 11px "Microsoft YaHei"';
  context.fillText(nodeName(node), nx, ny - 10);
}

function renderNodeModal() {
  const modal = document.getElementById('nodeDetailModal');
  const node = state.nodes.find(item => item.id === openNodeId);
  if (!node) {
    modal.hidden = true;
    return;
  }
  const people = state.people.filter(person => person.source_node === node.id);
  const cards = people.length
    ? people.map(person => `<div class="node-person-card ${personStatus(person)}">
        <div class="node-person-head"><b>候选人员 ${person.id}</b><span>${person.zone} 区</span></div>
        <div class="node-person-metrics">
          <div><span>呼吸</span><b>${person.breathing_bpm > 0 ? person.breathing_bpm.toFixed(1) + ' BPM' : '--'}</b></div>
          <div><span>心率</span><b>${person.heart_rate_bpm > 0 ? Math.round(person.heart_rate_bpm) + ' BPM' : '--'}</b></div>
          <div><span>存在概率</span><b>${pct(person.presence_probability)}%</b></div>
          <div><span>区域</span><b>${person.zone} 区</b></div>
        </div>
      </div>`).join('')
    : '<div class="node-empty">该节点当前未关联候选人员</div>';

  modal.hidden = false;
  modal.innerHTML = `<div class="node-modal-head">
      <div class="node-modal-title"><b>${nodeName(node)} 详细检测情况</b><span>${node.zone} 区 · ${node.name} · ${node.online ? '在线' : '离线'}</span></div>
      <button class="node-modal-close" data-node-id="${node.id}" title="收起详情">▲ 收起</button>
    </div>
    <div class="node-modal-kpis">
      <div><span>关联目标</span><b>${people.length}</b></div>
      <div><span>在场判断</span><b class="${node.presence ? 'yes' : 'no'}">${node.presence ? '可能存在' : '未检出'}</b></div>
      <div><span>信号置信</span><b>${pct(node.signal_quality)}%</b></div>
      <div><span>信号置信</span><b>${pct(node.signal_quality)}%</b></div>
      <div><span>呼吸 / 心率</span><b>${node.breathing_bpm > 0 ? node.breathing_bpm.toFixed(1) : '--'} / ${node.heart_rate_bpm > 0 ? Math.round(node.heart_rate_bpm) : '--'}</b></div>
      <div><span>活动能量</span><b>${node.motion_energy.toFixed(2)}</b></div>
    </div>
    <div class="node-modal-main">
      <div class="node-modal-scene">
        <div class="modal-subtitle">单节点感知视图</div>
        <canvas id="nodeSceneCanvas" width="320" height="180"></canvas>
        <div class="modal-subnote">显示节点所在分区和人员区域归属，不表示坐标级位置。</div>
      </div>
      <div class="node-modal-people"><div class="modal-subtitle">关联人员明细</div>${cards}</div>
    </div>
    <div class="node-modal-charts">
      <div class="chart-card"><div class="chart-title"><span>呼吸率历史</span><b>${node.breathing_bpm > 0 ? node.breathing_bpm.toFixed(1) + ' BPM' : '--'}</b></div><canvas id="nodeBreathChart" width="320" height="110"></canvas></div>
      <div class="chart-card"><div class="chart-title"><span>心率历史</span><b>${node.heart_rate_bpm > 0 ? Math.round(node.heart_rate_bpm) + ' BPM' : '--'}</b></div><canvas id="nodeHeartChart" width="320" height="110"></canvas></div>
    </div>`;
  drawNodeScene(node, people);
  const trend = nodeTrends[node.id] || { breath: [], heart: [] };
  drawTrendChart('nodeBreathChart', trend.breath, 6, 30, '#2f6fed', 'rgba(47,111,237,.10)');
  drawTrendChart('nodeHeartChart', trend.heart, 40, 120, '#22a06b', 'rgba(34,160,107,.10)');
}

function renderEvents() {
  const container = document.getElementById('events');
  if (!state.events.length) {
    container.innerHTML = '<div class="empty-state">暂无告警，系统持续监测中</div>';
    return;
  }
  container.innerHTML = state.events.map(event => `<div class="event">
    <time>${event.time}</time>
    <div><b style="color:${event.color}">${event.title}</b><p>${event.detail}</p></div>
  </div>`).join('');
}

function renderInsight() {
  const queue = state.rescueQueue;
  const target = state.zoneById[queue[0] && queue[0].zone] || null;
  const title = target
    ? `${zoneLabel(target)}需要优先复核`
    : (state.system.count ? '检测到候选生命迹象' : '当前未检出稳定生命迹象');
  const detail = target
    ? `${target.name}存活指数 ${Math.round(target.score)}，状态为${target.level}。${target.reasons.length ? target.reasons.join('；') : '建议持续监测并人工复核。'}`
    : '系统持续接收多节点 CSI 数据；若无目标，请确认节点在线、空房基线与现场环境。';
  document.getElementById('insightTitle').textContent = title;
  document.getElementById('insightText').textContent = detail;
  const decision = document.querySelector('.decision-box');
  decision.className = `decision-box ${target && target.score < 50 ? 'danger' : target ? 'warning' : ''}`;
}

function renderHealth() {
  const system = state.system;
  document.getElementById('healthList').innerHTML = `
    <div><span><i class="health-dot ok"></i>前端 Dashboard</span><b>正常</b></div>
    <div><span><i class="health-dot ${wsConnected ? 'ok' : 'idle'}"></i>WebSocket 实时通道</span><b>${wsConnected ? '已连接' : '重连中'}</b></div>
    <div><span><i class="health-dot ${system.nodeOnline ? 'ok' : 'idle'}"></i>感知节点</span><b>${system.nodeOnline} / ${system.nodeTotal}</b></div>
    <div><span><i class="health-dot ${system.calibrating ? 'idle' : 'ok'}"></i>空房基线</span><b>${system.calibrating ? `校准 ${pct(system.calibrationProgress)}%` : (system.note || '已就绪')}</b></div>
    <div><span><i class="health-dot ${system.aiAvailable ? 'ok' : 'idle'}"></i>特征通道</span><b>${system.aiAvailable ? `${system.aiActive} / ${system.aiTotal} 在线` : '未启用'}</b></div>`;
}

document.addEventListener('click', event => {
  const personTarget = event.target.closest('[data-person-card]');
  if (personTarget) {
    selectedPersonId = Number(personTarget.dataset.personCard);
    renderRoom();
    renderPeople();
    renderCharts();
  }
  const nodeButton = event.target.closest('.node-toggle,.node-modal-close');
  if (nodeButton) {
    const id = Number(nodeButton.dataset.nodeId);
    openNodeId = openNodeId === id ? null : id;
    renderNodes();
    renderNodeModal();
  }
});

renderAll();
startEcgLoop();
window.addEventListener('resize', fitRoom);
window.RescueDataAdapter.connect({
  onSnapshot: applySnapshot,
  onStatus: setConnectionStatus,
});
