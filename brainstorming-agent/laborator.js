export default function ({parentElement: root, data}) {
  const $ = id => root.querySelector("#" + id);
  const lab = root.querySelector(".lab"), body = $("body"), frames = data.frames;
  const colors = {potvrzeno:"#68e7bc", navrh:"#a7b5ff", otevrene:"#ffc270",
                  nahrazeno:"#afbdd4", preskoceno:"#afbdd4", odmitnuto:"#ff9a98"};
  const previous = lab.session;
  const same = previous?.source === data.source && previous.start === data.start;
  const session = lab.session = {source:data.source, start:data.start,
    view:same ? previous.view : data.view, selected:same ? previous.selected : null};
  const end = frames.length - 1;
  let index = data.start ?? end, timer;
  const svgNS = "http://www.w3.org/2000/svg";
  // Cizí text jde výhradně do textContent. Atributy SVG vznikají z čísel a interních barev.
  function add(parent, tag, text, attrs = {}) {
    const node = tag === "svg" || parent.namespaceURI === svgNS
      ? document.createElementNS(svgNS, tag) : document.createElement(tag);
    if (text != null) node.textContent = text;
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
    parent.append(node);
    return node;
  }
  const box = (p, cls) => add(p, "div", null, {class:cls});
  function button(parent, text, name, click) {
    const b = add(parent, "button", text, {title:name,"aria-label":name});
    b.onclick = click;
    return b;
  }
  function dot(parent, label, color) {
    add(parent,"span",label).style.setProperty("--ink",color);
  }
  function circle(parent,x,y,r,fill,stroke="none",attrs={}) {
    return add(parent,"circle",null,{cx:x,cy:y,r,fill,stroke,...attrs});
  }
  function text(parent,x,y,value,fill,cls="") {
    return add(parent,"text",value,{x,y,fill,class:cls,"text-anchor":"middle"});
  }
  function polar(i,count,radius,offset=-Math.PI/2) {
    const angle = offset + 2*Math.PI*i/count;
    return [Math.cos(angle)*radius,Math.sin(angle)*radius];
  }
  function caption(value) {
    const s=value.trim().replace(/\s+/g," ");
    if(s.length<=20) return [s];
    const split=s.lastIndexOf(" ",20);
    const at=split>7?split:20, rest=s.slice(at).trimStart();
    return [s.slice(0,at),rest.length>20?rest.slice(0,19).trimEnd()+"…":rest];
  }

  function network(frame, animate) {
    if (!frame.state?.nodes.length) {
      add(box(body,"pane"),"p",frame.state ? "V tomto okamžiku ještě nejsou žádné body." : frame.note);
      return;
    }
    const split=box(body,"split"), space=box(split,"space"), legend=box(space,"legend");
    for (const [name,color] of [["Potvrzeno",colors.potvrzeno],["Návrh",colors.navrh],
                                 ["Otázka",colors.otevrene],["Historie",colors.nahrazeno]]) dot(legend,name,color);
    const svg=add(space,"svg",null,{class:"graph",role:"group","aria-label":"Síť bodů záměru"});
    const tools=box(space,"tools"), aside=add(split,"aside");
    const nodes=frame.state.nodes, byId=new Map(nodes.map(n=>[n.id,n]));
    const main=nodes.find(n=>n.category==="zamer" && n.status==="potvrzeno");
    const satellites=nodes.filter(n=>n!==main);
    const old=new Map((frames[index-1]?.state?.nodes || []).map(n=>[n.id,n]));
    const positions=new Map(), layers=[], groups=new Map(), stretch=1.74;
    if (main) positions.set(main.id,[0,0]);
    // V každé vrstvě je víc místa. Pořadí starších bodů zůstává stejné.
    for (let first=0, layer=1; first<satellites.length; layer++) {
      const count=Math.min(6*layer,satellites.length-first), r=layer*178;
      layers.push(r);
      for (let j=0;j<count;j++) {
        const [x,y]=polar(j,count,r,count===2 ? 0 : -Math.PI/2);
        positions.set(satellites[first++].id,[x*stretch,y]);
      }
    }
    const maxR=layers.at(-1)||124;
    const w=2*(stretch*maxR+100), h=2*(maxR+78);
    let scale=1, dx=0, dy=0, drag;
    const layer=add(svg,"g");
    for (const r of layers) add(layer,"ellipse",null,{rx:r*stretch,ry:r,stroke:"#375367",fill:"none","stroke-dasharray":"2 8"});
    for(let i=0;i<60;i++) {
      const [x,y]=polar(i,60,74), [x2,y2]=polar(i,60,i%5?77:82);
      add(layer,"line",null,{x1:x,y1:y,x2,y2,stroke:i%5?"#395669":"#69889d"});
    }
    function wire(a,b,color,related,fresh) {
      const [x,y]=a, [u,v]=b, bend=related ? .19:.075;
      add(layer,"path",null,{d:"M"+x+" "+y+" Q"+((x+u)/2-(v-y)*bend)+" "+((y+v)/2+(u-x)*bend)+" "+u+" "+v,
        stroke:color,fill:"none",opacity:related ? .9:.48,"stroke-width":related?2.7:1.55,
        "stroke-dasharray":related?"6 5":"none",class:animate && fresh?"traceLine":"",
        pathLength:Math.hypot(u-x,v-y)});
    }
    const relations=new Map(nodes.map(n=>[n.id,[]]));
    for (const n of satellites) wire([0,0],positions.get(n.id),colors[n.status],false,!old.has(n.id));
    for (const n of nodes) for(const [id,label,reverse] of n.links) {
      if(!byId.has(id)||id===n.id) continue;
      relations.get(n.id).push([label,byId.get(id)]);
      relations.get(id).push([reverse,n]);
      wire(positions.get(n.id),positions.get(id),"#b9a2ff",true,!old.get(n.id)?.links.some(link=>link[0]===id));
    }
    const halo=add(add(svg,"defs"),"radialGradient",null,{id:"aura"});
    add(halo,"stop",null,{offset:0,"stop-color":"#a4ffe2","stop-opacity":.7});
    add(halo,"stop",null,{offset:1,"stop-color":"#40edc7","stop-opacity":0});
    if(!main) {
      circle(layer,0,0,49,"#152b43","#92acbf",{"stroke-dasharray":"4 6"});
      text(layer,0,-1,"Záměr","#e2eafa");
      text(layer,0,17,"čeká","#acc0d3","sub");
    }
    function select(n) {
      session.selected=n.id;
      for(const [id,g] of groups) {
        g.setAttribute("aria-pressed",id===n.id);
        g.querySelector(".ring").setAttribute("opacity",id===n.id?"1":".28");
      }
      aside.replaceChildren();
      const list=add(aside,"select",null,{"aria-label":"Vybraný bod"});
      nodes.forEach((v,i)=>add(list,"option",v.id+" · "+v.kind,{value:i}));
      list.selectedIndex=nodes.indexOf(n);
      list.onchange=()=>{select(nodes[list.selectedIndex]);aside.querySelector("select").focus({preventScroll:true});};
      const status=add(aside,"div",n.label,{class:"tag"});
      status.style.setProperty("--ink",colors[n.status]);
      add(aside,"h2",n.text);
      if(n.quote) add(aside,"p","„"+n.quote+"“",{class:"quote"});
      for(const [name,target] of relations.get(n.id)) {
        const b=button(aside,name+" "+target.id+" ↗",name+" "+target.id,()=>select(target));
        b.className="link";
      }
      add(aside,"small","Paprsky seskupují body kolem záměru. Přerušované spoje značí odpověď nebo náhradu.");
      const readout=box(aside,"readout row");
      add(readout,"span","Pokrytí záměru");
      add(readout,"strong",frame.state.coverage+" %");
    }
    for (const n of nodes) {
      const [x,y]=positions.get(n.id), center=n===main, color=colors[n.status];
      const retired=["nahrazeno","odmitnuto","preskoceno"].includes(n.status);
      const changed=old.get(n.id)?.status!==n.status;
      const g=add(layer,"g",null,{transform:"translate("+x+","+y+")",tabindex:0,role:"button",
        "aria-label":n.id+" · "+n.label+" · "+n.text,opacity:retired ? .55:1});
      groups.set(n.id,g);
      const inner=add(g,"g",null,{class:animate&&changed?(retired?"faded":"born"):""});
      const r=center?53:22;
      add(inner,"title",n.label+" · "+n.text);
      if(n.status==="potvrzeno") circle(inner,0,0,2*r,"url(#aura)");
      circle(inner,0,0,r+7,"none",color,{class:"ring","stroke-width":2});
      if(animate&&changed) circle(inner,0,0,r+2,"none",color,{class:"pulse"});
      circle(inner,0,0,r,center?"#113d43":"#11273a",color,{"stroke-width":2});
      if(center) {
        text(inner,0,-8,"Záměr",color);
        text(inner,0,14,n.id,"#dafff4","sub");
      } else text(inner,0,5,n.id,color);
      const lines=caption(n.text);
      const top=y<0 && !center;
      lines.forEach((line,i)=>text(inner,0,top?-36-(lines.length-1-i)*18:r+25+i*18,line,"#f0f7ff","caption"));
      g.onclick=()=>select(n);
      g.onkeydown=e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();select(n);}};
    }
    select(byId.get(session.selected)||main||nodes[0]);
    function fit(value,reset=false) {
      if(reset) dx=dy=0;
      scale=Math.min(12,Math.max(.5,value));
      svg.setAttribute("viewBox",[-w/2,-h/2,w,h].join(" "));
      layer.setAttribute("transform","translate("+dx+","+dy+") scale("+scale+")");
      centerButton.textContent=Math.round(100*scale)+" %";
    }
    button(tools,"−","Oddálit",()=>fit(scale/1.3));
    const centerButton=button(tools,"100 %","Vystředit",()=>fit(1,true));
    button(tools,"+","Přiblížit",()=>fit(scale*1.3));
    fit(1);
    svg.onwheel=e=>{e.preventDefault();fit(scale*(e.deltaY>0 ? .88:1.14));};
    svg.onpointerdown=e=>{
      if(e.target.closest('[role="button"]')) return;
      svg.setPointerCapture(e.pointerId);
      drag={x:e.clientX,y:e.clientY,dx,dy};
    };
    svg.onpointermove=e=>{
      if(!drag) return;
      const ratio=1/svg.getScreenCTM().a;
      dx=drag.dx+(e.clientX-drag.x)*ratio;dy=drag.dy+(e.clientY-drag.y)*ratio;fit(scale);
    };
    svg.onlostpointercapture=()=>{drag=null;};
  }

  function trace(frame,animate) {
    const split=box(body,"split"), pane=box(split,"pane"), aside=add(split,"aside");
    const title=box(pane,"row");
    add(title,"h2",frame.title+" · "+frame.action);
    const replay=button(title,"↻ Znovu","Přehrát postup",()=>render(true));
    const rail=box(pane,"rail");
    function event(name,lines,cls="") {
      const row=box(rail,"event "+cls);
      row.style.setProperty("--delay",(animate?(rail.children.length-1)*.34:0)+"s");
      add(row,"h3",name);
      for(const line of lines.filter(Boolean)) add(row,"p",line);
    }
    const review=frame.review;
    if(review) {
      event(frame.user?"Zpráva uživatele":"Bez nové zprávy",[frame.user],"input");
      if(!review.attempts.length) {
        event(frame.action==="Závěrečný přehled"?"Ukončení bez modelu":"Bez záznamu pokusů",review.reasons);
      }
      review.attempts.forEach((a,i)=>{
        const title=i?"Oprava návrhu":data.source.startsWith("Záznam pilotu")?"Uložený návrh":
                    a.simulated?"Simulovaný návrh":"Návrh modelu";
        event(title+" · "+a.proposal,[a.text],"input");
        if(!i && review.violations.length) event("Kontrola změn bodů",review.violations,"alert");
        event(a.verdict,a.reasons,a.issue?"alert":"");
      });
      if(!review.attempts.length && review.violations.length) event("Kontrola změn bodů",review.violations,"alert");
      if(review.final==="Krok nahrazen" && review.attempts.at(-1)?.verdict!==review.final)
        event(review.final,review.reasons,"alert");
      event("Výsledek · "+frame.action,[frame.answer,...(frame.options||[])]);
      if(frame.why) add(pane,"p",frame.why,{class:"note"});
    } else {
      replay.remove();
      event("Stav mimo tah modelu",["Poslední uložené body rozhovoru."],"input");
      add(pane,"p",frame.answer);
    }
    add(aside,"h2","Změny bodů");
    if(frame.note) add(aside,"p",frame.note);
    if(frame.changes?.length===0) add(aside,"p","Od posledního snímku se body nezměnily.");
    for(const [,label,subject] of frame.changes||[]) {
      const item=box(aside,"change");
      add(item,"small",label);
      add(item,"p",subject);
    }
    add(aside,"small","Změny zahrnují i ruční úpravy mezi tahy. Rentgen ukazuje uložené návrhy a výsledky kontrol.");
  }

  function stats(frame) {
    const split=box(body,"split stats"), pane=box(split,"pane"), aside=add(split,"aside");
    const state=frame.state, usage=frame.usage;
    const heading=box(pane,"row");
    add(heading,"h2","Pokrytí záměru");
    if(state) {
      add(heading,"strong",state.coverage+" %",{class:"big"});
      const chart=add(pane,"svg",null,{viewBox:"-210 -146 420 288",class:"radar",role:"img",
        "aria-label":state.areas.map(([name,level])=>name+" – "+({potvrzeno:"potvrzeno",rozpracovano:"rozpracováno",chybi:"chybí"})[level]).join(", ")});
      const ring=(r,i)=>polar(i,state.areas.length,r);
      const poly=(points,fill,stroke,attrs={})=>add(chart,"polygon",null,{points:points.join(" "),stroke,fill,...attrs});
      for(const r of [36,72,108]) poly(state.areas.map((_,i)=>ring(r,i)),"none","#3c526a");
      const levels={potvrzeno:108,rozpracovano:72,chybi:36};
      const coords=state.areas.map(([,level],i)=>ring(levels[level],i));
      state.areas.forEach((_,i)=>{
        const [x2,y2]=ring(108,i);
        add(chart,"line",null,{x2,y2,stroke:"#3c526a"});
      });
      poly(coords,"#65e9c32b",colors.potvrzeno,{"stroke-width":2.5,class:"born"});
      const inks={potvrzeno:colors.potvrzeno,rozpracovano:colors.otevrene,chybi:"#94a7be"};
      state.areas.forEach(([name,level],i)=>{
        const [x,y]=ring(i===1||i===4?164:141,i);
        circle(chart,...coords[i],6,inks[level],"#0b1826",{"stroke-width":2});
        text(chart,x,y+10,name,inks[level]).setAttribute("font-size",14);
      });
      const legend=box(pane,"legend");
      dot(legend,"Potvrzeno",inks.potvrzeno);dot(legend,"Rozpracováno",inks.rozpracovano);dot(legend,"Chybí",inks.chybi);
      add(pane,"small","Každý vrchol ukazuje stav jedné oblasti. Do procent se počítají jen potvrzené oblasti z pěti.");
    } else add(pane,"p",frame.note);
    const history=box(pane,"history");
    add(history,"h3","Vývoj pokrytí");
    const trend=box(history,"trend");
    frames.forEach((f,i)=>{
      const value=f.state ? f.state.coverage+" %" : "—";
      const b=button(trend,value,f.title+" · "+value,()=>go(i));
      if(i===index) b.setAttribute("aria-current","step");
      add(b,"i").style.setProperty("--value",(f.state?.coverage||0)+"%");
      add(b,"span",f.review?f.title:"Teď");
    });
    add(aside,"h2",frame.title);
    const numbers=box(aside,"numbers");
    function metric(name,value) {
      const cell=box(numbers,"metric");
      add(cell,"strong",value??"—",{class:"born"});
      add(cell,"small",name);
    }
    metric("Potvrzené body",state?.confirmed);
    metric("Otevřené otázky",state?.open);
    metric("Nahrazené body",state?.replacements);
    metric("Tahy se zásahem",usage.interventions);
    metric("Volání modelu",usage.count);
    metric("Průměr na tah",usage.average==null?"—":usage.average.toLocaleString("cs-CZ")+" s");
    if(usage.failed) add(aside,"p","Neúspěšná volání v tazích: "+usage.failed);
    add(aside,"small","Součty platí do vybraného snímku. Čas zahrnuje volání včetně oprav v dokončených tazích s modelem. Zásah je tah s porušením pravidel, opravou nebo vynuceným krokem.");
    add(aside,"small","Otázky nezahrnují přeskočené. Náhrady nezapočítávají zodpovězené otázky.");
  }

  function render(animate=true) {
    body.replaceChildren();
    for(const id of ["network","trace","stats"]) $(id).setAttribute("aria-pressed",session.view===id);
    [...$("steps").children].forEach((b,i)=>{
      if(i===index) b.setAttribute("aria-current","step");
      else b.removeAttribute("aria-current");
    });
    const steps=$("steps"), selected=steps.children[index];
    steps.scrollLeft+=selected.getBoundingClientRect().left-steps.getBoundingClientRect().left
                      +(selected.offsetWidth-steps.clientWidth)/2;
    $("previous").disabled=!index;
    $("next").disabled=index===end;
    ({network,trace,stats})[session.view](frames[index],animate);
    body.scrollTop=0;
  }
  function stop() {
    clearTimeout(timer);
    $("play").textContent="▶";
    $("play").setAttribute("aria-label","Přehrát vývoj");
    $("play").title="Přehrát od začátku";
    timer=null;
  }
  function go(i) {
    stop();index=Math.min(end,Math.max(0,i));render();
  }
  function play() {
    if(timer) {stop();return;}
    $("play").textContent="Ⅱ";
    $("play").setAttribute("aria-label","Pozastavit");
    $("play").title="Pozastavit";
    index=0;
    function tick() {
      render();
      if(index===end) stop();
      else timer=setTimeout(()=>{index++;tick();},session.view==="trace"?5500:3200);
    }
    tick();
  }
  $("source").textContent=data.source;
  $("steps").replaceChildren();
  frames.forEach((frame,i)=>{
    const step=button($("steps"),frame.title,frame.title,()=>go(i));
    if(frame.review?.intervention) {
      step.style.setProperty("--ink","var(--sun)");
      step.title+=" · zásah pravidel";
    }
  });
  for(const id of ["network","trace","stats"]) $(id).onclick=()=>{session.view=id;go(index);};
  $("previous").onclick=()=>go(index-1);
  $("next").onclick=()=>go(index+1);
  $("play").onclick=play;
  function labelFull() {
    const full=lab.matches(":fullscreen, [popover]");
    $("full").title=full?"Zmenšit":"Celá obrazovka";
    $("full").setAttribute("aria-label",$("full").title);
  }
  lab.onfullscreenchange=labelFull;
  $("full").onclick=async()=>{
    if(lab.hasAttribute("popover")) {
      lab.hidePopover();lab.removeAttribute("popover");
    } else if(lab.matches(":fullscreen")) await document.exitFullscreen();
    else {
      try {await lab.requestFullscreen();}
      catch {
        if(!lab.showPopover) { $("full").title="Pro celou obrazovku použij F11";return; }
        lab.setAttribute("popover","manual");lab.showPopover();
      }
    }
    labelFull();
  };
  lab.onkeydown=e=>{
    if(e.key==="Escape" && lab.hasAttribute("popover")) $("full").click();
    if(e.target.tagName==="SELECT") return;
    if(["ArrowLeft","ArrowRight"].includes(e.key)) {
      e.preventDefault(); go(index+(e.key==="ArrowLeft"?-1:1));
    }
  };
  const lastState=JSON.stringify(frames[end].state?.nodes);
  stop();labelFull();render(!same || previous.end!==end || previous.lastState!==lastState);
  session.end=end;
  session.lastState=lastState;
  return ()=>clearTimeout(timer);
}
