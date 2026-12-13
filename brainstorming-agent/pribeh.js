export default function ({parentElement: root, data}) {
  const box=root.querySelector(".book"), page=root.querySelector(".page");
  const get=id=>root.querySelector("#"+id), pick=get("chapter"), slides=data.slides;
  let index=0, timer;
  pick.replaceChildren();
  slides.forEach((s,i)=>pick.add(new Option((i+1)+" / "+slides.length+"  ·  "+s.title, i)));
  function stop() {
    clearTimeout(timer);
    timer=null;
    get("auto").textContent="Přehrát";
  }
  function display(to) {
    index=Math.max(0,Math.min(slides.length-1,to));
    const s=slides[index], image=new Image();
    image.alt=s.title+". "+s.description;
    image.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(s.svg);
    page.replaceChildren(image);
    get("reading").textContent=s.description;
    get("back").disabled=index===0;
    get("next").disabled=index===slides.length-1;
    pick.value=String(index);
  }
  function go(to) {stop();display(to);}
  function play() {
    if(timer) { stop();return; }
    if(index===slides.length-1) display(0);
    get("auto").textContent="Pozastavit";
    function schedule() {
      if(index===slides.length-1) {stop();return;}
      const time=Math.max(5500,slides[index].description.split(/\s+/).length*390);
      timer=setTimeout(()=>{display(index+1);schedule();},time);
    }
    schedule();
  }
  get("back").onclick=()=>go(index-1);
  get("next").onclick=()=>go(index+1);
  get("auto").onclick=play;
  get("auto").disabled=slides.length<2;
  pick.onchange=()=>go(Number(pick.value));
  function fullLabel() {
    get("full").textContent=box.matches(":fullscreen,[popover]")?"Zmenšit":"Celá obrazovka";
  }
  box.onfullscreenchange=fullLabel;
  get("full").onclick=async()=>{
    if(box.hasAttribute("popover")) {box.hidePopover();box.removeAttribute("popover");}
    else if(box.matches(":fullscreen")) await document.exitFullscreen();
    else {
      try { await box.requestFullscreen(); }
      catch { box.setAttribute("popover","manual");box.showPopover(); }
    }
    fullLabel();
  };
  box.onkeydown=e=>{
    if(e.key==="Escape" && box.hasAttribute("popover")) get("full").click();
    if(e.target===pick) return;
    if(["ArrowLeft","ArrowRight"].includes(e.key)) {e.preventDefault();go(index+(e.key==="ArrowLeft"?-1:1));}
    if(e.code==="Space" && e.target===box) {e.preventDefault();play();}
  };
  go(0);
  return stop;
}
