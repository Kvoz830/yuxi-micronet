/**
 * 心率节律波形核心算法断言
 *
 * 用途：canvas 内容不进 DOM、无法用 grep 验证，且 headless 浏览器下
 *       requestAnimationFrame 几乎不执行（实测 --virtual-time-budget=9000
 *       只跑 1 帧），靠截图无法判断算法是否正确。故把 app.js 中
 *       ECG-CORE-BEGIN / ECG-CORE-END 之间的纯计算区段抽出来做数值断言。
 *
 * 运行：node tools/verify-ecg.js
 * 通过：退出码 0，末行输出 "结果: PASS=n  FAIL=0"
 */
const fs = require('fs');
const path = require('path');

const APP = path.join(__dirname, '..', 'dashboard', 'js', 'app.js');
const src = fs.readFileSync(APP, 'utf8');

const beginAt = src.indexOf('/* ==== ECG-CORE-BEGIN ==== */');
const endAt = src.indexOf('/* ==== ECG-CORE-END ==== */');
if (beginAt < 0 || endAt < 0 || endAt <= beginAt) {
  console.log('EXTRACT_FAIL: 未找到 ECG-CORE-BEGIN / ECG-CORE-END 标记');
  process.exit(1);
}
const code = src.slice(beginAt, endAt);

const M = new Function(code + `
  return { ECG_WAVES, ECG_PX_PER_SEC, ecgSampleUnit, ecgTrackFor, stepEcgTrack };
`)();

let pass = 0;
let fail = 0;
const check = (name, ok, detail) => {
  if (ok) { pass += 1; console.log('  PASS  ' + name + (detail ? '  [' + detail + ']' : '')); }
  else { fail += 1; console.log('  FAIL  ' + name + (detail ? '  [' + detail + ']' : '')); }
};

console.log('== 1. 单个心动周期的波形形态 ==');
let peakV = -Infinity;
let peakU = 0;
for (let u = 0; u < 1; u += 0.0002) {
  const v = M.ecgSampleUnit(u);
  if (v > peakV) { peakV = v; peakU = u; }
}
check('R 峰相位落在 0.375±0.02', Math.abs(peakU - 0.375) < 0.02, 'peakU=' + peakU.toFixed(4));
check('R 峰幅度接近 1.0', peakV > 0.95 && peakV < 1.10, 'peakV=' + peakV.toFixed(4));
check('P 波为正向凸起', M.ecgSampleUnit(0.200) > 0.10, 'P=' + M.ecgSampleUnit(0.200).toFixed(4));
check('T 波为正向凸起', M.ecgSampleUnit(0.625) > 0.20, 'T=' + M.ecgSampleUnit(0.625).toFixed(4));
check('Q 波为负向', M.ecgSampleUnit(0.345) < -0.05, 'Q=' + M.ecgSampleUnit(0.345).toFixed(4));
check('S 波为负向', M.ecgSampleUnit(0.410) < -0.15, 'S=' + M.ecgSampleUnit(0.410).toFixed(4));
check('等电位段接近 0（波形无整体偏移）', Math.abs(M.ecgSampleUnit(0.90)) < 0.02,
  'iso=' + M.ecgSampleUnit(0.90).toFixed(4));

console.log('== 2. 节拍计数：推进 1 秒的 R 峰个数应约等于 bpm/60 ==');
function probe(bpm, seconds) {
  const track = M.ecgTrackFor('probe_' + bpm + '_' + Math.random());
  const dt = 1 / 60;
  const frames = Math.round(seconds / dt);
  for (let i = 0; i < frames; i += 1) M.stepEcgTrack(track, bpm, dt);
  let peaks = 0;
  let inPeak = false;
  let maxAbs = 0;
  for (let i = 0; i < track.buf.length; i += 1) {
    const v = track.buf[i];
    if (Math.abs(v) > maxAbs) maxAbs = Math.abs(v);
    if (v > 0.55) { if (!inPeak) { peaks += 1; inPeak = true; } } else inPeak = false;
  }
  return { peaks, maxAbs, len: track.buf.length };
}
const r60 = probe(60, 1);
const r120 = probe(120, 1);
const r180 = probe(180, 1);
check('60 BPM → 1 秒 1~2 个 R 峰', r60.peaks >= 1 && r60.peaks <= 2, 'peaks=' + r60.peaks);
check('120 BPM → 1 秒 2~3 个 R 峰', r120.peaks >= 2 && r120.peaks <= 3, 'peaks=' + r120.peaks);
check('180 BPM → 1 秒 3~4 个 R 峰', r180.peaks >= 3 && r180.peaks <= 4, 'peaks=' + r180.peaks);
check('心率越高峰越密', r60.peaks < r120.peaks && r120.peaks < r180.peaks,
  r60.peaks + ' < ' + r120.peaks + ' < ' + r180.peaks);

console.log('== 3. 边界值：无有效心率时应为平线 ==');
const r0 = probe(0, 1);
check('bpm=0 无 R 峰', r0.peaks === 0, 'peaks=' + r0.peaks);
check('bpm=0 幅值贴近基线', r0.maxAbs < 0.05, 'maxAbs=' + r0.maxAbs.toFixed(4));
const rNeg = probe(-10, 1);
check('bpm 为负按平线处理', rNeg.peaks === 0 && rNeg.maxAbs < 0.05,
  'peaks=' + rNeg.peaks + ' maxAbs=' + rNeg.maxAbs.toFixed(4));
const rNan = probe(NaN, 1);
check('bpm 为 NaN 按平线处理', rNan.peaks === 0 && rNan.maxAbs < 0.05,
  'peaks=' + rNan.peaks + ' maxAbs=' + rNan.maxAbs.toFixed(4));

console.log('== 4. 缓冲长度稳定（防绘制越界） ==');
check('缓冲长度等于初始宽度 256', r60.len === 256, 'len=' + r60.len);

console.log('');
console.log('结果: PASS=' + pass + '  FAIL=' + fail);
process.exit(fail === 0 ? 0 : 1);
