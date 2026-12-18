const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const html = fs.readFileSync(path.join(__dirname, '../dist/index.html'), 'utf8');
const reportIds = new Set(Array.from(html.matchAll(/\bid="([^"]+)"/g), (match) => match[1]));

function setup(replies = [], auth, ids = reportIds) {
  const elements = new Map();
  const calls = [];
  const copied = [];
  const get = (id) => {
    if (!ids.has(id)) return null;
    if (!elements.has(id)) {
      const element = {
        value: '', hidden: false, disabled: true, events: {}, children: [], textContent: '',
        parentElement: { hidden: false },
        classList: { toggle() {}, add() {}, remove() {} },
        addEventListener(name, handler) { this.events[name] = handler; },
        setAttribute() {}, removeAttribute() {}, focus() {}, pause() {}, load() {}, click() {},
        replaceChildren() { this.children = []; },
        append(child) { this.children.push(child); },
      };
      elements.set(id, element);
    }
    return elements.get(id);
  };
  get('vehicle-id').value = 'demo-car';
  get('location').value = '엔진룸 주변';
  if (get('recording-situation')) get('recording-situation').value = 'UNKNOWN';
  let forms = [];
  class FakeFormData {
    constructor() { this.fields = []; forms.push(this); }
    append(name, value) { this.fields.push([name, value]); }
  }
  const context = {
    document: { getElementById: get, querySelectorAll: () => [], createElement: () => ({ textContent: '' }) },
    window: { addEventListener() {}, location: { origin: 'http://127.0.0.1:3000' }, carDoctorAuth: auth }, URL: Object.assign(URL, { createObjectURL: () => 'blob:test', revokeObjectURL() {} }),
    FormData: FakeFormData, AbortController, DOMException, setTimeout, clearTimeout,
    navigator: { clipboard: { async writeText(value) { copied.push(value); } } },
    fetch: async (url, options) => {
      calls.push({ url, options });
      const reply = replies.shift();
      if (!reply) throw new Error('Unexpected fetch');
      if (reply.throw) throw reply.throw;
      return {
        ok: reply.status < 400, status: reply.status || 200,
        headers: { get: () => reply.body === null ? 'application/xml' : 'application/json' },
        text: async () => reply.body === null ? '' : JSON.stringify(reply.body),
        json: async () => reply.body,
      };
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../dist/app.js'), 'utf8'), context);
  return {
    get, calls, forms, copied,
    select(name, size) { get('file').events.change({ target: { files: [{ name, size }] } }); },
    analyze() { return get('analyze').events.click(); },
  };
}
const uploaded = { uploadId: 'upload-1', maxBytes: 20 * 1024 * 1024, upload: { method: 'POST', url: 'https://bucket.s3.amazonaws.com', fields: { key: 'raw/test', 'Content-Type': 'audio/wav' } } };
const created = { analysisId: 'analysis-1', statusUrl: '/analyses/analysis-1' };
const completed = {
  analysisId: 'analysis-1', vehicleId: 'demo-car', createdAt: '2026-12-01T00:00:00Z', status: 'COMPLETED',
  result: { reportProvider: 'LOCAL_TEMPLATE', report: { status: 'INSUFFICIENT_DATA', summary: '특징 추출 완료', observedFeatures: ['3초'], analysisLimitations: ['진단 불가'], recommendedChecks: ['재녹음'] } },
};

test('S3 업로드에서 보고서까지 표시하고 비교 대상이 없으면 비교 영역을 숨긴다', async () => {
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null }, { status: 202, body: created }, { status: 200, body: completed }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('result-panel').hidden, false);
  assert.equal(app.get('result-summary').textContent, '특징 추출 완료');
  assert.equal(app.get('result-title').textContent, '소리 특징을 확인했어요');
  assert.equal(app.get('history'), null);
  assert.equal(app.get('previous-recording-changes').parentElement.hidden, true);
  assert.deepEqual(app.calls.map((call) => new URL(call.url).pathname), ['/api/uploads', '/', '/api/analyses', '/api/analyses/analysis-1']);
  assert.equal(app.calls[0].options.headers['X-API-Key'], undefined, '브라우저 API 요청에 키가 없어야 한다');
  assert.equal(app.calls[1].options.headers, undefined, 'S3에는 API 키를 보내지 않는다');
  assert.equal(app.forms[0].fields.at(-1)[0], 'file', 'S3 form에서 파일은 마지막 필드');
  const { recordingContext } = JSON.parse(app.calls[2].options.body);
  assert.equal(recordingContext.operatingState, null);
  assert.equal(recordingContext.targetSystem, undefined);
  assert.equal(app.get('result-scope').textContent, '녹음 특징 요약');
});

test('정상 의심 녹음은 결과에서 사용자가 눌러야 기준음으로 저장한다', async () => {
  const analysis = { ...completed, result: {
    ...completed.result,
    assessment: { provider: 'NXTCLOUD_GPT', status: 'NORMAL_SUSPECTED' },
    comparison: { baseline: { status: 'CONFIRMATION_REQUIRED' } },
  } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: analysis },
    { status: 200, body: { ...analysis, baselineConfirmedAt: '2026-12-18T00:00:00Z' } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.calls.length, 4);
  const button = app.get('baseline-confirm');
  assert.equal(button.hidden, false);
  await button.onclick();
  assert.equal(new URL(app.calls[4].url).pathname, '/api/analyses/analysis-1/baseline');
  assert.equal(app.calls[4].options.method, 'POST');
  assert.equal(app.get('baseline-status').textContent, '내 차 기준음을 저장했어요');
  assert.equal(button.hidden, true);
});

test('등록 보류 결과에는 기준음 확인 버튼이 없다', async () => {
  const analysis = { ...completed, result: {
    ...completed.result, comparison: { baseline: { status: 'REGISTRATION_HELD' } },
  } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: analysis }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('baseline-confirm').hidden, true);
  assert.equal(app.get('baseline-status').textContent, '기준음 등록을 보류했어요');
});

