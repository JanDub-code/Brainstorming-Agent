export default function ({parentElement: root, data}) {
  const find = id => root.querySelector("#" + id);
  const player = root.querySelector(".player");
  const {frames, mode, source} = data;
  const comparing = mode === "BC";
  player.classList.toggle("comparison", comparing);
  const last = frames.length - 1;
  const play = find("play"), seek = find("seek"), delay = find("delay");
  const chat = find("dialogue"), agent = find("agent"), events = find("events");
  agent.hidden = !comparing;
  let index = 0, timer = null;

  // Text z JSON i od modelu vkládáme jen jako textové uzly.
  function card(column, style, title, text) {
    const box = document.createElement("div");
    box.className = "card " + style;
    const label = document.createElement("b");
    label.textContent = title + " ";
    box.append(label, document.createTextNode(text));
    column.append(box);
  }

  function answer(column, f, showUser) {
    if (showUser && f.user) card(column, "", "Uživatel", f.user);
    const options = (f.options || []).map((s, i) => (i + 1) + ". " + s);
    // Při projekci srovnání šetříme místo mezi odstavci dlouhých závěrečných přehledů.
    const text = comparing ? f.answer.replace(/\n{2,}/g, "\n") : f.answer;
    card(column, "answer", f.action, [text, ...options].join("\n"));
    if (f.why) card(column, "", "Proč se agent ptá", f.why);
    if (f.warning) card(column, "check", "Chyba modelu", f.warning);
  }

  function changes(f) {
    if (f.counts && !comparing) {
      const [confirmed, proposals, open] = f.counts;
      card(events, "", "Stav záměru", "Potvrzeno " + confirmed + " · Návrhy " + proposals + " · Otázky " + open);
    }
    for (const [title, reasons] of f.checks || []) card(events, "check", title, reasons.join("\n"));
    if (f.note) card(events, "", "Historie", f.note);
    if (f.changes?.length === 0 && !comparing) card(events, "", "Změny", "Beze změny v bodech.");
    for (const [kind, title, text] of f.changes || []) {
      const prefix = kind === "new" ? "Nové · " : "Změna · ";
      card(events, kind, comparing ? title : prefix + title, text);
    }
  }

  function side(column, label, frame, shared) {
    const heading = document.createElement("div");
    heading.className = "side";
    heading.textContent = label;
    if (frame?.calls !== undefined) {
      const count = document.createElement("small");
      count.textContent = frame.calls + " volání modelu";
      heading.append(count);
    }
    column.append(heading);
    if (frame) answer(column, frame, !shared);
    else card(column, "", "Bez protějšku", "V tomto záznamu odpovídající snímek není.");
  }

  function render() {
    const f = frames[index];
    find("title").textContent = f.title;
    find("position").textContent = (index + 1) + " / " + frames.length;
    find("prev").disabled = index === 0;
    find("next").disabled = index === last;
    seek.value = index + 1;
    chat.replaceChildren();
    agent.replaceChildren();
    events.replaceChildren();
    events.hidden = mode === "B";
    const prompt = find("prompt");
    prompt.hidden = !comparing;
    if (comparing) {
      const shared = f.b && f.c && f.b.user === f.c.user;
      prompt.hidden = !f.b || !f.c || (shared && !f.b.user);
      prompt.textContent = shared ? f.b.user : "Odlišné vstupy · Tahy jsou vedle sebe podle pořadí.";
      side(chat, "B · Chat", f.b, shared);
      side(agent, "C · Stavový agent", f.c, shared);
      events.hidden = !(f.c?.changes?.length || f.c?.checks?.length || f.c?.note);
      if (!events.hidden) {
        const heading = document.createElement("div");
        heading.className = "side";
        heading.textContent = "C · Změny v bodech";
        events.append(heading);
        changes(f.c);
      }
      if (f.c?.counts) {
        const [confirmed, proposals, open] = f.c.counts;
        const stats = document.createElement("small");
        stats.textContent = "Potvrzeno " + confirmed + " · Návrhy " + proposals + " · Otázky " + open;
        (events.hidden ? agent : events).append(stats);
      }
    } else {
      answer(chat, f, true);
      changes(f);
    }
    chat.scrollTop = agent.scrollTop = events.scrollTop = find("body").scrollTop = 0;
  }

  function schedule(running) {
    clearTimeout(timer);
    timer = running ? setTimeout(() => move(index + 1, true), Number(delay.value) * 1000) : null;
    play.textContent = running ? "Pauza" : index === last && last > 0 ? "Od začátku" : "Přehrát";
  }

  function move(to, autoplay = false) {
    index = Math.max(0, Math.min(last, to));
    render();
    schedule(autoplay && index < last);
  }

  function toggle() {
    if (timer !== null) schedule(false);
    else if (index === last) move(0, true);
    else schedule(true);
  }

  find("source").textContent = comparing ? source : source + " · Režim " + mode;
  seek.max = frames.length;
  play.disabled = seek.disabled = delay.disabled = last === 0;
  find("prev").onclick = () => move(index - 1);
  find("next").onclick = () => move(index + 1);
  play.onclick = toggle;
  seek.oninput = () => move(Number(seek.value) - 1);
  delay.onchange = () => schedule(timer !== null);
  player.onkeydown = e => {
    if (e.target.matches("input, select") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "ArrowRight") move(index + 1);
    else if (e.key === "ArrowLeft") move(index - 1);
    else if (e.key === "Escape" && player.hasAttribute("popover")) closeWindow();
    else if (e.key === " " && e.target === player) toggle();
    else return;
    e.preventDefault();
    e.stopPropagation();
  };

  const full = find("full");
  function updateSize() {
    full.textContent = player.matches(":fullscreen, [popover]") ? "Zmenšit" : "Celá obrazovka";
    player.focus();
  }
  function closeWindow() {
    player.hidePopover();
    player.removeAttribute("popover");
    updateSize();
  }
  player.onfullscreenchange = updateSize;
  full.onclick = async () => {
    if (player.hasAttribute("popover")) return closeWindow();
    try {
      if (player.matches(":fullscreen")) await document.exitFullscreen();
      else await player.requestFullscreen();
    } catch {
      // Ve vestavěných prohlížečích bývá přechod na celou obrazovku zakázaný.
      if (player.showPopover && player.isConnected) {
        player.setAttribute("popover", "manual");
        player.showPopover();
        updateSize();
      } else {
        find("hint").textContent = "Prohlížeč nepovolil celou obrazovku. Zkus klávesu F11.";
      }
    }
  };
  move(0);
  return () => clearTimeout(timer);
}
