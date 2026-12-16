'use strict';
const $ = (id) => document.getElementById(id);
const TYPES = { wav: 'audio/wav', mp3: 'audio/mpeg', m4a: 'audio/mp4' };
const MAX_FILE_SIZE = 20 * 1024 * 1024;
const RECORDING_NOTES = {
  drive_belt_system: '공회전 중 엔진룸에서 녹음한 파일을 선택하세요.',
  starter_motor: '시동 조작 직전부터 엔진이 걸리거나 모터가 멈출 때까지 포함한 파일을 선택하세요.',
  timing_chain: '냉간 시동과 공회전 중 실제 녹음한 조건을 선택하세요.',
  ignition_idle: 'RPM과 예열 상태를 알고 있다면 함께 입력하세요.',
  alternator: '공회전 중 녹음 위치와 전기 부하 여부를 기록하세요.',
};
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
function syncRecordingFields() {
  const target = $('target-system').value;
  const state = $('operating-state');
  state.disabled = !!target && target !== 'timing_chain';
  if (state.disabled) state.value = target === 'starter_motor' ? 'STARTUP' : 'IDLE';
  $('electrical-load-field').hidden = target !== 'alternator';
  $('recording-note').textContent = RECORDING_NOTES[target] || '';
}
function selectFile(candidate) {
  if (!candidate) return;
  const extension = candidate.name.split('.').pop().toLowerCase();
  if (!TYPES[extension] || !candidate.size || candidate.size > MAX_FILE_SIZE) {
    file = null;
    $('analyze').disabled = true;
    return error(!TYPES[extension] ? 'WAV, MP3 또는 M4A 파일을 선택해 주세요.' : '파일 크기는 0바이트 초과, 20MiB 이하여야 합니다.');
  }
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  file = candidate;
  objectUrl = URL.createObjectURL(candidate);
  $('player').src = objectUrl;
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
    throw new Error(`${response.status} ${detail || '요청에 실패했습니다.'}`);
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
  const contentType = TYPES[candidate.name.split('.').pop().toLowerCase()];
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
  element.replaceChildren();
  for (const value of values || []) {
    const item = document.createElement('li');
    item.textContent = value;
    element.append(item);
  }
  element.parentElement.hidden = !values || values.length === 0;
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
  $('result-title').textContent = assessed || report.status !== 'INSUFFICIENT_DATA' ? '분석 완료' : '음향 특징 추출 완료';
  $('assessment-panel').hidden = !assessed;
  $('assessment-status').textContent = assessed ? `GPT-6.1 Sol · ${labels[assessment.status] || '판단 불가'}` : '';
  $('assessment-reason').textContent = assessed ? assessment.reason || '' : '';
  $('result-notice').textContent = assessed
    ? '참고음 기반 예비 판정입니다. 실제 차량 상태나 고장 부품을 확정하려면 추가 확인이 필요합니다.'
    : '음향 특징만으로 차량 상태나 고장 부품을 확정하기 어렵습니다.';
  $('result-summary').textContent = report.summary || '보고서가 없습니다.';
  $('result-meta').textContent = `분석 ID ${analysis.analysisId} · 차량 ${analysis.vehicleId} · ${new Date(analysis.createdAt).toLocaleString('ko-KR')}`;
  const providerLabels = {
    LOCAL_TEMPLATE: '기본 보고서 형식',
    LOCAL_FALLBACK: '기본 보고서 형식',
    NXTCLOUD_HAIKU: 'Claude Haiku 5.5 보고서',
  };
  $('report-provider').textContent = providerLabels[data.reportProvider] || data.reportProvider || '보고서';
  list('observed', report.observedFeatures);
  list('limitations', report.analysisLimitations);
  list('checks', report.recommendedChecks);
  stage(2);
  $('reset').focus();
}
async function history(base, vehicleId, signal) {
  try {
    const response = await send(endpoint(base, `vehicles/${encodeURIComponent(vehicleId)}/analyses?limit=5`), apiOptions(signal));
    list('history', (response.items || []).map((item) => `${new Date(item.createdAt).toLocaleString('ko-KR')} · ${item.status} · ${item.analysisId}`));
  } catch (cause) {
    if (cause.name !== 'AbortError') $('history-note').textContent = '이력을 불러오지 못했습니다.';
  }
}
function delay(signal) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, 1500);
    function abort() { clearTimeout(timeout); reject(new DOMException('취소됨', 'AbortError')); }
    signal.addEventListener('abort', abort, { once: true });
  });
}
async function analyze() {
  if (!file || controller) return;
  const vehicleId = $('vehicle-id').value.trim();
  const location = $('location').value.trim();
  const rpm = $('rpm').value.trim();
  const targetSystem = $('target-system').value;
  const vehicleModel = $('vehicle-model').value.trim();
  const electricalLoad = $('electrical-load').value;
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(vehicleId)) return error('차량 ID는 영문·숫자·_·-를 사용해 1~64자로 입력해 주세요.');
  if (!location || location.length > 100) return error('녹음 위치를 1~100자로 입력해 주세요.');
  if (rpm && (!/^\d+$/.test(rpm) || Number(rpm) > 20000)) return error('RPM은 0~20000 사이의 정수로 입력해 주세요.');
  const recordingContext = {
    location, operatingState: $('operating-state').value || 'IDLE',
    engineWarm: $('engine-warm').value === '' ? null : $('engine-warm').value === 'true',
    rpm: rpm ? Number(rpm) : null,
  };
  if (targetSystem) recordingContext.targetSystem = targetSystem;
  if (vehicleModel) recordingContext.vehicleModel = vehicleModel;
  if (targetSystem === 'alternator' && electricalLoad !== '') recordingContext.electricalLoad = electricalLoad === 'true';
  const base = baseUrl();
  controller = new AbortController();
  const active = controller;
  const signal = active.signal;
  $('player').pause();
  $('error').hidden = true;
  $('history-note').textContent = '';
  stage(1);
  $('loading-text').textContent = '파일을 업로드하고 있습니다.';
  $('cancel').focus();
  try {
    const uploadId = await upload(base, file, signal);
    $('loading-text').textContent = '분석 작업을 요청하고 있습니다.';
    const created = await send(endpoint(base, 'analyses'), apiOptions(signal, 'POST', { vehicleId, uploadId, recordingContext }));
    $('loading-text').textContent = '서버에서 음향 분석과 보고서 작성을 진행 중입니다.';
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      const analysis = await send(endpoint(base, created.statusUrl), apiOptions(signal));
      if (analysis.status === 'COMPLETED') {
        result(analysis);
        if (!window.carDoctorAuth) await history(base, vehicleId, signal);
        return;
      }
      if (analysis.status === 'FAILED') throw new Error(`분석 실패: ${analysis.errorCode || '서버 로그를 확인해 주세요.'}`);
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
  $('analyze').disabled = true;
  stage(0);
  $('drop').focus();
}
$('drop').addEventListener('click', () => $('file').click());
$('change').addEventListener('click', () => { $('file').value = ''; $('file').click(); });
$('file').addEventListener('change', (event) => selectFile(event.target.files[0]));
['dragenter', 'dragover'].forEach((name) => $('drop').addEventListener(name, (event) => { event.preventDefault(); $('drop').classList.add('drag'); }));
['dragleave', 'drop'].forEach((name) => $('drop').addEventListener(name, (event) => { event.preventDefault(); $('drop').classList.remove('drag'); }));
$('drop').addEventListener('drop', (event) => { if (event.dataTransfer.files.length !== 1) return error('파일을 하나씩 올려 주세요.'); selectFile(event.dataTransfer.files[0]); });
window.addEventListener('dragover', (event) => event.preventDefault());
window.addEventListener('drop', (event) => event.preventDefault());
$('player').addEventListener('error', () => { if (!file) return; $('analyze').disabled = true; error('오디오를 재생할 수 없어요. 유효한 WAV, MP3 또는 M4A 파일을 선택해 주세요.'); });
$('analyze').addEventListener('click', analyze);
$('target-system').addEventListener('change', syncRecordingFields);
$('cancel').addEventListener('click', () => { if (controller) controller.abort(); controller = null; stage(0); $('status').textContent = '화면에서 요청을 취소했습니다. 이미 시작된 서버 작업은 계속될 수 있습니다.'; $('analyze').focus(); });
$('reset').addEventListener('click', reset);
stage(0);
syncRecordingFields();
if (window.carDoctorAuth) $('history-panel').hidden = true;
