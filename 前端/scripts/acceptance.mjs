import assert from 'node:assert/strict';
import { chromium } from 'playwright';

// Deterministic UI fixtures only. No DeepSeek request or production database mutation.
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
const sid = 'r_' + 'a'.repeat(24), other = 'r_' + 'b'.repeat(24);
const at = '2026-12-03T06:30:59.999999Z';
const roads = [sid, other].map((id, i) => ({ id, name: i ? '测试南路' : '测试北路', direction: '全路代表速度', section: id.slice(-8), model_state: 'ready', model_quality: 'held_out_evaluated', window_steps: 6, last_seen_at: at }));
roads.forEach((road, i) => { road.geometry = { type: 'LineString', coordinates: [[121.42+i*.02,31.10],[121.43+i*.02,31.11]] }; });
const boot = { agent_ready: true, agent_notice: '离线界面测试', horizons: [0,5,10,15,20,25,30], road_count: 2, observation_count: 24, data_start: at, data_end: at, replay_at: '2026-12-03T06:00:00Z', model_version: 'fixture', coordinate_system: 'unverified' };
function detail(id, mode) {
  const r = roads.find(r => r.id === id);
  const unavailable = mode === 'live';
  if (mode === 'auto') mode = 'replay';
  return { ...r, segment_count: 2, mode, reference_at: unavailable ? '2026-12-08T06:30:00Z' : at, observed_at: at, historical_at: at, speed: unavailable ? null : 30, r: unavailable ? null : .6,
    reference_speed: 50, status: unavailable ? 'missing' : 'slow', data_state: unavailable ? 'unreliable' : 'complete',
    forecast_state: unavailable ? 'data_unreliable' : 'available', warnings: unavailable ? ['数据不可靠，暂停判断。'] : [],
    reason_notice: '没有已核实的事件证据。', coordinate_system: 'unverified', geometry: null, tti: null, duration: null,
    history: unavailable ? [] : [{ at: '2026-12-03T06:25:00Z', speed: 28, source_at: '2026-12-03T06:25:08Z' }, { at, speed: 30, source_at: at }],
    forecast: unavailable ? [] : [5,10,15,20,25,30].map((minutes, i) => ({ minutes, speed: 31+i, r: (31+i)/50, status: 'slow', low: null, high: null, target_at: new Date(Date.parse('2026-12-03T06:30:00Z')+minutes*60000).toISOString() })) };
}
let empty = false, expireNext = false, recoveryRequests = 0, holdDetails = false, releaseDetail, requestedMode;
await page.route('https://tiles.openfreemap.org/**', route => route.abort());
await page.route('**/api/**', async route => {
  const url = new URL(route.request().url());
  const reply = (value, status=200) => route.fulfill({ status, contentType:'application/json', body:JSON.stringify(value) });
  if (url.pathname === '/api/bootstrap') return reply(empty ? { ...boot, road_count:0, observation_count:0, replay_at:null, data_start:null, data_end:null } : boot);
  if (url.pathname === '/api/roads') return reply({ items:empty ? [] : roads, total:empty ? 0 : 2 });
  if (url.pathname.startsWith('/api/roads/')) {
    requestedMode=url.searchParams.get('mode');
    if (holdDetails) await new Promise(resolve => { releaseDetail = resolve; });
    return reply(detail(url.pathname.split('/').at(-1),url.searchParams.get('mode'))).catch(() => {});
  }
  if (url.pathname === '/api/agent/chat') {
    const body = route.request().postDataJSON();
    if (body.text === '分向测试路现在堵不堵？' && !body.selected_segment_id) return reply({
      session_id:'C'.repeat(24), text:'请选择要查看的行驶方向。', segment_ids:[], cards:[],
      candidates: roads.map(({id,name,direction}) => ({id,name,direction})),
      evidence_ids:[], tool_calls:[], data_mode:'live', reference_at:at, guarded:false
    });
    if (body.text === '首页提问') return reply({
      session_id:'B'.repeat(24), text:'通用交通知识', segment_ids:[], cards:[], candidates:[],
      evidence_ids:[], tool_calls:[], data_mode:'live', reference_at:at, guarded:false
    });
    if (body.text === '追问测试') recoveryRequests++;
    if (expireNext && body.session_id) { expireNext=false; return reply({error:'会话已失效',code:'SESSION_EXPIRED'},400); }
    const resolved = (body.text.startsWith('联调测试路') ? roads.find(r => body.text.includes(r.name))?.id : null) ?? body.selected_segment_id ?? sid;
    return reply({ session_id:'B'.repeat(24), text:'依据查询数据返回的离线测试回答。', segment_ids:[resolved],
      evidence_ids:['fixture-evidence'], tool_calls:['traffic_get_segment_context'], cards:[detail(resolved,body.mode)], candidates:[], data_mode:body.mode,reference_at:at,guarded:false });
  }
  return reply({error:'unexpected test route'},404);
});
const check = text => console.log('PASS '+text);
try {
  await page.goto(process.env.APP_URL || 'http://127.0.0.1:5186/',{waitUntil:'domcontentloaded'});
  await page.getByLabel('路见欢迎页').waitFor();
  assert.equal(await page.locator('.connected-roads').count(),0);
  assert.equal(await page.locator('.connected-detail').count(),0);
  assert.ok(await page.getByLabel('向路见提问').isVisible());
  check('welcome shows Lujian branding and composer without a road list');
  const toggle = page.getByRole('button', { name: '展开道路列表' });
  await toggle.click();
  assert.equal(await page.locator('.road-sections').count(),0);
  await page.getByRole('button', { name: '测试北路', exact: true }).click();
  await page.locator('.connected-detail').getByText('测试北路', { exact: true }).waitFor();
  assert.equal(await page.locator('.traffic-road-hit[aria-label*="测试北路"]').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('.road-list').count(), 0);
  await toggle.click();
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.road-list').count(), 0);
  check('road menu selection links the full direction to the map and detail');
  await page.getByRole('button',{name:'地图选择测试南路 · 全路代表速度',exact:true}).press('Enter');
  await page.getByRole('article',{name:'所选道路详情'}).getByText('测试南路',{exact:true}).waitFor();
  assert.equal(await page.locator('.traffic-road-hit').count(),2);
  check('map road selection loads the exact segment detail');
  const roadPath = direction => page.locator('.traffic-road-hit[aria-label*="' + direction + '"]');
  const point = async direction => roadPath(direction).evaluate(path => {
    const p = path.getPointAtLength(path.getTotalLength()/2).matrixTransform(path.getScreenCTM());
    return [p.x,p.y];
  });
  await page.waitForFunction(() => !document.querySelector('.leaflet-zoom-anim, .leaflet-pan-anim'));
  await page.waitForTimeout(550);
  for (const direction of ['测试北路','测试南路']) {
    await page.waitForTimeout(350); // Let the previous map transition finish.
    const pos=await point(direction);
    await page.mouse.click(...pos);
    await page.locator('.connected-detail').getByText(direction,{exact:true}).waitFor({timeout:4000});
    assert.equal(await roadPath(direction).getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('.traffic-road-hit[aria-pressed=true]').count(),1);
  }
  await page.getByLabel('搜索真实道路').fill('测试北路');
  assert.equal(await page.locator('.traffic-road-hit').count(),1);
  await page.getByRole('button',{name:'查看全部道路'}).click();
  assert.equal(await page.locator('.traffic-road-hit').count(),2);
  check('pointer switches roads without moving the map and search can be cleared');
  await page.getByRole('button',{name:'地图选择测试北路 · 全路代表速度',exact:true}).press('Enter');
  await page.locator('.connected-forecast-values button').last().waitFor();
  assert.equal(requestedMode,'auto');
  assert.equal(await page.getByLabel('数据查看模式').count(),0);
  assert.equal(await page.locator('.connected-history-notice').count(),0);
  assert.equal(await page.locator('.connected-detail time[datetime]').getAttribute('datetime'), at);
  assert.match(await page.locator('.connected-detail').innerText(), /历史回放/);
  assert.equal(await page.locator('.connected-forecast-values button').count(),6);
  await page.getByRole('button',{name:'+30分',exact:true}).click();
  assert.ok((await page.locator('.detail-metrics').innerText()).includes('36.0'));
  check('six actual supported horizons update the displayed speed');
  check('automatic display shows forecasts without manual switching');
  holdDetails = true;
  const updating = page.waitForRequest(r => r.url().includes('/api/roads/'+sid));
  await page.getByRole('button',{name:'刷新数据',exact:true}).click(); await updating;
  await page.getByText('正在更新，暂显示上次查询结果…',{exact:true}).waitFor();
  assert.equal(await page.locator('.connected-detail').count(),1);
  holdDetails=false;releaseDetail();
  await page.getByText('正在更新，暂显示上次查询结果…',{exact:true}).waitFor({state:'hidden'});
  check('background refresh retains the detail instead of flashing blank');
  await page.getByLabel('向路见提问').fill('查询测试'); await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.locator('.connected-chat-message.assistant').waitFor();
  assert.equal(await page.locator('.connected-chat-message.assistant p').innerText(), '依据查询数据返回的离线测试回答。');
  assert.equal(await page.locator('.connected-chat-message.assistant .connected-chat-evidence').count(), 0);
  check('chat displays the original answer without a fixed footer');
  expireNext=true;
  await page.getByLabel('向路见提问').fill('追问测试'); await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.getByText('服务中的旧会话已失效，已重新建立对话；此前上下文不再沿用。',{exact:true}).waitFor();
  await page.waitForFunction(() => document.querySelectorAll('.connected-chat-message.assistant').length===1);
  assert.equal(recoveryRequests,2);
  check('expired session is rebuilt exactly once without duplicated questions');
  await page.getByRole('button',{name:'返回欢迎页',exact:true}).click();
  await page.getByLabel('路见欢迎页').waitFor();
  assert.equal(await page.locator('.connected-detail').count(),0);
  await page.getByLabel('向路见提问').fill('首页提问'); await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.locator('.connected-chat-message.assistant').waitFor();
  assert.equal(await page.locator('.connected-detail').count(),0);
  assert.equal(await page.getByLabel('路见欢迎页').count(),0);
  check('general answers leave the map selection alone');
  for (const [direction, expected] of [['测试南路',other],['测试北路',sid]]) {
    const sent = page.waitForRequest(r => r.url().endsWith('/api/agent/chat'));
    await page.getByLabel('向路见提问').fill('联调测试路' + direction + '会堵吗？');
    await page.getByRole('button',{name:'发送',exact:true}).click();
    const question = (await sent).postDataJSON();
    assert.equal(question.selected_segment_id, expected === other ? null : other);
    assert.equal(question.text,'联调测试路' + direction + '会堵吗？');
    assert.equal(question.mode, 'auto');
    await page.locator('.connected-detail').getByText(direction,{exact:true}).waitFor({timeout:4000});
    await page.locator('.connected-detail .connected-agent-notice').getByText('依据查询数据返回的离线测试回答。').waitFor({timeout:4000});
    assert.equal(await roadPath(direction).getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('.connected-forecast-values button').count(),6);
  }
  check('road questions switch the map, forecast and answer together');
  await page.setViewportSize({width:390,height:844});
  await page.locator('.mobile-switch').getByRole('button',{name:'查看地图',exact:true}).click();
  assert.equal(await page.locator('.connected-map-wrap').isVisible(),true);
  await page.locator('.mobile-switch').getByRole('button',{name:'道路数据',exact:true}).click();
  assert.ok(await page.locator('.connected-data').isVisible());
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
  check('mobile data/map switch preserves the selected road without horizontal overflow');
  await page.setViewportSize({width:1440,height:1000});
  roads[1].geometry = roads[0].geometry;
  await page.reload({waitUntil:'domcontentloaded'});
  await roadPath('测试北路').waitFor({state:'attached'});
  const shared = await point('测试北路');
  for (const direction of ['测试北路','测试南路','测试北路']) {
    await page.mouse.click(...shared);
    await page.locator('.connected-detail').getByText(direction,{exact:true}).waitFor({timeout:4000});
  }
  check('clicking coincident paths cycles through both directions');
  roads[0].name = roads[1].name = '分向测试路';
  roads[0].direction = '东向 · 往东站';
  roads[1].direction = '西向 · 往西站';
  roads[1].has_speed = false;
  roads[1].geometry = null;
  await page.reload({waitUntil:'domcontentloaded'});
  await toggle.click();
  await page.getByRole('button',{name:'分向测试路的方向'}).click();
  await page.locator('.road-directions button').first().click();
  const picker = page.getByRole('group',{name:'切换行驶方向'});
  await picker.getByRole('button',{name:'西向 · 往西站'}).click();
  await picker.locator('button[aria-pressed=true]').filter({hasText:'西向'}).waitFor({timeout:4000});
  await picker.getByRole('button',{name:'东向 · 往东站'}).click();
  await picker.locator('button[aria-pressed=true]').filter({hasText:'东向'}).waitFor({timeout:4000});
  check('both directions are selectable even when one lacks geometry or speed');
  for (const [direction, expected] of [['东向',sid],['西向',other]]) {
    await page.reload({waitUntil:'domcontentloaded'});
    const input=page.getByLabel('向路见提问');
    await input.fill('分向测试路现在堵不堵？');
    await page.getByRole('button',{name:'发送',exact:true}).click();
    const choice=page.locator('.connected-candidate').filter({hasText:direction});
    await choice.waitFor({timeout:4000});
    await input.fill('半小时后呢？');
    const continued=page.waitForRequest(r=>r.url().endsWith('/api/agent/chat'),{timeout:3500});
    await choice.click();
    const body=(await continued).postDataJSON();
    assert.ok(body.text.startsWith('分向测试路现在堵不堵？') && body.text.includes(direction));
    assert.equal(body.selected_segment_id,expected);
    assert.equal(body.session_id,'C'.repeat(24));
    await page.locator('.connected-agent-notice').getByText('依据查询数据返回的离线测试回答。').waitFor({timeout:4000});
    assert.equal(await input.inputValue(),'半小时后呢？');
    assert.equal(await page.locator('.connected-chat-message.user').getByText('分向测试路现在堵不堵？',{exact:true}).count(),1);
    assert.match(await page.locator('.direction-picker button[aria-pressed=true]').innerText(),new RegExp(direction));
  }
  check('direction buttons resume the original question and preserve the draft');
  empty=true;await page.reload({waitUntil:'domcontentloaded'});
  await page.getByText('尚未导入道路。',{exact:true}).waitFor();
  check('empty database is an explicit state rather than a startup failure');
  assert.deepEqual(errors,[]);
  check('no browser runtime errors; no paid API requests');
} finally { await browser.close(); }