test('비교 가능한 이전 녹음이 있으면 가장 최근 기록의 측정값 차이만 표시한다', async () => {
  const result = { ...completed, result: { ...completed.result, comparison: {
    status: 'COMPARABLE_HISTORY_FOUND', references: [
      { analysisId: 'previous-id', createdAt: '2026-11-30T12:00:00Z', changes: {
        rms: { percentChange: 12.34 }, dominantFrequencyHz: { delta: -5 },
      } },
      { analysisId: 'older-id', changes: { rms: { percentChange: 90 } } },
    ],
  } } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }]);
  app.select('record.wav', 1024);
  await app.analyze();
  const changes = app.get('previous-recording-changes');
  assert.equal(changes.parentElement.hidden, false);
  assert.deepEqual(changes.children.map((child) => child.textContent), [
    '녹음 신호 크기 · 이전보다 12.3% 커요', '가장 두드러진 주파수 · 이전보다 5Hz 낮아요',
  ]);
  assert.match(app.get('previous-recording-date').textContent, /같은 차량/);
  assert.doesNotMatch(app.get('previous-recording-date').textContent, /previous-id|older-id/);
});

test('운전자가 부품을 몰라도 선택한 상황에 맞는 참고음 비교를 요청한다', async () => {
  for (const [situation, state, target, label] of [
    ['STARTUP', 'STARTUP', 'starter_motor', '스타터 모터'], ['IDLE', 'IDLE', 'drive_belt_system', '겉벨트·텐셔너'],
    ['IDLE_IRREGULAR', 'IDLE', 'ignition_idle', '점화 계통·불규칙 공회전'],
  ]) {
    const analysis = { ...completed, recordingContext: { targetSystem: target }, result: {
      ...completed.result, assessment: { referenceSelection: { setId: 'TEST-01', reasons: ['공회전 조건 일치'] } },
    } };
    const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
      { status: 202, body: created }, { status: 200, body: analysis }, { status: 200, body: { items: [] } }]);
    app.get('recording-situation').value = situation;
    app.get('recording-situation').events.change();
    app.select('record.wav', 1024);
    await app.analyze();
    const { recordingContext } = JSON.parse(app.calls[2].options.body);
    assert.equal(recordingContext.targetSystem, target);
    assert.equal(recordingContext.operatingState, state);
    assert.equal(app.get('result-scope').textContent, `비교 기준 · ${label} 참고음`);
    assert.match(app.get('reference-selection-title').textContent, /TEST-01/);
    assert.equal(app.get('reference-selection-reasons').children[0].textContent, '공회전 조건 일치');
  }
});

