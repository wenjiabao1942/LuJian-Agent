import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, ChevronDown, RefreshCw, Route, Search, X } from 'lucide-react';
import Alfred from './LJ';
import RoadList from './RoadList';
import ConnectedMap from './ConnectedMap';
import ConnectedPlot from './ConnectedPlot';
import { request, chatRequest, RequestError, displayTime, LABELS, STEPS } from './connected';
import type { Bootstrap, Detail, RoadEntry, Step, ChatReply } from './connected';
import './connected.css';

const modelTrainingWarning = /样本|训练窗口|独立验证|模型仅供试验|预测准确性|效果评估/;
const COLORS: Record<string, string> = { free: '#20a984', slow: '#e9ae42', congested: '#ed7662', severe: '#bc4664', missing: '#98a3b5' };
function normalizeSearch(value: string) {
  return value.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
}

function preferredSegment(matches: RoadEntry[]) {
  return matches.find(road => road.model_quality === 'held_out_evaluated' && road.model_state === 'ready')
    ?? matches.find(road => road.model_state === 'ready') ?? matches[0];
}

export default function ConnectedApp() {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [roads, setRoads] = useState<RoadEntry[]>([]);
  const [query, setQuery] = useState('');
  const [id, setId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [step, setStep] = useState<Step>(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [mobile, setMobile] = useState<'data' | 'map'>('data');
  const detailRef = useRef<HTMLElement>(null);
  const connected = boot !== null;
  const [input, setInput] = useState('');
  const [chatOpen,setChatOpen] = useState(false);
  const initialRoad = useRef(false);
  useEffect(()=>{
    if (!chatOpen) return;
    const close=(e:KeyboardEvent)=>{if(e.key==='Escape' && !e.isComposing)setChatOpen(false);};
    window.addEventListener('keydown',close);
    return ()=>window.removeEventListener('keydown',close);
  },[chatOpen]);
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState('');
  const [chatNotice, setChatNotice] = useState('');
  const detailScope = useRef<string | null>(null);
  const [detailRefreshError, setDetailRefreshError] = useState('');
  const [messages, setMessages] = useState<{role: 'user' | 'assistant'; text: string; question?: string; reply?: ChatReply}[]>([]);
  const session = useRef<string | null>(null);
  const chatAbort = useRef<AbortController | null>(null);
  const chatRun = useRef(0);
  const chatEnd = useRef<HTMLDivElement>(null);
  const composing = useRef(false);
  const resetChat = () => { chatRun.current++; chatAbort.current?.abort(); session.current = null; setChatBusy(false); setMessages([]); setChatError(''); setChatNotice(''); };
  const welcome = !id;
  const goHome = () => { setQuery(''); setSearchFocus(null); setChatOpen(false); setId(null); setDetail(null); detailScope.current = null; setStep(0); setBusy(false); setDetailRefreshError(''); setError(''); };
  useEffect(() => () => { chatRun.current++; chatAbort.current?.abort(); }, []);
  function focusChatRoad(road: RoadEntry) {
    setQuery('');
    setSearchFocus({ ...road });
    setId(road.id);
    setStep(0);
  }

  const sendChat = async (choice?: { road: RoadEntry; question: string }) => {
    // A clarification belongs to the question that produced it, not to the current draft.
    const text = choice?.question ?? input.trim();
    if (!text || chatBusy || !boot?.agent_ready) return;
    const question = choice ? text + '（本次选择：' + choice.road.name + '，' + choice.road.direction + '）' : text;
    const selected = choice?.road.id ?? id;
    if (choice) focusChatRoad(choice.road);
    const run = ++chatRun.current; const controller = new AbortController(); chatAbort.current = controller;
    if (!choice) setInput('');
    setChatBusy(true); setChatError(''); setMobile('data');
    const userText = choice ? choice.road.name + ' · ' + choice.road.direction : text;
    setMessages(old => [...old, { role: 'user', text: userText }]);
    const timer = window.setTimeout(() => controller.abort(), 630000);
    try {
      const body = { text: question, session_id: session.current, selected_segment_id: selected, mode: 'auto' };
      let reply: ChatReply;
      try { reply = await chatRequest(body, controller.signal); }
      catch (e) {
        if (!(e instanceof RequestError) || e.code !== 'SESSION_EXPIRED' || controller.signal.aborted) throw e;
        session.current = null;
        setChatNotice('服务中的旧会话已失效，已重新建立对话；此前上下文不再沿用。');
        setMessages([{ role: 'user', text: choice ? text + '（' + userText + '）' : text }]);
        reply = await chatRequest({ ...body, session_id: null }, controller.signal);
      }
      if (run !== chatRun.current) return;
      session.current = reply.session_id;
      setMessages(old => [...old, { role: 'assistant', text: reply.text, question: text, reply }]);
      const ids = new Set([...reply.segment_ids, ...reply.cards.map(card => card.id)]);
      if (ids.size === 1 && !reply.candidates.length) {
        const resolved = roads.find(road => ids.has(road.id));
        if (resolved) focusChatRoad(resolved);
      }
    } catch (e) {
      if (run === chatRun.current) setChatError(controller.signal.aborted ? '问答已取消或超时，请重试。' : (e as Error).message);
    } finally { clearTimeout(timer); if (run === chatRun.current) setChatBusy(false); }
  };
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([request<Bootstrap>('/api/bootstrap', controller.signal), request<{ items: RoadEntry[] }>('/api/roads', controller.signal)])
      .then(([b, r]) => {
        if (controller.signal.aborted) return;
        const visible = r.items;
        setBoot(b);
        setRoads(visible);
        if (!initialRoad.current && visible.length) {
          initialRoad.current=true;
          const first=visible.find(r => r.model_state==='ready' && r.has_speed!==false);
          if(first) setId(prev=>prev ?? first.id);
        }
        setError('');
      })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [refresh]);
  useEffect(() => {
    if (!id || !connected) return;
    const controller = new AbortController();
    const scope = id;
    if (scope !== detailScope.current) { setDetail(null); detailScope.current = scope; }
    setBusy(true); setError(''); setDetailRefreshError('');
    const params = new URLSearchParams({ mode: 'auto' });
    request<Detail>(`/api/roads/${encodeURIComponent(id)}?${params}`, controller.signal)
      .then(d => { if (controller.signal.aborted) return; setDetail(d); if (!d.forecast.length) setStep(0); setBusy(false); })
      .catch(e => { if (!controller.signal.aborted) { setError(e.message); setDetailRefreshError('刷新失败，以下若有数据则来自上一次成功查询，不是刚更新的路况。'); setBusy(false); } });
    return () => controller.abort();
  }, [id, connected, refresh]);
  useEffect(() => {
    // Poll independently of the five-minute ingestion schedule so a just-missed
    // database update does not leave the page another five minutes behind.
    const refreshVisible = () => {
      if (document.visibilityState === 'visible') setRefresh(x => x + 1);
    };
    const timer = window.setInterval(refreshVisible, 15000);
    document.addEventListener('visibilitychange', refreshVisible);
    window.addEventListener('focus', refreshVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', refreshVisible);
      window.removeEventListener('focus', refreshVisible);
    };
  }, []);
  useEffect(() => {
    if (detail?.id) detailRef.current?.parentElement?.scrollTo({top:0});
  }, [detail?.id]);
  useEffect(() => {
    if (chatOpen) chatEnd.current?.scrollIntoView({block:'end'});
  }, [chatOpen,messages,chatBusy,chatError]);
  const [searchFocus, setSearchFocus] = useState<RoadEntry | null>(null);
  const [listOpen, setListOpen] = useState(false);
  const searchBox = useRef<HTMLDivElement>(null);
  const listToggle = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!listOpen) return;
    function closeOutside(event: Event) {
      if (event.target instanceof Node && !searchBox.current?.contains(event.target)) setListOpen(false);
    }
    document.addEventListener('pointerdown', closeOutside);
    document.addEventListener('focusin', closeOutside);
    return () => {
      document.removeEventListener('pointerdown', closeOutside);
      document.removeEventListener('focusin', closeOutside);
    };
  }, [listOpen]);

  const [searchComposing, setSearchComposing] = useState(false);
  const term = normalizeSearch(query);
  const filtered = useMemo(() => roads.filter(road =>
    normalizeSearch(road.name + road.direction).includes(term) || normalizeSearch(road.direction).includes(term.replace(normalizeSearch(road.name), '')) && term.startsWith(normalizeSearch(road.name))
  ), [roads, term]);
  const searchMatches = filtered;
  const exact = searchMatches.filter(road => normalizeSearch(road.name) === term);
  const matches = exact.length ? exact : searchMatches;
  const preferred = preferredSegment(matches);

  function locate(road: RoadEntry) {
    choose(road.id, true);
    setSearchFocus({ ...road });
  }

  function pickFromList(entries: RoadEntry[]) {
    const road = entries.find(item => item.id === id) ?? preferredSegment(entries);
    if (!road) return;
    setListOpen(false);
    setQuery('');
    locate(road);
    listToggle.current?.focus({ preventScroll: true });
  }

  useEffect(() => {
    if (listOpen || !term || searchComposing || !preferred || (!exact.length && matches.length !== 1)) return;
    const timer = window.setTimeout(() => locate(preferred), 220);
    return () => window.clearTimeout(timer);
    // Refreshing the same road list must not move the map while the user pans.
  }, [listOpen, term, searchComposing, preferred?.id, exact.length, matches.length]);

  const directions = detail ? roads.filter(r => r.name === detail.name) : [];
  const target = detail?.forecast.find(p => p.minutes === step);
  const speed = step === 0 ? detail?.latest_observed_speed ?? detail?.speed : target?.speed;
  const state = step === 0 ? detail?.status || 'missing' : target?.status || 'missing';
  const hasChartData = detail?.history.some(p => p.speed !== null) || !!detail?.forecast.length;
  function choose(rid: string, fromSearch = false) {
    setChatOpen(false);
    chatRun.current++;
    chatAbort.current?.abort();
    setChatBusy(false);
    if (!fromSearch) {
      setQuery('');
      setSearchFocus(null);
    }
    setId(rid);
    setStep(0);
    setMobile('data');
  }
  return <div className="app-shell connected-app">
    <header className="app-header">
      <div className="brand"><span className="brand-symbol"><Route size={24} /></span><span><strong>路见 <small>闵行出行助手</small></strong><span className="brand-caption">MINHANG TRAVEL AGENT</span></span></div>
      <div className="header-search" ref={searchBox} onKeyDown={event => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Escape' && listOpen) {
          setListOpen(false);
          listToggle.current?.focus({ preventScroll: true });
        }
        if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
        event.preventDefault();
        if (!listOpen) {
          setListOpen(true);
          return;
        }
        const controls = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('.road-list button'));
        const index = controls.indexOf(document.activeElement as HTMLButtonElement);
        const next = event.key === 'ArrowDown' ? index + 1 : index <= 0 ? controls.length - 1 : index - 1;
        controls[next]?.focus();
      }}>
        <Search size={16} aria-hidden="true" />
        <input aria-label="搜索真实道路" placeholder="搜索路名或方向" value={query}
          onChange={e => { setQuery(e.target.value); setSearchFocus(null); }}
          onCompositionStart={() => setSearchComposing(true)}
          onCompositionEnd={() => setSearchComposing(false)}
          onKeyDown={e => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing || !term || !preferred) return;
            if (listOpen) pickFromList([preferred]);
            else locate(preferred);
          }} />
        {query && <button type="button" className="road-clear" aria-label="清空道路搜索" onClick={() => {
          setQuery('');
          setSearchFocus(null);
          searchBox.current?.querySelector('input')?.focus();
        }}><X size={15} /></button>}
        <button type="button" ref={listToggle} className="road-toggle" aria-expanded={listOpen}
          aria-controls={listOpen ? 'road-list' : undefined} aria-label={listOpen ? '收起道路列表' : '展开道路列表'}
          onClick={() => setListOpen(open => !open)}>
          <ChevronDown size={20} strokeWidth={2.4} aria-hidden="true" />
        </button>
        {listOpen && <RoadList key={term} roads={filtered} selectedId={id} onPick={pickFromList} />}
      </div>
      <span className="demo-badge">路况展示</span>
      <button className="connected-refresh" onClick={() => setRefresh(x => x + 1)} aria-label="刷新数据"><RefreshCw size={17} /></button>
    </header>
    <main className="workspace">
      <div className="workspace-bar"><div className="workspace-title"><span className="workspace-tab"><Activity size={16} />道路与预测</span></div>
        <div className="scene-settings"><span className="scene-time">5 分钟间隔 · 30 分钟预测</span></div></div>
      {boot && boot.road_count === 0 && <div className="connected-warning" role="status">尚未导入道路。</div>}
      {error && <div className="connected-error" role="alert">连接失败：{error}。请检查驱动是否启动。<button onClick={() => setRefresh(x => x + 1)}>重试</button></div>}
      <div className="mobile-switch"><button className={mobile === 'data' ? 'active' : ''} onClick={() => setMobile('data')}>道路数据</button><button className={mobile === 'map' ? 'active' : ''} onClick={() => setMobile('map')}>查看地图</button></div>
      <div className={`workbench connected-workbench show-${mobile}`}>
        <section className="chat-panel connected-data" aria-label="道路数据">
          <div className="chat-panel-header lj-bar">
            <strong><Route size={17}/>道路数据</strong>
            {id && <button className="connected-home" onClick={goHome} aria-label="返回欢迎页"><X size={15}/>返回首页</button>}

          </div>
          <div className="chat-scroll connected-scroll">
            {busy && <div role="status" className="connected-note">{detail ? '正在更新，暂显示上次查询结果…' : '正在读取道路数据…'}</div>}
            {detailRefreshError && <div className="connected-warning" role="alert">{detailRefreshError}</div>}
            {welcome && <div className="connected-welcome" aria-label="路见欢迎页"><span className="welcome-route-mark"><Route size={36} strokeWidth={1.8} /></span><span className="welcome-wordmark">路见</span><h1>看看路况，再从容出发。</h1><p>在地图或道路列表中选择一条路，查看速度与预测。</p></div>}
            {detail && <article ref={detailRef} className="connected-detail" aria-label="所选道路详情">
              <div className="detail-heading"><h2>{detail.name}</h2><span className={`status-badge ${state}`}>{LABELS[state]}</span></div>
              {directions.length > 1 ? <div className="direction-picker" role="group" aria-label="切换行驶方向">
                {directions.map(r => <button type="button" key={r.id} aria-pressed={detail.id === r.id}
                  onClick={() => { if (detail.id !== r.id) choose(r.id); }}>{r.direction}</button>)}
              </div> : <p>{detail.direction}</p>}
              <p><strong>{detail.mode === 'replay' ? '历史回放' : '实时采集'}</strong> · <time dateTime={detail.observed_at ?? detail.reference_at}>{displayTime(detail.observed_at ?? detail.reference_at)}</time></p>
              <p className="connected-note">{detail.segment_count == null ? '' : detail.segment_count === 1 ? '本方向仅 1 个区段有速度，采用该段观测' : detail.segment_count > 1 ? '本方向合计 ' + detail.segment_count + ' 个有效区段，取算术平均' : '本方向本轮无有效区段'}</p>
              <div className="detail-metrics">
                <div>
                  {step ? <span>预测起点 +{step} 分钟</span> : <span className="speed-label">本方向速度</span>}
                  <strong>{speed == null ? '—' : speed.toFixed(step ? 2 : 1)}<small>km/h</small></strong>
                </div>
              </div>
              {target && <p className="connected-note">预测目标：{displayTime(target.target_at)}</p>}
              {detail.warnings.filter(w => !modelTrainingWarning.test(w)).map(w => <p key={w} className="connected-warning" role="status">{w}</p>)}
              {detail.forecast_state !== 'available' && <p className="connected-note">
                {LABELS[detail.forecast_state] || detail.forecast_state}
              </p>}
              {detail.forecast.length > 0 && <div className="connected-steps" aria-label="查看时距">{STEPS.map(h => <button key={h} className={step === h ? 'active' : ''} onClick={() => setStep(h)}>{h ? `+${h}分` : '采集'}</button>)}</div>}
              {hasChartData ? <ConnectedPlot key={detail.id} detail={detail} step={step} onSelect={setStep} /> : <div className="connected-chart-empty" role="status">该道路暂无可用的速度观测。</div>}
              <div className="connected-forecast-values">{detail.forecast.map(p => <button className={step === p.minutes ? 'active' : ''} key={p.minutes} onClick={() => setStep(p.minutes)}><span>+{p.minutes} 分钟</span><strong>{p.speed.toFixed(2)} km/h</strong><span>{LABELS[p.status]}</span>{p.slowdown_alert && <span className="risk-flag">缓行风险</span>}</button>)}</div>

            </article>}
          </div>

        </section>
        <section className="map-panel"><ConnectedMap roads={filtered} allRoads={roads} searchFocus={searchFocus} onShowAll={() => { setQuery(''); setSearchFocus(null); }} selectedId={id} onSelect={choose} detail={detail} color={COLORS[state]} /></section>
      </div>
      <footer className="workspace-footer"><span>每五分钟按路名和方向汇总，同向区段等权平均</span><span>路见 LUJIAN</span></footer>
    </main>
    <Alfred open={chatOpen} busy={chatBusy} toggle={()=>setChatOpen(open=>!open)}>
          <div id="alfred-dialog" className="lj-dialog" hidden={!chatOpen} role="region" aria-label="Alfred 对话">
            <div className="chat-scroll connected-scroll">
              {!messages.length && <div className="lj-empty"><strong>有什么可以帮您？</strong>{detail ? detail.name+' · '+detail.direction : '可以问我路况、出行建议或交通治理。'}</div>}
            <section className="connected-conversation"  aria-label="路见问答记录">
              {messages.map((m, i) => <article className={`connected-chat-message ${m.role}`} key={i}>
                <strong>{m.role === 'user' ? '你' : '路见'}</strong><p>{m.text}</p>
                {!!m.reply?.candidates?.length && <div className="connected-chat-evidence">
                  {m.reply.candidates.map(c => <button type="button" className="connected-candidate" key={c.id}
                    disabled={chatBusy} onClick={() => {
                      const road = roads.find(r => r.id === c.id);
                      if (!road || !m.question) { setChatError('此方向已不可用，请刷新后重新提问。'); return; }
                      if (!boot?.agent_ready) { setChatError('问答服务暂不可用，请稍后重试。'); return; }
                      void sendChat({ road, question: m.question });
                    }}>选择 {c.name} · {c.direction}</button>)}
                </div>}
              </article>)}
              {chatBusy && <p role="status">路见正在查询数据并整理回答…</p>}
              {chatNotice && <p role="status">{chatNotice}</p>}
              {chatError && <p role="alert" className="connected-error">{chatError}</p>}
              <div ref={chatEnd} />
            </section>
          </div>
          <form className="connected-composer" onSubmit={e => { e.preventDefault(); void sendChat(); }}>
            <textarea aria-label="向路见提问" placeholder={boot?.agent_ready ? '询问路况、未来走势或交通知识…' : '请先检查 Agent 配置或密钥，再刷新页面'} value={input} maxLength={2000} onChange={e => setInput(e.target.value)}
              onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
              onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !composing.current && !e.nativeEvent.isComposing) { e.preventDefault(); void sendChat(); } }} />
            <div className="connected-chat-actions"><button type="button" onClick={resetChat}>新对话</button>{!id && <span>可先提问，或选择道路</span>}<button type="submit" disabled={chatBusy || !input.trim() || !boot?.agent_ready}>{chatBusy ? '处理中…' : '发送'}</button></div>
          </form>
          </div>
    </Alfred>
  </div>;
}
