const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function setup(replies = []) {
  const elements = new Map();
  const calls = [];
  const get = (id) => {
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
  get('api-url').value = 'http://127.0.0.1:8000';
  get('api-key').value = 'test-key';
  get('vehicle-id').value = 'demo-car';
  get('location').value = '엔진룸 주변';
  let forms = [];
  class FakeFormData {
    constructor() { this.fields = []; forms.push(this); }
    append(name, value) { this.fields.push([name, value]); }
  }
  const context = {
    document: { getElementById: get, querySelectorAll: () => [], createElement: () => ({ textContent: '' }) },
    window: { addEventListener() {} }, URL: Object.assign(URL, { createObjectURL: () => 'blob:test', revokeObjectURL() {} }),
    FormData: FakeFormData, AbortController, DOMException, setTimeout, clearTimeout,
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
    get, calls, forms,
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

test('S3 업로드부터 결과와 차량 이력까지 실제 API 순서로 표시한다', async () => {
  const app = setup([{ status: 201, body: uploaded }, { status: 204, body: null }, { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [completed] } }]);
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.get('result-panel').hidden, false);
  assert.equal(app.get('result-summary').textContent, '특징 추출 완료');
  assert.equal(app.get('result-title').textContent, '음향 특징 추출 완료');
  assert.equal(app.get('history').children.length, 1);
  assert.deepEqual(app.calls.map((call) => new URL(call.url).pathname), ['/uploads', '/', '/analyses', '/analyses/analysis-1', '/vehicles/demo-car/analyses']);
  assert.equal(app.calls[1].options.headers, undefined, 'S3에는 API 키를 보내지 않는다');
  assert.equal(app.forms[0].fields.at(-1)[0], 'file', 'S3 form에서 파일은 마지막 필드');
  assert.equal(JSON.parse(app.calls[2].options.body).recordingContext.operatingState, 'IDLE');
});

test('로컬 PUT 업로드에는 API 키와 Content-Type을 보낸다', async () => {
  const local = { uploadId: 'upload-1', maxBytes: 20 * 1024 * 1024, upload: { method: 'PUT', url: '/uploads/upload-1/content', headers: { 'Content-Type': 'audio/mpeg' } } };
  const app = setup([{ status: 201, body: local }, { status: 200, body: {} }, { status: 202, body: created }, { status: 200, body: completed }, { status: 200, body: { items: [] } }]);
  app.select('record.mp3', 1024);
  await app.analyze();
  assert.equal(app.calls[1].options.headers['X-API-Key'], 'test-key');
  assert.equal(app.calls[1].options.headers['Content-Type'], 'audio/mpeg');
});

test('20MiB 초과, 빈 파일, 지원하지 않는 확장자를 거부한다', () => {
  for (const [name, size] of [['large.m4a', 20 * 1024 * 1024 + 1], ['empty.wav', 0], ['text.txt', 100]]) {
    const app = setup();
    app.select(name, size);
    assert.equal(app.get('error').hidden, false);
    assert.equal(app.get('analyze').disabled, true);
  }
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

test('원격 HTTP API를 거부하고 요청을 보내지 않는다', async () => {
  const app = setup();
  app.get('api-url').value = 'http://example.com';
  app.select('record.wav', 1024);
  await app.analyze();
  assert.equal(app.calls.length, 0);
  assert.match(app.get('error').textContent, /HTTPS/);
});