test('정비소 메모는 녹음 상황과 측정·판정값으로 만들고 복사할 수 있다', async () => {
  const analysis = { ...completed, recordingContext: { targetSystem: 'drive_belt_system', operatingState: 'IDLE' },
    result: { ...completed.result,
      assessment: { provider: 'NXTCLOUD_GPT', status: 'ABNORMAL_SUSPECTED', referenceDataGaps: ['operatingState'] },
      features: { highFrequency: { events: [{ durationSeconds: 0.2 }, { durationSeconds: 2.864 }] } },
    },
  };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: analysis }, { status: 200, body: { items: [] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.match(app.get('data-gaps').children[0].textContent, /녹음 위치/);
  assert.match(app.get('data-gaps').children[1].textContent, /참고음의 작동 상황/);
  await app.get('copy-mechanic-note').events.click();
  assert.equal(app.copied[0], app.get('mechanic-note-preview').textContent);
  assert.match(app.copied[0], /차가 멈춰 있을 때/);
  assert.match(app.copied[0], /2\.9초/);
  assert.match(app.copied[0], /이상 의심/);
  assert.match(app.copied[0], /겉벨트·텐셔너 쪽을 포함해/);
  assert.equal(app.get('inspection-focus').hidden, false);
  assert.match(app.get('inspection-target').textContent, /이 계통의 이상 참고음과 비슷한 특징/);
  assert.doesNotMatch(app.copied[0], /analysis-1|demo-car/);
});

test('정상·판단 불가·호출 실패에서는 점검할 계통을 제안하지 않는다', async () => {
  for (const [provider, status] of [
    ['NXTCLOUD_GPT', 'NORMAL_SUSPECTED'], ['NXTCLOUD_GPT', 'INSUFFICIENT_DATA'],
    ['LOCAL_FALLBACK', 'ABNORMAL_SUSPECTED'],
  ]) {
    const analysis = { ...completed, recordingContext: { targetSystem: 'ignition_idle' },
      result: { ...completed.result, assessment: { provider, status } } };
    const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
      { status: 202, body: created }, { status: 200, body: analysis }, { status: 200, body: { items: [] } }]);
    app.select('record.wav', 1024);
    await app.analyze();
    assert.equal(app.get('inspection-focus').hidden, true);
    assert.doesNotMatch(app.get('mechanic-note-preview').textContent, /쪽을 포함해/);
  }
});

test('상황을 고르지 않으면 일반 분석으로 넘어가지 않는다', async () => {
  const app = setup();
  app.get('recording-situation').value = '';
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.calls.length, 0);
  assert.match(app.get('error').textContent, /상황을 선택/);
});

test('자동 판정이 애매하면 상황을 확인하고 같은 파일로 다시 요청한다', async () => {
  const uncertain = { ...completed, result: { ...completed.result,
    situationInference: { operatingState: null, targetSystem: null, reason: '선명한 시동음이 없어요.' } } };
  const confirmed = { ...completed, recordingContext: { operatingState: 'STARTUP', targetSystem: 'starter_motor' } };
  const responses = (analysis) => [{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: analysis }];
  const app = setup([...responses(uncertain), ...responses(confirmed)]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('recording-confirmation').hidden, false);
  assert.match(app.get('recording-inference-reason').textContent, /시동음/);
  app.get('confirmed-situation').value = 'STARTUP';
  app.get('confirmed-situation').events.change();
  await app.get('confirm-recording').events.click();
  assert.equal(JSON.parse(app.calls[6].options.body).recordingContext.targetSystem, 'starter_motor');
  assert.equal(app.forms[0].fields.at(-1)[1], app.forms[1].fields.at(-1)[1]);
  assert.equal(app.get('recording-inference').hidden, true);
});

