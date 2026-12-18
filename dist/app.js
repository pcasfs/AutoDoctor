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
  const note = [conditions.length ? `녹음 상황 · ${conditions.join(' / ')}` : '',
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
  const scope = $('result-scope');
  if (scope) {
    scope.textContent = target ? `비교 기준 · ${target} 참고음` : '녹음 특징 요약';
    scope.hidden = false;
  }
  $('result-title').textContent = assessed ? labels[assessment.status] || '판단 불가'
    : assessmentFailed ? '판정 결과를 받지 못했어요' : '소리 특징을 확인했어요';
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
  };
  $('report-provider').textContent = providerLabels[data.reportProvider] || data.reportProvider || '보고서';
  list('observed', report.observedFeatures);
  list('limitations', report.analysisLimitations);
  const checks = report.recommendedChecks || [];
  list('checks', $('extra-checks') ? checks.slice(0, 2) : checks);
  list('extra-checks', checks.slice(2));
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
        return;
      }
      if (analysis.status === 'FAILED') {
        if (analysis.errorCode === 'AUDIO_DECODE_FAILED' && fileExtension(selectedFile) === 'mp4') {
          throw new Error('MP4에서 소리를 읽을 수 없어요. 소리가 들어 있는 영상인지 확인해 주세요.');
        }
        throw new Error(`분석 실패: ${analysis.errorCode || '서버 로그를 확인해 주세요.'}`);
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
