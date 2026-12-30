import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { displayTime } from './connected';
import type { Detail, Step } from './connected';
echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer]);

function Overview({ detail, step }: { detail: Detail; step: Step }) {
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!element.current) return;
    const chart = echarts.init(element.current);
    const samples = detail.recent_observations;
    if (samples?.length) {
      chart.setOption({
        grid: { left: 46, right: 20, top: 34, bottom: 50 },
        tooltip: { trigger: 'axis', confine: true, valueFormatter: (v: unknown) => `${v} km/h` },
        xAxis: {
          type: 'category',
          data: samples.map(p => displayTime(p.at)),
          axisLabel: {
            hideOverlap: true, showMinLabel: true, showMaxLabel: true, lineHeight: 16,
            formatter: (_: string, index: number) => {
              const date = new Date(samples[index].at);
              const day = date.toLocaleDateString('zh-CN', {timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit'});
              return day + '\n' + displayClock(samples[index].at);
            },
          },
        },
        yAxis: { type: 'value', name: 'km/h', scale: true, minInterval: 1, splitLine: { lineStyle: { color: '#d4dce6' } } },
        series: [{
          type: 'line', name: '采集速度', data: samples.map(p => p.speed),
          showAllSymbol: true, symbol: 'circle', symbolSize: 8,
          lineStyle: { width: 3 }, itemStyle: { color: '#2167aa' },
        }],
      });
    } else {
      const origin = detail.forecast.length ? new Date(detail.forecast[0].target_at).getTime() - 300000 : new Date(detail.reference_at).getTime();
      const history = detail.history.map(p => [new Date(p.at).getTime(), p.speed]);
      const forecast = detail.forecast.map(p => [new Date(p.target_at).getTime(), p.speed]);
      chart.setOption({
        grid: { left: 49, right: 25, top: 35, bottom: 30 },
        tooltip: { trigger: 'axis', valueFormatter: (v: unknown) => v == null ? '缺失' : `${v} km/h` },
        xAxis: { type: 'time', min: history[0]?.[0], max: forecast.length ? origin + 1800000 : origin,
          axisLabel: { formatter: (value: number) => new Date(value).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false }) } },
        yAxis: { type: 'value', scale: true, minInterval: 0.01, name: 'km/h', splitLine: { lineStyle: { color: '#edf1f6' } } },
        series: [
          { name: '采集速度', type: 'line', data: history, connectNulls: false, symbol: 'circle', symbolSize: 6, lineStyle: { color: '#3478ae' }, itemStyle: { color: '#3478ae' } },
          { name: '模型预测', type: 'line', data: forecast, connectNulls: false, symbolSize: 6, lineStyle: { color: '#3478ee', type: 'dashed' }, itemStyle: { color: '#3478ee' },
            markLine: forecast.length ? { symbol: 'none', label: { show: false }, data: [{ xAxis: origin + step * 60000 }] } : undefined },
        ],
      });
    }
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(element.current);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [detail, step]);
  return <div className="connected-plot" ref={element} role="img" aria-label={detail.forecast.length ? '采集速度与六步预测' : '采集速度变化'} />;
}


type PlotProps = { detail: Detail; step: Step; onSelect: (step: Step) => void };

function ForecastCurve({ detail, step, onSelect }: PlotProps) {
  const points = detail.forecast;
  const values = points.map(p => p.speed);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = +(high - low).toFixed(2);
  if (span === 0) return <div className="forecast-steady">
    <span>30 分钟预测预计持平</span>
    <strong>{low.toFixed(2)} <small>km/h</small></strong>
    <span>六个时点的预测速度一致</span>
  </div>;

  // Keep the six timestamps equally spaced. The minimum tick matches API precision.
  const tick = Math.ceil(span * 100 / 4) / 100;
  const min = Math.max(0, Math.round(((low + high) / 2 - 2.5 * tick) * 100) / 100);
  const range = 5 * tick;
  const x = (i: number) => 100 * i / (points.length - 1);
  const y = (speed: number) => 100 * (1 - (speed - min) / range);
  const coords = values.map((v, i) => x(i) + ',' + y(v)).join(' ');
  return <>
    <div className="forecast-scale">局部放大 · 速度差 {span.toFixed(2)} km/h</div>
    <div className="forecast-curve" role="group" aria-label="未来六步预测速度，局部放大，单位千米每小时">
      {Array.from({length: 6}, (_, i) => <div className="forecast-grid" key={i} style={{bottom: i * 20 + '%'}}>
        <span>{(min + i * tick).toFixed(2)}</span>
      </div>)}
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="forecast-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#4389fa" stopOpacity=".21"/>
          <stop offset="100%" stopColor="#4389fa" stopOpacity=".015"/>
        </linearGradient></defs>
        <polygon points={'0,100 ' + coords + ' 100,100'} fill="url(#forecast-fill)" />
        <polyline points={coords} stroke="#2f73e6" strokeWidth="2.5" vectorEffect="non-scaling-stroke" strokeLinejoin="round" fill="none"/>
      </svg>
      {points.map((p,i) => <button key={p.minutes} type="button" aria-pressed={step === p.minutes}
        aria-label={p.minutes + '分钟后预测速度 ' + p.speed.toFixed(2) + ' km/h'}
        className="forecast-node" onClick={() => onSelect(p.minutes)} style={{left: x(i) + '%'}}>
        <span style={{top: y(p.speed) + '%'}}><b>{p.speed.toFixed(2)}</b></span>
        <time>{displayClock(p.target_at)}</time>
      </button>)}
    </div>
  </>;
}

function displayClock(at: string) {
  return new Date(at).toLocaleTimeString('zh-CN', {timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
}

export default function ConnectedPlot(props: PlotProps) {
  const [overview, setOverview] = useState(false);
  const hasForecast = props.detail.forecast.length > 0;
  const samples = props.detail.recent_observations;
  if (samples && samples.length < 2) return null;
  let title = '采集速度';
  if (hasForecast) title = overview ? '采集与预测' : '30 分钟预测';
  else if (samples) title = `最近 ${samples.length} 次采集`;
  return <section className="forecast-panel" aria-label="速度趋势">
    <div className="forecast-title"><strong>{title}</strong>
      {hasForecast && <button type="button" onClick={() => setOverview(!overview)}>{overview ? '放大预测' : '对照采集'}</button>}
    </div>
    {hasForecast && !overview ? <ForecastCurve {...props}/> : <>
      <Overview detail={props.detail} step={props.step}/>
      <p className="connected-note">
        {samples ? '各点按采集顺序等距排列，实际时间间隔不同。' : '实线为采集速度，缺失时段留空。'}
        {hasForecast && '虚线为模型预测。'}
      </p>
    </>}
  </section>;
}
