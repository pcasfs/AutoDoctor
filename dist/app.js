'use strict';
const $ = (id) => document.getElementById(id);
const TYPES = { wav: 'audio/wav', mp3: 'audio/mpeg', m4a: 'audio/mp4', mp4: 'video/mp4' };
const MAX_FILE_SIZE = 20 * 1024 * 1024;
const SITUATION_TARGETS = { STARTUP: 'starter_motor', IDLE: 'drive_belt_system', IDLE_IRREGULAR: 'ignition_idle' };
const TARGET_LABELS = {
  drive_belt_system: '겉벨트·텐셔너', starter_motor: '스타터 모터', timing_chain: '타이밍 체인·텐셔너',
  ignition_idle: '점화 계통·불규칙 공회전', alternator: '발전기 풀리·베어링',
};
const RECORDING_NOTES = {
  drive_belt_system: '공회전 중 엔진룸에서 녹음한 파일을 선택하세요.',
  starter_motor: '시동 조작 직전부터 엔진이 걸리거나 모터가 멈출 때까지 포함한 파일을 선택하세요.',
  timing_chain: '냉간 시동과 공회전 중 실제 녹음한 조건을 선택하세요.',
  ignition_idle: 'RPM과 예열 상태를 알고 있다면 함께 입력하세요.',
  alternator: '공회전 중 녹음 위치와 전기 부하 여부를 기록하세요.',
};
const LIGHTS = {
  SHOP: '🔴 정비소 확인 권장', WATCH: '🟡 지켜보기', SAME: '🟢 평소와 비슷해요',
  BASELINE: '⚪ 내 차 기준음으로 저장', RERECORD: '🔵 다시 녹음·추가 확인',
};
const FAILURES = {
  AUDIO_TOO_LONG: '녹음이 너무 길어요. 60초 이하로 잘라서 다시 올려 주세요.',
  AUDIO_TOO_SHORT: '소리를 분석하려면 1초 이상 녹음해 주세요.',
  AUDIO_SILENT: '소리가 거의 녹음되지 않았어요. 마이크가 가려지지 않았는지 확인하고 다시 녹음해 주세요.',
  AUDIO_DECODE_FAILED: '파일을 읽지 못했어요. WAV, MP3, M4A, MP4 파일인지 확인해 주세요.',
  INVALID_AUDIO: '오디오 데이터가 손상됐어요. 다시 녹음해 주세요.',
  INVALID_FILE_SIZE: '파일 크기가 허용 범위를 벗어났어요. 20MiB 이하 파일을 올려 주세요.',
  WORKER_INTERRUPTED: '서버가 분석 도중 다시 시작됐어요. 잠시 뒤 다시 시도해 주세요.',
  ANALYSIS_FAILED: '분석 중 문제가 생겼어요. 한 번 더 시도하고, 계속 실패하면 WAV 파일로 올려 주세요.',
  FILE_TOO_LARGE: '파일이 너무 커요. 20MiB 이하 파일을 올려 주세요.',
};
const BASELINE_NOTES = {
  NO_BASELINE: ['이 녹음이 내 차의 기준음이 됐어요', '같은 차량 ID로 같은 조건에서 다시 녹음하면, 이 녹음과 비교해 달라진 점을 알려 드려요.'],
  BASELINE_RESET: ['새 기준음으로 저장했어요', '다음 녹음부터는 이 녹음과 비교해요.'],
  CONFIRMATION_REQUIRED: ['평소 소리인지 확인해 주세요', 'GPT 비교 결과가 정상 의심이에요. 평소와 같은 소리였다면 내 차 기준음으로 저장할 수 있어요.'],
  REGISTRATION_HELD: ['기준음 등록을 보류했어요', '이번 녹음은 분석 기록으로 저장했어요. 기준음은 GPT 비교에서 정상 의심으로 나온 공회전 녹음으로 등록할 수 있어요.'],
  CONFIRMED: ['내 차 기준음을 저장했어요', '이 차량을 같은 조건에서 다시 녹음하면 이번 녹음과 비교해요.'],
  RECORDING_TOO_SHORT: ['소리 분석은 완료했어요', '내 차 기준음을 등록하거나 이전 기준음과 비교하려면 공회전 소리를 5초 이상 녹음해 주세요.'],
  RECORDING_CLIPPED: ['소리가 찌그러져 기준음과 비교하지 않았어요', '휴대폰을 조금 더 멀리 두고 다시 녹음해 주세요.'],
  IDLE_ONLY: ['기준음 비교는 공회전 녹음에서 제공해요', '시동 소리는 순간적이라 녹음마다 차이가 커요. 공회전 상태로 녹음하면 평소 소리와 비교해 드려요.'],
};
const BASELINE_LEVELS = {
  SIMILAR: '평소(기준음)와 비슷해요', POSSIBLE_CHANGE: '기준음과 조금 달라요',
  CLEAR_CHANGE: '기준음과 뚜렷하게 달라요', REDUCED: '기준음에 있던 소리가 줄었어요',
};
const SVG_NS = 'http://www.w3.org/2000/svg';
let file = null;
let objectUrl = null;
let controller = null;

