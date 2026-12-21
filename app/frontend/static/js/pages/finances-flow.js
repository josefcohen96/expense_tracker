// כספים בדפדוף (/finances/flow): sideways changes the page, up and down changes the month on every page.
{
const $=i=>document.getElementById(i),sum=a=>a.reduce((s,x)=>s+x,0),clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const nis=v=>'₪'+Math.round(v).toLocaleString('en-US'),N=v=>`<span class="n">${nis(v)}</span>`;
const calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
const PAGE_DATA=JSON.parse($('flow-data').textContent);
const cut=(t,n)=>t.length>n?t.slice(0,n-1).trimEnd()+'…':t;
const esc=t=>String(t).replace(/[&<>"']/g,c=>`&#${c.charCodeAt(0)};`);
let GOAL=PAGE_DATA.goal;
const MONTHS=PAGE_DATA.months,LAST=MONTHS.length-1,MON=MONTHS.map(x=>x.label),TOT=MONTHS.map(x=>x.total);
const CATS=PAGE_DATA.categories.map(x=>({c:x.name,e:x.emoji,bg:x.color,v:x.values,top:x.top}));
const PEOPLE=PAGE_DATA.people,SHARE=TOT.map((t,i)=>t?PEOPLE[0].values[i]/t:.5);
const SOON=PAGE_DATA.upcoming,DUE=PAGE_DATA.due_this_month;
// Everything is drawn from one number: m, the month, as a fraction while the finger moves.
// After an expense is added here the page reloads: back to the same place, and the water rises by what was added.
const BACK=(()=>{try{const b=JSON.parse(sessionStorage.getItem('flow_back'));sessionStorage.removeItem('flow_back');return b&&Date.now()-b.t<20000?b:null}catch{return null}})();
const backTo=BACK?MONTHS.findIndex(x=>x.key===BACK.month):-1;let lag=BACK?BACK.total-TOT[LAST]:0;
let m=backTo<0?PAGE_DATA.start:backTo,goalM=m,v=0,drag=false,at=0,drawn=null,energy=0,extra=0;
const mix=a=>{const x=clamp(m,0,LAST),i=Math.max(0,Math.min(LAST-1,Math.floor(x))),f=x-i;return f?a[i]*(1-f)+a[i+1]*f:a[i]};
const near=()=>clamp(Math.round(m),0,LAST);

// 1. water against the goal
const p1=$('p1'),s1=$('sea1');let over=false,level=0,W1=0,H1=0,phase=0;
const spentNow=()=>mix(TOT)+(extra+lag)*clamp(m-(LAST-1),0,1);
// A rough daily figure from the goal: what is left after the known charges, over the days left. Past months: the average.
const LEN=i=>MONTHS[i].days,DAYS_LEFT=LEN(LAST)-PAGE_DATA.today+1,ten=x=>N(Math.round(x/10)*10);
const perDay=(sp,i)=>{if(i<LAST)return `בערך ${ten(sp/LEN(i))} ליום. היעד הוא בערך ${ten(GOAL/LEN(i))}`;
 const left=GOAL-sp-DUE;return left>0?`בערך ${ten(left/DAYS_LEFT)} ליום עד סוף החודש${DUE?`, אחרי ${N(DUE)} של חיובים קבועים`:''}`:DUE?`עם עוד ${N(DUE)} של חיובים קבועים, החודש ייגמר ${N(-left)} מעל היעד`:'לא נשאר מה להוציא החודש'};
const draw1=()=>{const sp=spentNow(),d=GOAL-sp,i=near();
 const html=`<h2>${MON[i]}</h2><b class="big">${nis(Math.abs(d))}</b><h2>${d>=0?'נשארו עד היעד':'מעל היעד'}</h2><p class="per">${perDay(sp,i)}</p>`;
 for(const e of p1.querySelectorAll('[data-t]'))e.innerHTML=html;
 const hot=clamp((sp-GOAL*.93)/(GOAL*.09),0,1),c=(a,b)=>`rgb(${a.map((x,k)=>Math.round(x+(b[k]-x)*hot))})`;
 s1.style.setProperty('--w1',c([20,120,255],[232,40,32]));s1.style.setProperty('--w2',c([0,72,205],[150,8,24]));
 level=Math.min(1.5,sp/GOAL);const was=over;over=d<0;
 if(over&&!was&&at===0&&ready){energy=60;if(!calm){$('app').classList.remove('shake');void $('app').offsetWidth;$('app').classList.add('shake')}}
 $('try').classList.toggle('off',i!==LAST);$('extraOut').textContent=nis(extra)};
const wave=()=>{const y0=H1*(1-.55*level),A=calm?0:7+energy,p=[];
 for(let k=0;k<=24;k++){const x=W1*k/24;p.push(`${x.toFixed(1)}px ${(y0+Math.sin(x*.017+phase)*A*.62+Math.sin(x*.031-phase*1.4)*A*.38+(x/W1-.5)*clamp(v*260,-90,90)).toFixed(1)}px`)}
 s1.style.clipPath=`polygon(${p.join(',')},${W1}px ${H1}px,0px ${H1}px)`};
$('extra').oninput=e=>{const x=+e.target.value;energy=Math.min(46,energy+Math.abs(x-extra)/130);extra=x;draw1();if(calm)wave()};
const roG=new ResizeObserver(()=>{W1=p1.clientWidth;H1=p1.clientHeight;for(const l of p1.querySelectorAll('[data-l]')){l.style.top=H1*.45+'px'}wave()});

const drawGoal=()=>{for(const l of p1.querySelectorAll('[data-l]'))l.innerHTML=`<button type="button"${s1.contains(l)?' tabindex="-1"':''} aria-label="שינוי היעד, ${nis(GOAL)}">היעד ${N(GOAL)}</button>`};
// tapping the line's label changes the goal
const box1=$('goalBox'),field=$('goalInput');
p1.addEventListener('click',e=>{if(!e.target.closest('.line button')||moved)return;field.value=GOAL;$('goalError').textContent='';box1.showModal();field.select()});
$('goalCancel').onclick=()=>box1.close();
box1.querySelector('form').onsubmit=async e=>{e.preventDefault();const g=Math.round(+field.value),[lo,hi]=PAGE_DATA.goal_range;
 if(!(g>=lo&&g<=hi)){$('goalError').textContent=`סכום בין ${nis(lo)} ל־${nis(hi)}`;return}
 try{const res=await fetch('/api/statistics/goal',{method:'PUT',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({goal:g})});if(!res.ok||res.redirected)throw 0;
  GOAL=(await res.json()).goal;extra=0;$('extra').max=Math.round(GOAL/2);$('extra').value=0;box1.close();drawGoal();drawWallet();paint();energy=40;if(calm)wave()}
 catch{$('goalError').textContent='לא נשמר. נסו שוב.'}};

// 2. bubbles that fly with the month
const sea=$('sea');let W=0,H=0,unit=0,sel=[...CATS].sort((a,b)=>b.v[PAGE_DATA.start]-a.v[PAGE_DATA.start])[0]?.c,busy=0;
sea.innerHTML=CATS.map(b=>`<button style="background:${b.bg}" aria-label="${esc(b.c)}"><b>${esc(b.c)}</b><span class="n"></span></button>`).join('');
// a name too long for its bubble shrinks a little, then gives way to the category's emoji
const pen=document.createElement('canvas').getContext('2d');pen.font=`600 100px ${getComputedStyle(document.body).fontFamily}`;
CATS.forEach((b,i)=>{Object.assign(b,{el:sea.children[i],x:0,y:0,vx:0,vy:0,r:0,R:0,w:pen.measureText(b.c).width/100})});
const label=b=>{const want=clamp(b.r*.29,13,25),fit=Math.min(want,b.r*1.86/b.w),short=fit<11&&b.e,t=short?b.e:b.c,el=b.el.firstChild;if(el.textContent!==t)el.textContent=t;b.el.style.fontSize=(short?Math.max(18,want):Math.max(11,fit))+'px'};
const draw2=()=>{const i=near();$('bubTitle').innerHTML=`${MON[i]}, ${N(mix(TOT))}`;
 for(const b of CATS){b.now=mix(b.v);b.R=b.now<40?0:Math.max(27,Math.sqrt(b.now)*unit);b.el.lastChild.textContent=nis(b.now)}
 const b=CATS.find(x=>x.c===sel);if(!b){$('sheet').innerHTML='<p class="soft">עוד לא נרשמו הוצאות</p>';return}const t=b.v[i];
 for(const x of CATS){x.el.setAttribute('aria-pressed',x===b);x.el.disabled=!x.R}
 $('sheet').innerHTML=`<h3><span>${esc(b.c)}</span>${N(t)}</h3>`+(t?b.top[i].map(([n,a])=>`<p><span>${esc(n)}</span><span class="soft">${N(a)}</span></p>`).join(''):`<p class="soft">ב${MON[i]} לא היו הוצאות כאן</p>`)};
const step2=()=>{for(const b of CATS){b.r+=(b.R-b.r)*.2;b.vx+=(W/2-b.x)*.006;b.vy+=(H/2-b.y)*.006-v*5*(1+20/(b.r+20));b.vx*=.9;b.vy*=.9;b.x+=b.vx;b.y+=b.vy}
 for(let k=0;k<5;k++){for(let i=0;i<CATS.length;i++)for(let j=i+1;j<CATS.length;j++){const p=CATS[i],q=CATS[j];if(p.r<2||q.r<2)continue;const dx=q.x-p.x,dy=q.y-p.y,d=Math.hypot(dx,dy)||1,o=p.r+q.r+5-d;
  if(o>0){const f=q.r/(p.r+q.r),ux=dx/d*o,uy=dy/d*o;p.x-=ux*f;p.y-=uy*f;q.x+=ux*(1-f);q.y+=uy*(1-f)}}
  for(const b of CATS){b.x=clamp(b.x,b.r+2,Math.max(b.r+2,W-b.r-2));b.y=clamp(b.y,b.r+2,Math.max(b.r+2,H-b.r-2))}}
 const sq=clamp(Math.abs(v)*1.6,0,.28);
 for(const b of CATS){const st=b.el.style;st.width=st.height=b.r*2+'px';st.visibility=b.r<8?'hidden':'visible';label(b);st.transform=`translate(${b.x-b.r}px,${b.y-b.r}px) scale(${1-sq*.5},${1+sq})`;b.el.lastChild.hidden=b.r<36}};
sea.onclick=e=>{const b=e.target.closest('button');if(!b||moved)return;const c=CATS[[...sea.children].indexOf(b)];sel=c.c;draw2();busy=200;
 if(calm){settle();return}c.r*=.55;for(const o of CATS)if(o!==c){const dx=o.x-c.x,dy=o.y-c.y,d=Math.hypot(dx,dy)||1;o.vx+=dx/d*26;o.vy+=dy/d*26}};
const settle=()=>{for(let i=0;i<260;i++)step2()};
const burst=()=>{busy=240;if(!calm)CATS.forEach((b,i)=>{b.r=0;b.x=W/2+Math.cos(i*2.4)*30;b.y=H/2+Math.sin(i*2.4)*30;b.vx=Math.cos(i*2.4)*14;b.vy=Math.sin(i*2.4)*14})};
const roB=new ResizeObserver(()=>{const w=sea.clientWidth,h=sea.clientHeight;if(!w||!h)return;const first=!W;W=w;H=h;const big=Math.max(1,...MON.map((_,i)=>sum(CATS.map(c=>c.v[i]?Math.max(c.v[i],500):0))));
 unit=Math.min(Math.sqrt(W*H*.6/Math.PI/big),(Math.min(W,H)/2-6)/Math.sqrt(Math.max(1,...CATS.flatMap(c=>c.v))));draw2();if(first)CATS.forEach((b,i)=>{b.x=W/2+Math.cos(i*2.4)*(30+i*16);b.y=H/2+Math.sin(i*2.4)*(30+i*16)});settle()});

// 3. the stretchy split
const duo=$('duo'),who=duo.querySelectorAll('div');let bend=0;
const draw3=()=>{const t=mix(TOT),s=mix(SHARE);[[PEOPLE[0].name,s],[PEOPLE[1]?.name||'',1-s]].forEach(([n,x],k)=>{const c=who[k].children;c[0].textContent=n;c[1].textContent=nis(t*x);c[2].textContent=t<1?'אין תשלומים ב'+MON[near()]:Math.round(k?100-Math.round(s*100):s*100)+'% מהתשלומים ב'+MON[near()]})};
const goo=()=>{const w=duo.clientWidth,h=duo.clientHeight,y=clamp(h*mix(SHARE),h*.27,h-244);bend+=(clamp(-v*1500,-170,170)-bend)*.25;
 $('goo').setAttribute('d',`M0 ${y}C${w*.3} ${y} ${w*.3} ${y+bend} ${w*.5} ${y+bend}S${w*.7} ${y} ${w} ${y}V${h}H0Z`);
 who[0].style.transform=`translateY(${(y+44)/2-75+bend*.2}px)`;who[1].style.transform=`translateY(${(y+h-84)/2-75+bend*.2}px)`};

// 4. the drum
const drum=$('drum');drum.innerHTML=MON.map((n,i)=>`<button tabindex="-1"><span>${n}</span><b class="big">${nis(TOT[i])}</b></button>`).join('');
drum.onclick=e=>{const b=e.target.closest('button');if(b&&!moved)go([...drum.children].indexOf(b))};
const draw4=()=>{[...drum.children].forEach((el,i)=>{const o=i-m,a=Math.abs(o);el.style.visibility=a>2.6?'hidden':'visible';el.style.opacity=clamp(1-a*.5,0,1);el.style.zIndex=20-Math.round(a*4);
  el.style.transform=calm?`translateY(${o*150}px) scale(${1-Math.min(a,2)*.2})`:`translateZ(-270px) rotateX(${-o*34}deg) translateZ(270px)`});
 const i=near(),d=mix(TOT)-GOAL,h=clamp(d/3500,-1,1),L=[10,91,216],M=[176,74,0],R=[204,24,24],a=h<0?M:M,b=h<0?L:R,f=Math.min(1,Math.abs(h)*(h<0?1.6:1));
 $('p4').style.background=`rgb(${a.map((x,k)=>Math.round(x+(b[k]-x)*f))})`;const e=TOT[i]-GOAL;
 $('why').innerHTML=`${N(Math.abs(e))} ${e>0?'מעל היעד':i===LAST?'נשארו עד היעד':'מתחת ליעד'}${MONTHS[i].biggest?`<br>הכי גדולה: ${esc(cut(MONTHS[i].biggest.name,15))}, ${N(MONTHS[i].biggest.amount)}`:''}`};

// 5. upcoming cards; here up and down flips cards
const box=$('cards');let card=-1;$('walTitle').textContent=`עד סוף ${MON[LAST]} יירדו עוד`;$('walBig').textContent=nis(DUE);
const drawWallet=()=>{$('walNote').innerHTML=`ואז ${MON[LAST]} יעמוד על ${N(TOT[LAST]+DUE)} מתוך ${N(GOAL)}`};
box.innerHTML=SOON.map(s=>`<button style="background:${s.bg};color:${s.ink}"><div><span>${esc(s.name)}</span><span class="n">${s.income?'+':''}${nis(s.amount)}</span></div><div><em>${esc(s.income?'הכנסה קבועה':s.category)} · ${s.every}</em><em>${s.date}</em></div></button>`).join('');
// Few cards share the height, as a wallet does; many keep a readable edge each and the stack slides to the open one.
const lay=()=>{const h=box.clientHeight,n=SOON.length,fit=n<2?62:card<0?(h-100)/(n-1):card===n-1?(h-200)/(n-1):(h-262)/Math.max(1,n-2),gap=clamp(fit,50,62),
 top=i=>i*gap+(card>=0&&i>card?204-gap:0),end=top(n-1)+(card===n-1?200:58),slide=card<0?0:clamp(top(card)-gap,0,Math.max(0,end-h));
 [...box.children].forEach((c,i)=>{c.setAttribute('aria-expanded',i===card);c.style.transform=`translateY(${top(i)-slide}px)`})};
box.onclick=e=>{const b=e.target.closest('button');if(!b||moved)return;const i=[...box.children].indexOf(b);card=card===i?-1:i;lay()};

// months: rail, drag, wheel, keys
const rail=$('rail'),hud=$('hud'),tk=$('ticks');tk.innerHTML=MON.map(()=>'<i></i>').join('');let hudO=0;
const drawRail=()=>{const i=near();[...tk.children].forEach((t,k)=>{const a=clamp(1-Math.abs(k-m)/2.2,0,1);t.style.transform=`scaleX(${.55+a*.75})`;t.style.opacity=.35+a*.65;t.style.background=TOT[k]>GOAL?'#e8281f':''});
 hud.textContent=MON[i];rail.setAttribute('aria-valuenow',i+1);rail.setAttribute('aria-valuetext',`${MON[i]}, ${nis(TOT[i])}`)};
const draws=[draw1,draw2,draw3,draw4];
const paint=()=>{draws.forEach(f=>f());drawRail()};
const go=i=>{goalM=clamp(i,0,LAST);if(calm){m=goalM;paint();wave();goo();settle()}};
const P=$('pages'),list=[...P.querySelectorAll('.page')],names=list.map(p=>p.getAttribute('aria-label'));
let moved=false,pt=null,ready=false;
const start=(e,y,abs)=>{pt={x:e.clientX,y,m0:m,lock:abs?'y':null,abs,c0:card,id:e.pointerId,last:m}};
P.addEventListener('pointerdown',e=>{moved=false;if(!e.target.closest('input'))start(e,e.clientY,false)});
rail.addEventListener('pointerdown',e=>{rail.setPointerCapture(e.pointerId);start(e,e.clientY,true);toRail(e)});
const toRail=e=>{const r=tk.getBoundingClientRect(),x=clamp((e.clientY-r.top-10)/(r.height-20),0,1)*LAST;drag=true;v=clamp(x-m,-.4,.4);m=x;if(calm)go(Math.round(x))};
addEventListener('pointermove',e=>{if(!pt||e.pointerId!==pt.id)return;if(pt.abs){toRail(e);return}
 const dx=e.clientX-pt.x,dy=e.clientY-pt.y;if(!pt.lock){if(Math.hypot(dx,dy)<9)return;pt.lock=Math.abs(dy)>Math.abs(dx)?'y':'x';pt.y=e.clientY}
 if(pt.lock!=='y')return;moved=true;const mv=e.clientY-pt.y;
 if(at===4){const c=clamp(pt.c0-Math.round(mv/70),-1,SOON.length-1);if(c!==card){card=c;lay()}return}
 let x=pt.m0-mv/(P.clientHeight*.2);if(x<0)x*=.3;if(x>LAST)x=LAST+(x-LAST)*.3;if(calm){go(Math.round(x));return}drag=true;const s=clamp(x-m,-.5,.5);v=v*.5+s*.5;m=x;energy=Math.min(55,energy+Math.abs(s)*26)});
const end=e=>{if(!pt||e.pointerId!==pt.id)return;if(drag){drag=false;goalM=clamp(Math.round(m+(pt.abs?0:v*5)),0,LAST)}pt=null};
addEventListener('pointerup',end);addEventListener('pointercancel',end);
P.addEventListener('touchmove',e=>{if(pt&&pt.lock==='y'&&e.cancelable)e.preventDefault()},{passive:false});
let wheelAt=0;P.addEventListener('wheel',e=>{if(Math.abs(e.deltaY)<=Math.abs(e.deltaX))return;e.preventDefault();const t=performance.now();if(t-wheelAt<170||Math.abs(e.deltaY)<4)return;wheelAt=t;const s=Math.sign(e.deltaY);
 if(at===4){card=clamp(card+s,-1,SOON.length-1);lay()}else go(goalM+s)},{passive:false});

// pages
$('dots').innerHTML=names.map(()=>'<i></i>').join('');
const show=i=>{at=i;$('name').textContent=names[i];[...$('dots').children].forEach((d,j)=>d.classList.toggle('on',j===i));$('prev').disabled=!i;$('next').disabled=i===names.length-1;rail.classList.toggle('off',i===4||!LAST);if(i===1)burst();if(i===0)energy=30};
const to=i=>list[clamp(i,0,names.length-1)].scrollIntoView({behavior:calm?'auto':'smooth',inline:'start',block:'nearest'});
P.addEventListener('scroll',()=>{const i=Math.round(Math.abs(P.scrollLeft)/P.clientWidth);if(i!==at)show(i)});
$('prev').onclick=()=>to(at-1);$('next').onclick=()=>to(at+1);
addEventListener('keydown',e=>{if(e.target.matches('input')||!$('quick-add').hidden||$('goalBox').open)return;const k={ArrowLeft:()=>to(at+1),ArrowRight:()=>to(at-1),ArrowUp:()=>go(goalM-1),ArrowDown:()=>go(goalM+1)}[e.key];if(k){e.preventDefault();k()}});

const tick=()=>{
 if(!drag){v+=(goalM-m)*.075;v*=.76;m+=v;if(Math.abs(goalM-m)<.0008&&Math.abs(v)<.0008){m=goalM;v=0}energy=Math.min(55,energy+Math.abs(v)*9)}else v*=.86;
 if(lag){lag=Math.abs(lag)<1?0:lag*.95;energy=Math.max(energy,lag?18:0);draw1()}
 energy*=.955;phase+=.045+Math.min(.1,energy*.002);
 if(m!==drawn){drawn=m;busy=160;paint()}
 const pos=Math.abs(P.scrollLeft)/P.clientWidth;
 if(pos<1)wave();if(pos>0&&pos<2&&busy>0){busy--;step2()}if(pos>1&&pos<3)goo();
 hudO+=((drag?1:Math.min(1,Math.abs(v)*14))-hudO)*.2;const y=10+(tk.clientHeight-20)*clamp(m,0,LAST)/(LAST||1);
 hud.style.opacity=hudO;hud.style.transform=`translateY(${y-32}px) scale(${.6+hudO*.4})`;
 requestAnimationFrame(tick)};
document.addEventListener('quick-add:saved',e=>{if(e.detail.kind!=='expense')return;e.preventDefault();
 try{sessionStorage.setItem('flow_back',JSON.stringify({t:Date.now(),page:at,month:MONTHS[near()].key,total:TOT[LAST]}))}catch{}
 setTimeout(()=>location.reload(),calm?0:240)});
if(BACK){if(calm)lag=0;list[clamp(BACK.page,0,names.length-1)].scrollIntoView({inline:'start',block:'nearest'});addEventListener('load',()=>window.AppToast?.('ההוצאה נשמרה'))}
drawGoal();drawWallet();show(BACK?clamp(BACK.page,0,names.length-1):0);paint();roG.observe(p1);roB.observe(sea);const roC=new ResizeObserver(()=>{lay();goo()});roC.observe(box);
ready=true;if(!calm)requestAnimationFrame(tick);
}