test('로컬 PUT 업로드는 프록시 경유로 Content-Type만 보낸다', async () => {
  const local = { uploadId: 'upload-1', maxBytes: 20 * 1024 * 1024, upload: { method: 'PUT', url: '/uploads/upload-1/content', headers: { 'Content-Type': 'audio/mpeg' } } };
  const app = setup([{ status: 201, body: local }, { status: 200, body: {} }, { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [] } }]);
  app.select('record.mp3', 1024);
  await app.analyze();
  assert.equal(new URL(app.calls[1].url).pathname, '/api/uploads/upload-1/content');
  assert.equal(app.calls[1].options.headers['X-API-Key'], undefined);
  assert.equal(app.calls[1].options.headers['Content-Type'], 'audio/mpeg');
});

test('모의 판정과 측정 근거를 결과 화면에 표시한다', async () => {
  const report = {
    ...completed.result.report,
    observedFeatures: ['모의 판정 · 판단 불가', '고주파 후보 구간 수 · 검사음 2개'],
  };
  const result = { ...completed, result: { ...completed.result, report } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }, { status: 200, body: { items: [] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.deepEqual(app.get('observed').children.map((entry) => entry.textContent), report.observedFeatures);
});

test('하이쿠 보고서의 출처를 결과 화면에 표시한다', async () => {
  const result = { ...completed, result: { ...completed.result, reportProvider: 'NXTCLOUD_HAIKU' } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }, { status: 200, body: { items: [] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('report-provider').textContent, 'Claude Haiku 5.5 보고서');
});

test('게이트웨이 GPT 맞춤 보고서의 출처를 결과 화면에 표시한다', async () => {
  const result = { ...completed, result: { ...completed.result, reportProvider: 'NXTCLOUD_GPT' } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }, { status: 200, body: { items: [] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('report-provider').textContent, 'GPT 맞춤 보고서');
});

test('판정과 두 가지 다음 행동을 먼저 보여주고 상세 내용은 접는다', async () => {
  const result = { ...completed, result: { ...completed.result,
    reportProvider: 'NXTCLOUD_HAIKU',
    assessment: { provider: 'NXTCLOUD_GPT', status: 'ABNORMAL_SUSPECTED', reason: '높은 소리가 길게 이어졌어요.' },
    report: { ...completed.result.report, recommendedChecks: ['같은 위치에서 다시 녹음', '정비 시 음원 공유', '녹음 거리 기록'] },
  } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }, { status: 200, body: { items: [] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('result-title').textContent, '이상 의심');
  assert.equal(app.get('report-details').open, false);
  assert.equal(app.get('checks').children.length, 2);
  assert.equal(app.get('extra-checks').children[0].textContent, '녹음 거리 기록');
});

test('이전 HTML에 세부 보고서 요소가 없어도 새 스크립트가 결과를 표시한다', async () => {
  const legacyIds = new Set(reportIds);
  legacyIds.delete('report-details');
  legacyIds.delete('extra-checks');
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [] } }], undefined, legacyIds);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('result-panel').hidden, false);
  assert.equal(app.get('result-summary').textContent, '특징 추출 완료');
});

test('배포 화면은 Gateway에만 로그인 토큰을 보내고 하이쿠 보고서를 표시한다', async () => {
  const apiBase = 'https://example.execute-api.us-east-1.amazonaws.com';
  const auth = { apiBase, getToken: () => 'test-token' };
  const result = { ...completed, result: { ...completed.result, reportProvider: 'NXTCLOUD_HAIKU' } };
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: result }], auth);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.deepEqual(app.calls.map(({ url }) => url), [
    `${apiBase}/uploads`, uploaded.upload.url, `${apiBase}/analyses`, `${apiBase}/analyses/analysis-1`,
  ]);
  assert.deepEqual(app.calls.map(({ options }) => options.headers?.Authorization),
    ['Bearer test-token', undefined, 'Bearer test-token', 'Bearer test-token']);
  assert.equal(app.get('report-provider').textContent, 'Claude Haiku 5.5 보고서');
});