function stage(number) {
  ['upload-panel', 'loading-panel', 'result-panel'].forEach((id, index) => { $(id).hidden = index !== number; });
  document.querySelectorAll('[data-step]').forEach((element, index) => {
    element.classList.toggle('active', index === number);
    if (index === number) element.setAttribute('aria-current', 'step');
    else element.removeAttribute('aria-current');
  });
}
function error(message) { $('error').textContent = message; $('error').hidden = false; }
function fileExtension(candidate) { return candidate.name.split('.').pop().toLowerCase(); }
function showPreviewNote(message) {
  const note = $('preview-note');
  if (note) {
    note.textContent = message;
    note.hidden = !message;
  }
}
function syncRecordingFields() {
  const manual = $('target-system').value;
  const situation = $('recording-situation')?.value;
  const target = manual || SITUATION_TARGETS[situation];
  const state = $('operating-state');
  state.disabled = !!target && target !== 'timing_chain';
  if (state.disabled) state.value = target === 'starter_motor' ? 'STARTUP' : 'IDLE';
  const stateField = $('operating-state-field');
  if (stateField) stateField.hidden = manual !== 'timing_chain';
  $('electrical-load-field').hidden = manual !== 'alternator';
  const note = manual ? `직접 선택한 ${TARGET_LABELS[manual]} 참고음과 비교해요. ${RECORDING_NOTES[manual]}`
    : situation === 'STARTUP' ? '시동 소리의 길이와 엔진이 돌아가는 소리로 바뀌는지 확인해요.'
    : situation === 'IDLE' ? '높은 소리가 얼마나 이어지는지 겉벨트 참고음과 비교해요.'
    : situation === 'IDLE_IRREGULAR' ? '엔진 소리의 박자와 크기 변화를 공회전 참고음과 비교해요.'
    : situation === 'UNKNOWN' ? '녹음에서 시동음과 공회전 단서를 찾아보고, 구분이 어려우면 다시 물어봐요.' : '';
  $('recording-note').textContent = note;
}
function selectFile(candidate) {
  if (!candidate) return;
  const extension = fileExtension(candidate);
  const supported = Object.hasOwn(TYPES, extension);
  if (!supported || !candidate.size || candidate.size > MAX_FILE_SIZE) {
    file = null;
    $('analyze').disabled = true;
    showPreviewNote('');
    return error(!supported ? 'WAV, MP3, M4A 또는 MP4 파일을 선택해 주세요.' : '파일 크기는 0바이트 초과, 20MiB 이하여야 합니다.');
  }
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  file = candidate;
  objectUrl = URL.createObjectURL(candidate);
  const player = $('player');
  player.hidden = false;
  showPreviewNote(extension === 'mp4' ? 'MP4 파일을 업로드하고, 영상에서 소리만 추출해 분석해요.' : '');
  player.src = objectUrl;
  $('filename').textContent = candidate.name;
  $('filesize').textContent = candidate.size < 1048576 ? `${(candidate.size / 1024).toFixed(1)} KB` : `${(candidate.size / 1048576).toFixed(1)} MiB`;
  $('drop').hidden = true;
  $('selected').hidden = false;
  $('analyze').disabled = false;
  $('error').hidden = true;
}
function baseUrl() { return window.carDoctorAuth?.apiBase || `${window.location.origin}/api`; }
function endpoint(base, path) {
  const root = new URL(`${base}/`);
  const url = new URL(path.replace(/^\//, ''), root);
  if (url.origin !== root.origin || !url.pathname.startsWith(root.pathname)) throw new Error('잘못된 API 경로입니다.');
  return url.toString();
}
async function send(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (cause) {
    if (cause.name === 'AbortError') throw cause;
    const target = new URL(url);
    if (target.hostname === '127.0.0.1' || target.hostname === 'localhost') {
      throw new Error(`로컬 웹 서버(${target.origin})에 연결할 수 없습니다. 데모 서버와 EC2 포트 포워딩을 확인해 주세요.`);
    }
    throw new Error('네트워크 연결 또는 업로드 대상의 CORS 설정을 확인해 주세요.');
  }
  if (!response.ok) {
    const failure = await response.json().catch(() => null);
    if (options.headers?.Authorization && (response.status === 401 ||
        (response.status === 403 && failure?.message === 'Forbidden' && !failure?.detail))) {
      window.carDoctorAuth?.requireLogin('시연 코드가 만료되었거나 변경됐어요. 다시 입력해 주세요.');
    }
    const detail = failure?.detail || '';
    if (detail === 'BACKEND_UNAVAILABLE') throw new Error('EC2 백엔드에 연결할 수 없습니다. SSH 포트 포워딩과 백엔드 서비스 상태를 확인해 주세요.');
    throw new Error(FAILURES[detail] || `${response.status} ${detail || '요청에 실패했습니다.'}`);
  }
  if (response.status === 204) return null;
  const text = await response.text();
  return text && response.headers.get('content-type')?.includes('application/json') ? JSON.parse(text) : null;
}
function apiOptions(signal, method = 'GET', body) {
  const headers = {};
  const auth = window.carDoctorAuth;
  if (auth) {
    const token = auth.getToken();
    if (!token) {
      auth.requireLogin('시연 코드를 다시 입력해 주세요.');
      throw new Error('시연 코드가 필요합니다.');
    }
    headers.Authorization = `Bearer ${token}`;
  }
  if (body) headers['Content-Type'] = 'application/json';
  return { method, headers, signal, ...(auth ? { redirect: 'error' } : {}), ...(body ? { body: JSON.stringify(body) } : {}) };
}
async function upload(base, candidate, signal) {
  const contentType = TYPES[fileExtension(candidate)];
  const created = await send(endpoint(base, 'uploads'), apiOptions(signal, 'POST', { filename: candidate.name, contentType }));
  if (candidate.size > created.maxBytes) throw new Error(`서버의 업로드 제한은 ${(created.maxBytes / 1048576).toFixed(0)}MiB입니다.`);
  const target = created.upload;
  if (target.method === 'POST') {
    const form = new FormData();
    for (const [name, value] of Object.entries(target.fields)) form.append(name, value);
    form.append('file', candidate);
    await send(target.url, { method: 'POST', body: form, signal });
  } else if (target.method === 'PUT') {
    await send(endpoint(base, target.url), { method: 'PUT', headers: { ...target.headers }, body: candidate, signal });
  } else throw new Error('서버가 지원하지 않는 업로드 방식을 반환했습니다.');
  return created.uploadId;
}
function list(id, values) {
  const element = $(id);
  if (!element) return;
  element.replaceChildren();
  for (const value of values || []) {
    const item = document.createElement('li');
    item.textContent = value;
    element.append(item);
  }
  element.parentElement.hidden = !values || values.length === 0;
}
function showMechanicNote(analysis, target, comparisonLabel, inspectionTarget) {
  const panel = $('mechanic-note-panel');
  if (!panel) return;
  const context = analysis.recordingContext || {};
  const features = analysis.result?.features || {};
  const inferredState = analysis.result?.situationInference?.operatingState;
  const situation = { STARTUP: '시동을 걸 때', IDLE: '시동 후 차가 멈춰 있을 때' }[context.operatingState || inferredState];
  const location = context.location && context.location !== '알 수 없음' ? context.location : null;
  const conditions = [situation && inferredState ? `${situation} (음원에서 추정)` : situation, location].filter(Boolean);

  const gaps = [];
  if (!situation) gaps.push('소리가 난 상황을 알 수 없어요. 다음 녹음에는 시동 중인지, 차가 멈춰 있을 때인지 함께 기록해 주세요.');
  if (!location) gaps.push('녹음 위치가 기록되지 않았어요. 다음 녹음에는 어디에서 소리를 담았는지 함께 적어 주세요.');
  const referenceGaps = analysis.result?.assessment?.referenceDataGaps || [];
  const missing = referenceGaps.map((field) => ({ operatingState: '작동 상황', location: '녹음 위치' }[field])).filter(Boolean);
  if (missing.length) gaps.push(`일부 참고음의 ${missing.join('과 ')}가 확인되지 않았어요.`);
  list('data-gaps', gaps);

  const events = features.highFrequency?.events || [];
  const longest = events.reduce((best, event) => Number.isFinite(event.durationSeconds)
    && event.durationSeconds > (best?.durationSeconds || 0) ? event : best, null);
  const transition = features.starter?.transitionCandidateSeconds;
  const observation = longest ? `높은 소리가 약 ${longest.durationSeconds.toFixed(1)}초 동안 이어졌어요.`
    : Number.isFinite(transition) ? `녹음 시작 약 ${transition.toFixed(1)}초에 소리가 바뀐 구간이 있었어요.`
    : Number.isFinite(features.durationSeconds) ? `녹음 길이는 약 ${features.durationSeconds.toFixed(1)}초예요.`
    : '';
  const comparison = target && comparisonLabel ? `${target} 참고음 비교 결과는 ‘${comparisonLabel}’이에요.` : '';
  const note = analysis.result?.report?.mechanicNote
    || [conditions.length ? `녹음 상황 · ${conditions.join(' / ')}` : '',
      [observation, comparison].filter(Boolean).join(' '),
      inspectionTarget ? `${inspectionTarget} 쪽을 포함해 이 소리가 어디에서 나는지 확인해 주세요.`
        : '이 녹음에서 소리가 어디에서 나는지 확인할 수 있을까요?'].filter(Boolean).join('\n');

  $('mechanic-note-preview').textContent = note;
  $('mechanic-note-select').value = note;
  $('mechanic-note-select').hidden = true;
  $('mechanic-copy-status').textContent = '';
  panel.hidden = false;
}
async function copyMechanicNote() {
  const text = $('mechanic-note-select');
  const status = $('mechanic-copy-status');
  try {
    await navigator.clipboard.writeText(text.value);
    status.textContent = '메모를 복사했어요.';
  } catch (_) {
    text.hidden = false;
    text.focus();
    text.select();
    status.textContent = '선택된 메모를 복사해 주세요.';
  }
}
function showPreviousRecording(comparison) {
  const panel = $('previous-recording');
  if (!panel) return;
  const reference = comparison?.status === 'COMPARABLE_HISTORY_FOUND' ? comparison.references?.[0] : null;
  const changes = reference?.changes;
  const rows = [];
  for (const [label, value, unit, higher, lower] of [
    ['녹음 신호 크기', changes?.rms?.percentChange, '%', '커요', '작아요'],
    ['가장 두드러진 주파수', changes?.dominantFrequencyHz?.delta, 'Hz', '높아요', '낮아요'],
  ]) {
    if (!Number.isFinite(value)) continue;
    const amount = Math.round(Math.abs(value) * 10) / 10;
    rows.push(amount ? `${label} · 이전보다 ${amount}${unit} ${value > 0 ? higher : lower}`
      : `${label} · 이전과 거의 같아요`);
  }
  const date = reference?.createdAt ? new Date(reference.createdAt) : null;
  $('previous-recording-date').textContent = date && Number.isFinite(date.getTime())
    ? `${date.toLocaleString('ko-KR')}에 기록한 같은 차량의 녹음과 비교했어요.` : '';
  list('previous-recording-changes', rows);
}
function showRecordingInference(inference) {
  const panel = $('recording-inference');
  if (!panel) return;
  panel.hidden = !inference;
  if (!inference) return;
  const state = inference.operatingState;
  $('recording-inference-title').textContent = state === 'STARTUP' ? '녹음 상황 추정 · 시동음 포함'
    : state === 'IDLE' ? '녹음 상황 추정 · 공회전 위주' : '소리가 난 상황을 확인해 주세요';
  $('recording-inference-reason').textContent = inference.reason || '';
  $('recording-confirmation').hidden = !!inference.targetSystem || !file;
  $('confirmed-situation').value = '';
  $('confirm-recording').disabled = true;
}
function hertz(value) { return value >= 1000 ? `${(value / 1000).toFixed(1)}kHz` : `${Math.round(value / 10) * 10}Hz`; }
function decibels(value) { return `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(1)}dB`; }
function shape(tag, attributes, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}
// Columns above or below a zero line: how much louder or quieter each frequency band is than the baseline.
// Drawn at the width it is shown at, so labels keep their size on a phone; redrawn when that width changes.
let chartShown = null;
function drawBaselineChart(baseline) {
  const chart = $('baseline-chart');
  const tip = $('baseline-tip');
  const centers = baseline.curve.centersHz;
  const values = baseline.curve.changeDb;
  const limits = baseline.thresholdsDb;
  const width = Math.max(280, Math.round(chart.parentElement.clientWidth) || 560);
  const height = 236, left = 34, right = 8, top = 18, bottom = 30;
  chartShown = { baseline, width };
  const plotWidth = width - left - right, half = (height - top - bottom) / 2;
  const range = Math.ceil((Math.max(limits.clear, ...values.map(Math.abs)) + 1) / 6) * 6;
  const y = (value) => top + half - (value / range) * half;
  const slot = plotWidth / values.length, bar = Math.max(1, Math.min(24, slot - 2));
  const middle = (index) => left + (index + 0.5) * slot;
  chart.replaceChildren();
  tip.hidden = true;
  chart.setAttribute('viewBox', `0 0 ${width} ${height}`);
  chart.setAttribute('aria-label', `주파수 대역별 소리 크기 변화 그래프. ${baseline.summary || ''}`);
  for (const tick of [-range, -range / 2, 0, range / 2, range]) {
    chart.append(shape('line', { x1: left, x2: width - right, y1: y(tick), y2: y(tick), class: tick === 0 ? 'zero' : 'grid' }));
    chart.append(shape('text', { x: left - 6, y: y(tick) + 4, 'text-anchor': 'end' }, `${tick > 0 ? '+' : tick < 0 ? '−' : ''}${Math.abs(tick)}`));
  }
  let lastLabel = -Infinity;
  for (const tick of [200, 500, 1000, 2000, 4000]) {
    const index = centers.findIndex((center) => center >= tick);
    if (index < 1) continue;
    const before = centers[index - 1], after = centers[index];
    const x = middle(index - 1 + Math.log(tick / before) / Math.log(after / before));
    if (x - lastLabel < 46 || width - right - x < 62) continue;
    lastLabel = x;
    chart.append(shape('text', { x, y: height - 10, 'text-anchor': 'middle' }, tick >= 1000 ? `${tick / 1000}kHz` : `${tick}Hz`));
  }
  chart.append(shape('text', { x: width - right, y: height - 10, 'text-anchor': 'end' }, hertz(centers[centers.length - 1]).replace('.0', '')));
  const bars = values.map((value, index) => {
    const x = left + index * slot + (slot - bar) / 2, base = y(0), end = y(value);
    const radius = Math.min(3, bar / 2, Math.abs(base - end));
    const turn = end + (base > end ? radius : -radius);
    const kind = value >= limits.possible ? 'bar-up' : value <= -limits.possible ? 'bar-down' : 'bar-flat';
    const mark = shape('path', { class: kind, d: `M${x},${base}L${x},${turn}Q${x},${end} ${x + radius},${end}L${x + bar - radius},${end}Q${x + bar},${end} ${x + bar},${turn}L${x + bar},${base}Z` });
    chart.append(mark);
    return mark;
  });
  // Name the two threshold lines over the widest stretch of bands that stays below them, so no column runs through a name.
  const labelWidth = 104;
  let run = { from: 0, to: 0 }, from = -1;
  for (let index = 0; index <= values.length; index += 1) {
    if (index < values.length && values[index] < limits.possible - 0.5) { if (from < 0) from = index; continue; }
    if (from >= 0 && (index - from > run.to - run.from || (index === values.length && (index - from) * slot >= labelWidth))) run = { from, to: index };
    from = -1;
  }
  const labelEnd = run.to === values.length ? width - right - 2
    : Math.min(width - right - 2, Math.max(left + labelWidth, left + ((run.from + run.to) / 2) * slot + labelWidth / 2));
  const gap = y(limits.possible) - y(limits.clear);
  [['clear', '뚜렷한 변화'], ['possible', '조금 달라짐']].forEach(([name, label]) => {
    const level = y(limits[name]);
    chart.append(shape('line', { x1: left, x2: width - right, y1: level, y2: level, class: 'limit' }));
    if (name === 'clear' || gap >= 14) chart.append(shape('text', { x: labelEnd, y: level - 5, 'text-anchor': 'end', class: 'limit-label' }, `${label} +${limits[name]}dB`));
  });
  let active = values.reduce((best, value, index) => (Math.abs(value) > Math.abs(values[best]) ? index : best), 0);
  function show(index) {
    bars[active].classList.remove('active');
    active = index;
    bars[index].classList.add('active');
    tip.firstElementChild.textContent = decibels(values[index]);
    tip.lastElementChild.textContent = `${hertz(centers[index])} 부근 · 기준음 대비`;
    tip.style.left = `${Math.min(width - 70, Math.max(70, middle(index)))}px`;
    tip.style.top = `${Math.min(y(values[index]), y(0))}px`;
    tip.hidden = false;
  }
  function hide() { bars[active].classList.remove('active'); tip.hidden = true; }
  values.forEach((value, index) => {
    const target = shape('rect', { class: 'hit', x: left + index * slot, y: top, width: slot, height: half * 2 });
    target.addEventListener('pointermove', () => show(index));
    target.addEventListener('pointerleave', hide);
    chart.append(target);
  });
  chart.onfocus = () => show(active);
  chart.onblur = hide;
  chart.onkeydown = (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    show(Math.min(values.length - 1, Math.max(0, active + (event.key === 'ArrowRight' ? 1 : -1))));
  };
  const rows = $('baseline-table').tBodies[0];
  rows.replaceChildren();
  values.forEach((value, index) => {
    const row = rows.insertRow();
    row.insertCell().textContent = `${hertz(centers[index])} 부근`;
    row.insertCell().textContent = decibels(value);
  });
}
if (typeof ResizeObserver !== 'undefined' && $('baseline-figure')) {
  new ResizeObserver(() => {
    const shown = Math.round($('baseline-chart').parentElement.clientWidth);
    if (chartShown && shown && Math.max(280, shown) !== chartShown.width) drawBaselineChart(chartShown.baseline);
  }).observe($('baseline-figure'));
}
function renderBaseline(baseline, analysis) {
  const panel = $('baseline-panel');
  if (!panel) return;
  const note = BASELINE_NOTES[analysis.baselineConfirmedAt ? 'CONFIRMED' : baseline.status];
  const button = $('baseline-confirm');
  const feedback = $('baseline-confirm-error');
  if (button && feedback) {
    button.hidden = !!analysis.baselineConfirmedAt || baseline.status !== 'CONFIRMATION_REQUIRED';
    button.disabled = false;
    feedback.hidden = true;
    const confirm = async () => {
      button.disabled = true;
      feedback.hidden = true;
      try {
        const saved = await send(endpoint(baseUrl(), `analyses/${analysis.analysisId}/baseline`),
          apiOptions(undefined, 'POST', {}));
        if (!saved.baselineConfirmedAt) throw new Error('기준음 저장을 확인하지 못했어요.');
        if ($('result-panel').hidden || button.onclick !== confirm) return;
        renderBaseline(baseline, saved);
      } catch {
        if (button.onclick !== confirm) return;
        feedback.textContent = '기준음을 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요.';
        feedback.hidden = false;
        button.disabled = false;
      }
    };
    button.onclick = confirm;
  }
  const compared = baseline.status === 'COMPARED';
  panel.hidden = !compared && !note;
  if (panel.hidden) return;
  $('baseline-status').textContent = compared
    ? (baseline.repeated ? '두 번 연속으로 기준음과 뚜렷하게 달라요' : BASELINE_LEVELS[baseline.level] || '')
    : note[0];
  $('baseline-summary').textContent = compared ? baseline.summary || '' : note[1];
  const findings = [];
  if (compared) {
    for (const region of baseline.louder || []) {
      findings.push(`커진 대역 ${hertz(region.bandHz[0])}~${hertz(region.bandHz[1])} · ${decibels(region.changeDb)} · ${region.pattern === 'INTERMITTENT' ? '간헐적으로 나는 소리' : '계속 나는 소리'} · ${region.sound}`);
    }
    for (const tone of baseline.newTones || []) findings.push(`새로 생긴 음 ${hertz(tone.frequencyHz)} 부근 · 주변 소리보다 ${decibels(tone.riseDb)} · ${tone.sound}`);
    for (const region of baseline.quieter || []) findings.push(`줄어든 대역 ${hertz(region.bandHz[0])}~${hertz(region.bandHz[1])} · ${decibels(-region.changeDb)} · ${region.sound}`);
  }
  const items = $('baseline-findings');
  items.replaceChildren();
  for (const text of findings) {
    const item = document.createElement('li');
    item.textContent = text;
    items.append(item);
  }
  $('baseline-figure').hidden = !compared || !baseline.curve;
  if (compared && baseline.curve) drawBaselineChart(baseline);
  $('baseline-meta').textContent = compared
    ? `기준음: ${new Date(baseline.baseline.createdAt).toLocaleString('ko-KR')} 녹음 · 그 뒤 ${baseline.recordingsSinceBaseline}번째 녹음${baseline.conditionsConfirmed ? '' : ' · 예열 상태나 RPM을 입력하지 않아 참고용 비교예요'}`
    : '';
}
function result(analysis) {
  const data = analysis.result || {};
  const report = data.report || {};
  const assessment = data.assessment || {};
  const labels = {
    NORMAL_SUSPECTED: '정상 의심',
    ABNORMAL_SUSPECTED: '이상 의심',
    INSUFFICIENT_DATA: '판단 불가',
  };
  const assessed = assessment.provider === 'NXTCLOUD_GPT';
  $('result-panel').setAttribute('data-verdict', assessed ? assessment.status : '');
  const assessmentFailed = assessment.provider === 'LOCAL_FALLBACK';
  const target = TARGET_LABELS[assessment.targetSystem || analysis.recordingContext?.targetSystem];
  const inspectionTarget = assessed && assessment.status === 'ABNORMAL_SUSPECTED' ? target : null;
  const baseline = data.comparison?.baseline || {};
  const scope = $('result-scope');
  if (scope) {
    scope.textContent = assessed || !['COMPARED', 'NO_BASELINE', 'BASELINE_RESET'].includes(baseline.status)
      ? (target ? `비교 기준 · ${target} 참고음` : '녹음 특징 요약') : '비교 기준 · 내 차 기준음';
    scope.hidden = false;
  }
  $('result-title').textContent = assessed ? labels[assessment.status] || '판단 불가'
    : baseline.status === 'COMPARED' ? '내 차 기준음과 비교했어요'
    : report.trafficLight === 'BASELINE' ? '내 차 기준음을 저장했어요'
    : assessmentFailed ? '판정 결과를 받지 못했어요' : '소리 특징을 확인했어요';
  renderBaseline(baseline, analysis);
  $('assessment-panel').hidden = !assessed || !assessment.reason;
  $('assessment-reason').textContent = assessed ? assessment.reason || '' : '';
  $('result-notice').textContent = assessed ? '참고음과 비교한 결과입니다. 실제 차량 상태는 별도 점검이 필요해요.' : '';
  $('result-notice').hidden = !assessed;
  showRecordingInference(data.situationInference);
  showPreviousRecording(data.comparison);
  const fallbackReport = ['LOCAL_TEMPLATE', 'LOCAL_FALLBACK'].includes(data.reportProvider);
  $('result-summary').textContent = assessed && fallbackReport && assessment.reason
    ? assessment.reason : report.summary || '소리 분석 결과를 확인할 수 없어요.';
  const inspectionFocus = $('inspection-focus');
  if (inspectionFocus) {
    inspectionFocus.hidden = !inspectionTarget;
    $('inspection-target').textContent = inspectionTarget
      ? `${inspectionTarget} 쪽 소리를 확인해 달라고 요청해 보세요. 이 계통의 이상 참고음과 비슷한 특징이 나왔어요.` : '';
  }
  const selection = assessment.referenceSelection;
  const selectionTitle = $('reference-selection-title');
  if (selectionTitle) {
    selectionTitle.textContent = selection?.setId ? `선택한 참고음 · ${selection.setId}` : '참고음을 선택하지 못했어요';
    list('reference-selection-reasons', selection?.reasons);
  }
  const date = new Date(analysis.createdAt);
  const identity = [analysis.vehicleId ? `차량 ${analysis.vehicleId}` : '',
    Number.isFinite(date.getTime()) ? date.toLocaleString('ko-KR') : ''].filter(Boolean).join(' · ');
  const header = $('report-identity');
  if (header) header.textContent = identity;
  $('result-meta').textContent = [analysis.analysisId ? `분석 ID ${analysis.analysisId}` : '',
    header ? '' : identity].filter(Boolean).join(' · ');
  const providerLabels = {
    LOCAL_TEMPLATE: '기본 보고서 형식',
    LOCAL_FALLBACK: '기본 보고서 형식',
    NXTCLOUD_HAIKU: 'Claude Haiku 5.5 보고서',
    NXTCLOUD_GPT: 'GPT 맞춤 보고서',
    CLAUDE: 'Claude 맞춤 보고서',
  };
  const light = $('traffic-light');
  if (light) {
    light.hidden = !LIGHTS[report.trafficLight];
    light.className = `light light-${report.trafficLight || ''}`;
    light.textContent = LIGHTS[report.trafficLight] || '';
  }
  if ($('driver-panel')) {
    $('driver-explanation').textContent = report.driverExplanation || '';
    $('driver-panel').hidden = !report.driverExplanation;
  }
  $('report-provider').textContent = providerLabels[data.reportProvider] || data.reportProvider || '보고서';
  list('observed', report.observedFeatures);
  list('limitations', report.analysisLimitations);
  const checks = report.recommendedChecks || [];
  // The steps that follow from the traffic light come first; without them, the report's own first two checks.
  const actions = report.nextActions?.length && $('extra-checks') ? report.nextActions : null;
  list('checks', actions || ($('extra-checks') ? checks.slice(0, 2) : checks));
  list('extra-checks', actions ? checks : checks.slice(2));
  showMechanicNote(analysis, target, assessed ? labels[assessment.status] : null, inspectionTarget);
  const details = $('report-details');
  if (details) details.open = false;
  stage(2);
  ($('report-heading') || $('reset')).focus();
}
function delay(signal) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, 1500);
    function abort() { clearTimeout(timeout); reject(new DOMException('취소됨', 'AbortError')); }
    signal.addEventListener('abort', abort, { once: true });
  });
}
async function runTriage() {
  const symptom = $('symptom').value.trim();
  if (symptom.length < 2) return error('증상을 2자 이상 적어 주세요.');
  const mileage = $('mileage').value.trim();
  const body = { symptom };
  const vehicleModel = $('vehicle-model').value.trim();
  if (vehicleModel) body.vehicleModel = vehicleModel;
  if (mileage && /^\d+$/.test(mileage)) body.mileageKm = Number(mileage);
  $('error').hidden = true;
  $('triage-run').disabled = true;
  $('triage-run').textContent = 'AI가 증상을 살펴보는 중...';
  try {
    const data = await send(endpoint(baseUrl(), 'triage'), apiOptions(undefined, 'POST', body));
    $('triage-provider').textContent = { NXTCLOUD_GPT: 'GPT 문진 결과', CLAUDE: 'Claude 문진 결과' }[data.provider]
      || '키워드 규칙 기반 결과 (AI 미연결)';
    const suspects = $('triage-suspects');
    suspects.replaceChildren();
    for (const item of data.suspects || []) {
      const li = document.createElement('li');
      const name = document.createElement('strong');
      name.textContent = TARGET_LABELS[item.targetSystem] || item.targetSystem;
      li.append(name, ` · ${item.reason}`);
      suspects.append(li);
    }
    $('triage-scope-note').textContent = data.scopeNote || '';
    $('triage-scope').hidden = !data.scopeNote;
    suspects.hidden = !suspects.children.length;
    $('triage-recording').hidden = !data.recommendedTarget;
    $('triage-question').textContent = data.followUpQuestion || '';
    const guide = $('triage-guide');
    guide.replaceChildren();
    for (const step of data.recordingGuide || []) {
      const li = document.createElement('li');
      li.textContent = step;
      guide.append(li);
    }
    if (data.recommendedTarget) {
      const situation = Object.keys(SITUATION_TARGETS).find((key) => SITUATION_TARGETS[key] === data.recommendedTarget);
      $('recording-situation').value = situation || '';
      $('target-system').value = situation ? '' : data.recommendedTarget;
      if (!situation) $('advanced-settings').open = true;
    }
    syncRecordingFields();
    if (data.operatingState && !$('operating-state').disabled) $('operating-state').value = data.operatingState;
    $('triage-result').hidden = false;
  } catch (cause) {
    error(cause.message || '문진 요청에 실패했습니다.');
  } finally {
    $('triage-run').disabled = false;
    $('triage-run').textContent = '의심 부품 찾기';
  }
}
async function analyze() {
  if (!file || controller) return;
  const selectedFile = file;
  const vehicleId = $('vehicle-id').value.trim();
  const location = $('location').value.trim() || '알 수 없음';
  const rpm = $('rpm').value.trim();
  const manual = $('target-system').value;
  const situationField = $('recording-situation');
  const situation = situationField?.value;
  const targetSystem = manual || SITUATION_TARGETS[situation];
  const vehicleModel = $('vehicle-model').value.trim();
  const electricalLoad = $('electrical-load').value;
  if (situationField && !situation && !manual) {
    situationField.focus();
    return error('소리가 들린 상황을 선택해 주세요. 모르면 ‘잘 모르겠어요’를 선택해 주세요.');
  }
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(vehicleId)) return error('차량 ID는 영문·숫자·_·-를 사용해 1~64자로 입력해 주세요.');
  if (location.length > 100) return error('녹음 위치는 100자까지 입력할 수 있어요.');
  if (rpm && (!/^\d+$/.test(rpm) || Number(rpm) > 20000)) return error('RPM은 0~20000 사이의 정수로 입력해 주세요.');
  const recordingContext = {
    location, operatingState: situation === 'UNKNOWN' && !manual ? null : $('operating-state').value || 'IDLE',
    engineWarm: $('engine-warm').value === '' ? null : $('engine-warm').value === 'true',
    rpm: rpm ? Number(rpm) : null,
  };
  if (targetSystem) recordingContext.targetSystem = targetSystem;
  const symptom = $('symptom')?.value.trim();
  if (symptom) recordingContext.symptom = symptom.slice(0, 300);
  if ($('driver-level')?.value) recordingContext.driverLevel = $('driver-level').value;
  if ($('baseline-reset')?.checked) recordingContext.baselineReset = true;
  if (vehicleModel) recordingContext.vehicleModel = vehicleModel;
  if (targetSystem === 'alternator' && electricalLoad !== '') recordingContext.electricalLoad = electricalLoad === 'true';
  const base = baseUrl();
  controller = new AbortController();
  const active = controller;
  const signal = active.signal;
  $('player').pause();
  $('error').hidden = true;
  stage(1);
  $('loading-text').textContent = '파일을 업로드하고 있습니다.';
  $('cancel').focus();
  try {
    const uploadId = await upload(base, selectedFile, signal);
    $('loading-text').textContent = '분석 작업을 요청하고 있습니다.';
    const created = await send(endpoint(base, 'analyses'), apiOptions(signal, 'POST', { vehicleId, uploadId, recordingContext }));
    $('loading-text').textContent = '서버에서 음향 분석과 보고서 작성을 진행 중입니다.';
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      const analysis = await send(endpoint(base, created.statusUrl), apiOptions(signal));
      if (analysis.status === 'COMPLETED') {
        result(analysis);
        const again = $('baseline-reset');
        if (again) again.checked = false;
        return;
      }
      if (analysis.status === 'FAILED') {
        if (analysis.errorCode === 'AUDIO_DECODE_FAILED' && fileExtension(selectedFile) === 'mp4') {
          throw new Error('MP4에서 소리를 읽을 수 없어요. 소리가 들어 있는 영상인지 확인해 주세요.');
        }
        throw new Error(FAILURES[analysis.errorCode] || `분석 실패: ${analysis.errorCode || '서버 로그를 확인해 주세요.'}`);
      }
      await delay(signal);
    }
    throw new Error(`3분 동안 완료되지 않았습니다. 분석 ID ${created.analysisId}로 서버 상태를 확인해 주세요.`);
  } catch (cause) {
    if (cause.name !== 'AbortError') {
      stage(0);
      error(cause.message || '요청에 실패했습니다.');
      $('status').textContent = '분석 요청이 실패했습니다.';
    }
  } finally { if (controller === active) controller = null; }
}
function reset() {
  if (controller) controller.abort();
  controller = null;
  file = null;
  $('player').pause();
  $('player').removeAttribute('src');
  $('player').load();
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  $('file').value = '';
  $('selected').hidden = true;
  $('drop').hidden = false;
  $('error').hidden = true;
  showPreviewNote('');
  $('analyze').disabled = true;
  const situation = $('recording-situation');
  if (situation) {
    situation.value = '';
    $('target-system').value = '';
    $('operating-state').value = 'IDLE';
    $('electrical-load').value = '';
    $('advanced-settings').open = false;
    syncRecordingFields();
  }
  stage(0);
  $('drop').focus();
}
$('triage-run')?.addEventListener('click', runTriage);
$('drop').addEventListener('click', () => $('file').click());
$('change').addEventListener('click', () => { $('file').value = ''; $('file').click(); });
$('file').addEventListener('change', (event) => selectFile(event.target.files[0]));
['dragenter', 'dragover'].forEach((name) => $('drop').addEventListener(name, (event) => { event.preventDefault(); $('drop').classList.add('drag'); }));
['dragleave', 'drop'].forEach((name) => $('drop').addEventListener(name, (event) => { event.preventDefault(); $('drop').classList.remove('drag'); }));
$('drop').addEventListener('drop', (event) => { if (event.dataTransfer.files.length !== 1) return error('파일을 하나씩 올려 주세요.'); selectFile(event.dataTransfer.files[0]); });
window.addEventListener('dragover', (event) => event.preventDefault());
window.addEventListener('drop', (event) => event.preventDefault());
$('player').addEventListener('error', () => {
  if (!file) return;
  if (fileExtension(file) === 'mp4') {
    $('player').hidden = true;
    showPreviewNote('이 브라우저에서 미리 듣기가 어려워요. 분석하기를 눌러 서버에서 소리를 확인할 수 있어요.');
    return;
  }
  $('analyze').disabled = true;
  error('오디오를 재생할 수 없어요. 파일이 손상되지 않았는지 확인해 주세요.');
});
$('analyze').addEventListener('click', analyze);
$('target-system').addEventListener('change', syncRecordingFields);
$('recording-situation')?.addEventListener('change', syncRecordingFields);
$('confirmed-situation')?.addEventListener('change', () => {
  $('confirm-recording').disabled = !Object.hasOwn(SITUATION_TARGETS, $('confirmed-situation').value);
});
$('confirm-recording')?.addEventListener('click', () => {
  const situation = $('confirmed-situation').value;
  if (!Object.hasOwn(SITUATION_TARGETS, situation)) return;
  $('recording-situation').value = situation;
  syncRecordingFields();
  return analyze();
});
$('copy-mechanic-note')?.addEventListener('click', copyMechanicNote);
$('cancel').addEventListener('click', () => { if (controller) controller.abort(); controller = null; stage(0); $('status').textContent = '화면에서 요청을 취소했습니다. 이미 시작된 서버 작업은 계속될 수 있습니다.'; $('analyze').focus(); });
$('reset').addEventListener('click', reset);
stage(0);
syncRecordingFields();
