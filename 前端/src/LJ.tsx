import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import './lj.css';

export default function Alfred({open, busy, toggle, children}: {open:boolean; busy:boolean; toggle:()=>void; children:ReactNode}) {
  const [size,setSize]=useState(()=>({w:window.innerWidth,h:window.innerHeight}));
  const [position,setPosition]=useState<{x:number;y:number}|null>(null);
  const drag=useRef<{id:number;x:number;y:number;left:number;top:number}|null>(null);
  const moved=useRef(false);
  useEffect(()=>{
    const resize=()=>setSize({w:window.innerWidth,h:window.innerHeight});
    window.addEventListener('resize',resize);
    return ()=>window.removeEventListener('resize',resize);
  },[]);
  const clamp=(n:number,max:number)=>Math.max(8,Math.min(n,max-8));
  const x=clamp(position?.x ?? (size.w-88)/2,size.w-88);
  const y=clamp(position?.y ?? size.h*.21,size.h-98);
  const width=Math.min(490,size.w-24);
  const below=size.h-y-118;
  const above=y-20;
  const up=below<Math.min(380,size.h*.45) && above>below;
  const height=Math.min(600,Math.max(195,up?above:below),size.h-24);
  const panelLeft=clamp(x+44-width/2,size.w-width);
  const panelTop=clamp(up ? y-height-8 : y+106,size.h-height);

  const icon=useRef<SVGSVGElement>(null);
  const eyes=useRef<SVGGElement>(null);
  const id=useId().replace(/:/g,'');
  useEffect(()=>{
    let frame=0;
    const look=(e:PointerEvent)=>{
      cancelAnimationFrame(frame);
      frame=requestAnimationFrame(()=>{
        if(!icon.current || !eyes.current) return;
        const box=icon.current.getBoundingClientRect();
        const dx=e.clientX-box.left-box.width/2, dy=e.clientY-box.top-box.height*.47;
        const r=Math.hypot(dx,dy)+45;
        eyes.current.setAttribute('transform','translate('+dx*8/r+' '+dy*6/r+')');
      });
    };
    const center=()=>{cancelAnimationFrame(frame);eyes.current?.removeAttribute('transform');};
    window.addEventListener('pointermove',look,{passive:true});
    window.addEventListener('blur',center);
    document.documentElement.addEventListener('pointerleave',center);
    return ()=>{center();window.removeEventListener('pointermove',look);window.removeEventListener('blur',center);document.documentElement.removeEventListener('pointerleave',center);};
  },[]);
  return <>
    <button type="button" className="lj-toggle" aria-expanded={open} aria-controls="alfred-dialog"
      style={{left:x,top:y}} aria-label={open?'收起 Alfred 对话':'打开 Alfred 对话'}
      title="点击聊天，拖动移动 Alfred"
      onPointerDown={e=>{
        if(!e.isPrimary || e.button!==0)return;
        e.currentTarget.setPointerCapture(e.pointerId);
        moved.current=false;
        drag.current={id:e.pointerId,x:e.clientX,y:e.clientY,left:x,top:y};
      }}
      onPointerMove={e=>{
        const d=drag.current;
        if(!d || d.id!==e.pointerId)return;
        const dx=e.clientX-d.x,dy=e.clientY-d.y;
        if(!moved.current && Math.hypot(dx,dy)<5)return;
        moved.current=true;
        setPosition({x:clamp(d.left+dx,size.w-88),y:clamp(d.top+dy,size.h-98)});
      }}
      onLostPointerCapture={()=>{drag.current=null;}}
      onClick={e=>{if(!moved.current || e.detail===0)toggle();moved.current=false;}}>
    <svg ref={icon} viewBox="0 0 96 96" aria-hidden="true">
      <defs>
        <radialGradient id={id+'w'} cx="41%" cy="32%" r="68%">
          <stop stopColor="white"/><stop offset=".67" stopColor="#f6f7ff"/><stop offset=".88" stopColor="#e1e6f4"/><stop offset="1" stopColor="#b5bfd8"/>
        </radialGradient>
        <radialGradient id={id+'h'} cx="42%" cy="35%" r="60%">
          <stop stopColor="white"/><stop offset="1" stopColor="white" stopOpacity="0"/>
        </radialGradient>
        <linearGradient id={id+'b'} x2=".3" y2="1"><stop stopColor="#434652"/><stop offset="1" stopColor="#10121a"/></linearGradient>
      </defs>
      <ellipse className="lj-shadow" cx="48" cy="89" rx="21" ry="3" fill="#647398" opacity=".23"/>
      <g className={busy?'lj-cloud busy':'lj-cloud'}>
        <path d="M22 25C23 8 40 1 53 12C69 6 84 20 81 35C94 45 91 64 77 70C75 84 57 88 47 81C35 89 18 81 17 69C5 63 4 51 10 43C6 34 13 26 22 25Z" fill={'url(#'+id+'w)'} stroke="#cdd6eb" strokeWidth="1.2"/>
        {[[37,21,12],[65,26,13],[22,40,11],[74,50,13],[27,60,12]].map(([x,y,r])=><circle key={x} cx={x} cy={y} r={r} fill={'url(#'+id+'h)'}/>)}
        <g ref={eyes}><g className="lj-blink">
          {[40,56].map(x=><g key={x}><ellipse cx={x} cy="44" rx="4" ry="5.6" fill="#171923"/><circle cx={x-1} cy="42" r="1.2" fill="white" opacity=".85"/></g>)}
        </g></g>
        <g fill={'url(#'+id+'b)'}>
          <path d="M48 77L31 70Q26 77 31 85L48 80L65 85Q70 77 65 70Z"/>
          <rect x="43.5" y="73" rx="3" width="9" height="10"/>
        </g>
      </g>
    </svg>
    <span>Alfred <ChevronDown size={13}/></span>
  </button>
  <div className="alfred-window" hidden={!open} style={{left:panelLeft,top:panelTop,width,height}}>
    {children}
  </div>
  </>;
}