test('배포 화면에서 토큰이 만료되면 로그인으로 돌아가고 API를 호출하지 않는다', async () => {
  const messages = [];
  const auth = {
    apiBase: 'https://example.execute-api.us-east-1.amazonaws.com', getToken: () => null,
    requireLogin: (message) => messages.push(message),
  };
  const app = setup([], auth);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.calls.length, 0);
  assert.equal(messages.length, 1);
});

test('스타터는 시동 조건을 선택하고 발전기는 전기 부하를 전송한다', async () => {
  const responses = () => [{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [] } }];
  for (const [target, state] of [['starter_motor', 'STARTUP'], ['alternator', 'IDLE']]) {
    const app = setup(responses());
    app.get('recording-situation').value = state === 'STARTUP' ? 'IDLE' : 'STARTUP';
    app.get('target-system').value = target;
    app.get('target-system').events.change();
    app.get('electrical-load').value = 'false';
    assert.equal(app.get('operating-state').value, state);
    assert.equal(app.get('electrical-load-field').hidden, target !== 'alternator');
    app.select('record.wav', 1024);
    await app.analyze();
    const context = JSON.parse(app.calls[2].options.body).recordingContext;
    assert.equal(context.targetSystem, target);
    assert.equal(context.operatingState, state);
    assert.equal(context.electricalLoad, target === 'alternator' ? false : undefined);
  }
});

test('20MiB 초과, 빈 파일, 지원하지 않는 확장자를 거부한다', () => {
  for (const [name, size] of [['large.m4a', 20 * 1024 * 1024 + 1], ['empty.wav', 0], ['text.txt', 100]]) {
    const app = setup();
    app.select(name, size);
    assert.equal(app.get('error').hidden, false);
    assert.equal(app.get('analyze').disabled, true);
  }
});

test('MP4 미리 듣기에 실패해도 영상으로 업로드해 서버에서 분석한다', async () => {
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null },
    { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [] } }]);
  app.select('record.MP4', 1024);
  app.get('player').events.error();
  assert.equal(app.get('analyze').disabled, false);
  assert.match(app.get('preview-note').textContent, /서버에서 소리를 확인/);
  await app.analyze();
  assert.equal(JSON.parse(app.calls[0].options.body).contentType, 'video/mp4');
  assert.equal(app.get('result-panel').hidden, false);
});

test('서버 오류를 표시하고 결과를 만들지 않는다', async () => {
  const app = setup([{ status: 401, body: { detail: 'INVALID_API_KEY' } }]);
  app.select('record.m4a', 1024);
  await app.analyze();
  assert.equal(app.get('upload-panel').hidden, false);
  assert.equal(app.get('result-panel').hidden, true);
  assert.match(app.get('error').textContent, /401/);
});

test('로컬 API 연결 거부 시 포트 포워딩 확인을 안내한다', async () => {
  const app = setup([{ throw: new TypeError('Failed to fetch') }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.match(app.get('error').textContent, /포트 포워딩/);
  assert.equal(app.get('result-panel').hidden, true);
});

test('데모 프록시가 백엔드 연결 실패를 알리면 SSH 터널 확인을 안내한다', async () => {
  const app = setup([{ status: 502, body: { detail: 'BACKEND_UNAVAILABLE' } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.match(app.get('error').textContent, /SSH 포트 포워딩/);
});

test('화면과 브라우저 코드에 API 키 입력·전송이 없다', () => {
  const html = fs.readFileSync(path.join(__dirname, '../dist/index.html'), 'utf8');
  const js = fs.readFileSync(path.join(__dirname, '../dist/app.js'), 'utf8');
  assert.doesNotMatch(html, /id="api-key"/);
  assert.doesNotMatch(js, /X-API-Key/);
});
