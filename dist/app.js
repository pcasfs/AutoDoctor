'use strict';
const $ = (id) => document.getElementById(id);
const TYPES = { wav: 'audio/wav', mp3: 'audio/mpeg', m4a: 'audio/mp4' };
const MAX_FILE_SIZE = 20 * 1024 * 1024;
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
function baseUrl() {
  let url;
  try { url = new URL($('api-url').value.trim()); } catch (_) { throw new Error('올바른 백엔드 API 주소를 입력해 주세요.'); }
  if (url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('API 주소는 http://localhost:8000 같은 기본 주소로 입력해 주세요.');
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(url.hostname))) throw new Error('원격 API는 HTTPS 주소가 필요합니다.');
  return url.origin;
}
function endpoint(base, path) { return new URL(path.replace(/^\//, ''), `${base}/`).toString(); }
async function send(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (cause) {
    if (cause.name === 'AbortError') throw cause;
    const target = new URL(url);
    if (target.hostname === '127.0.0.1' || target.hostname === 'localhost') {
      throw new Error(`로컬 API(${target.origin})에 연결할 수 없습니다. 이 PC에서 /health 응답과 EC2 포트 포워딩을 확인해 주세요.`);
    }
    throw new Error('네트워크 연결 또는 업로드 대상의 CORS 설정을 확인해 주세요.');
  }
  if (!response.ok) {
    let detail = '';
    try { detail = (await response.json()).detail || ''; } catch (_) { /* S3 can return XML. */ }
    throw new Error(`${response.status} ${detail || '요청에 실패했습니다.'}`);
  }
  if (response.status === 204) return null;
  const text = await response.text();
  return text && response.headers.get('content-type')?.includes('application/json') ? JSON.parse(text) : null;
}
function apiOptions(key, signal, method = 'GET', body) {
  const headers = { 'X-API-Key': key };
  if (body) headers['Content-Type'] = 'application/json';
  return { method, headers, signal, ...(body ? { body: JSON.stringify(body) } : {}) };
}
async function upload(base, key, candidate, signal) {
  const contentType = TYPES[candidate.name.split('.').pop().toLowerCase()];
  const created = await send(endpoint(base, 'uploads'), apiOptions(key, signal, 'POST', { filename: candidate.name, contentType }));
  if (candidate.size > created.maxBytes) throw new Error(`서버의 업로드 제한은 ${(created.maxBytes / 1048576).toFixed(0)}MiB입니다.`);
  const target = created.upload;
  if (target.method === 'POST') {
    const form = new FormData();
    for (const [name, value] of Object.entries(target.fields)) form.append(name, value);
    form.append('file', candidate);
    // Presigned S3 POST에는 API 키를 보내지 않는다.
    await send(target.url, { method: 'POST', body: form, signal });
  } else if (target.method === 'PUT') {
    await send(endpoint(base, target.url), { method: 'PUT', headers: { ...target.headers, 'X-API-Key': key }, body: candidate, signal });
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
  $('result-title').textContent = report.status === 'INSUFFICIENT_DATA' ? '음향 특징 추출 완료' : '분석 완료';
  $('result-summary').textContent = report.summary || '보고서가 없습니다.';
  $('result-meta').textContent = `분석 ID ${analysis.analysisId} · 차량 ${analysis.vehicleId} · ${new Date(analysis.createdAt).toLocaleString('ko-KR')}`;
  $('report-provider').textContent = data.reportProvider === 'LOCAL_TEMPLATE' ? '기본 보고서 형식' : (data.reportProvider || '보고서');
  list('observed', report.observedFeatures);
  list('limitations', report.analysisLimitations);
  list('checks', report.recommendedChecks);
  stage(2);
  $('reset').focus();
}
async function history(base, key, vehicleId, signal) {
  try {
    const response = await send(endpoint(base, `vehicles/${encodeURIComponent(vehicleId)}/analyses?limit=5`), apiOptions(key, signal));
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
  const key = $('api-key').value.trim();
  const vehicleId = $('vehicle-id').value.trim();
  const location = $('location').value.trim();
  const rpm = $('rpm').value.trim();
  if (!key) return error('백엔드 API 키를 입력해 주세요.');
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(vehicleId)) return error('차량 ID는 영문·숫자·_·-를 사용해 1~64자로 입력해 주세요.');
  if (!location || location.length > 100) return error('녹음 위치를 1~100자로 입력해 주세요.');
  if (rpm && (!/^\d+$/.test(rpm) || Number(rpm) > 20000)) return error('RPM은 0~20000 사이의 정수로 입력해 주세요.');
  let base;
  try { base = baseUrl(); } catch (cause) { return error(cause.message); }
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
    const uploadId = await upload(base, key, file, signal);
    $('loading-text').textContent = '분석 작업을 요청하고 있습니다.';
    const recordingContext = {
      location, operatingState: 'IDLE',
      engineWarm: $('engine-warm').value === '' ? null : $('engine-warm').value === 'true',
      rpm: rpm ? Number(rpm) : null,
    };
    const created = await send(endpoint(base, 'analyses'), apiOptions(key, signal, 'POST', { vehicleId, uploadId, recordingContext }));
    $('loading-text').textContent = '서버에서 전처리와 보고서 생성을 진행 중입니다.';
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      const analysis = await send(endpoint(base, created.statusUrl), apiOptions(key, signal));
      if (analysis.status === 'COMPLETED') {
        result(analysis);
        await history(base, key, vehicleId, signal);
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
$('cancel').addEventListener('click', () => { if (controller) controller.abort(); controller = null; stage(0); $('status').textContent = '화면에서 요청을 취소했습니다. 이미 시작된 서버 작업은 계속될 수 있습니다.'; $('analyze').focus(); });
$('reset').addEventListener('click', reset);
stage(0);
