export default function ({parentElement: root, data}) {
  const get = id => root.querySelector("#" + id);
  const board = root.querySelector(".board"), map = get("map"), detail = get("detail");
  const colors = {potvrzeno: "#67dfbf", navrh: "#85b8ff", otevrene: "#ffbf78",
                  nahrazeno: "#a9b5ca", odmitnuto: "#ef9ba8", preskoceno: "#a9b5ca"};
  const active = ["potvrzeno", "navrh", "otevrene"];
  const frames = data.frames;
  let index = frames.length - 1, selection, zoom = 1, dx = 0, dy = 0, drag;
  let width, height, graph, nodes, main;
  const W = 276, gap = 86;
  const measure = document.createElement("canvas").getContext("2d");
  const color = n => n === main ? "#bfafff" : colors[n.status];
  const visible = n => get("archive").checked || active.includes(n.status);

  // Všechny texty včetně citací z cizího souboru zůstávají prostým textem i v exportu.
  function add(parent, tag, text, attrs = {}) {
    const el = parent.namespaceURI === "http://www.w3.org/2000/svg"
      ? document.createElementNS(parent.namespaceURI, tag) : document.createElement(tag);
    for (const [k,v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text !== null) el.textContent = text;
    parent.append(el);
    return el;
  }

  function wrap(text, font) {
    measure.font = font;
    const lines = [];
    let line = "";
    for (const word of text.trim().split(/\s+/)) {
      if (line && measure.measureText(line + " " + word).width > W - 36) {
        lines.push(line);
        line = "";
      }
      for (const ch of (line ? " " : "") + word) {
        if (measure.measureText(line + ch).width > W - 36) {
          lines.push(line);
          line = "";
        }
        line += ch;
      }
    }
    return [...lines, line];
  }

  // Záměr → oblasti → navázané odpovědi a předchozí verze. Neznámé nebo cyklické odkazy
  // z importu nesmí skrýt bod ani vytvořit nekonečnou větev.
  function layout() {
    const items = frames[index].nodes.filter(visible);
    nodes = new Map(items.map(item => [item.id, {...item, children: [], related: []}]));
    main = [...nodes.values()].find(n => n.category === "zamer" && n.status === "potvrzeno");
    if (!main) main = {text: "Záměr zatím nepotvrzený", kind: "Záměr", children: [], related: []};
    for (const n of nodes.values()) {
      for (const [id, label, inverse] of n.links) {
        const to = nodes.get(id);
        if (!to || to === n) continue;
        n.related.push([to, label]);
        to.related.push([n, inverse]);
      }
    }
    for (const n of nodes.values()) {
      if (n === main) continue;
      const parent = n.links.map(([id]) => nodes.get(id)).find(to => to && to !== main && !to.links.length);
      // Pouze odchozí vazba vede k rodiči. Ostatní jsou dostupné v detailu.
      (parent || main).children.push(n);
    }
    const all = [main, ...[...nodes.values()].filter(n => n !== main)];
    for (const n of all) {
      n.font = n === main ? "600 17px Segoe UI, sans-serif" : "500 15px Segoe UI, sans-serif";
      n.lines = wrap(n.text, n.font);
      n.h = 48 + n.lines.length * 20;
    }
    let depth = 0;
    function place(n, level, top) {
      depth = Math.max(depth, level);
      n.x = level * (W + gap) + 22;
      let y = top;
      for (const child of n.children) y += place(child, level + 1, y) + 14;
      const size = Math.max(n.h, y - top - 14);
      n.y = top + size / 2;
      return size;
    }
    height = place(main, 0, 20) + 40;
    width = 44 + W + depth * (W + gap);
    return all;
  }

  function drawNode(n) {
    const x = n.x, y = n.y - n.h / 2, ink = color(n);
    const group = add(graph, "g", null, {transform: "translate(" + x + " " + y + ")"});
    n.group = group;
    const primary = n === main;
    const label = primary ? "Hlavní záměr" : n.kind + "  ·  " + n.label;
    add(group, "rect", null, {width: W, height: n.h, rx: 14, fill: primary ? "#5342b7" : "#1c2535",
        stroke: ink, "stroke-width": 1.4, "stroke-dasharray": primary || n.status === "potvrzeno" ? "none" : "6 4"});
    add(group, "circle", null, {cx: 21, cy: 21, r: 4, fill: primary ? "#fff" : ink});
    add(group, "text", label, {x: 32, y: 25, fill: primary ? "#edeaff" : ink, "font-size": 13, "font-weight": 600});
    n.lines.forEach((s, i) => add(group, "text", s, {x: 17, y: 48 + i * 20, fill: "#f6f7ff", style: "font:" + n.font}));
    if (!n.id) return;
    group.setAttribute("role", "button");
    group.setAttribute("tabindex", "0");
    group.setAttribute("aria-label", label + " — " + n.text);
    group.onclick = () => select(n);
    n.row = add(get("list"), "button", null);
    n.row.style.setProperty("--color", ink);
    add(n.row, "b", label);
    n.row.append(document.createTextNode(n.text));
    n.row.onclick = () => select(n);
    group.onkeydown = e => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        select(n);
      }
    };
  }

  function select(n) {
    selection = n?.id;
    const highlighted = new Set(n?.related.map(([to]) => to));
    for (const item of nodes.values()) {
      const current = item === n;
      item.row.setAttribute("aria-pressed", current);
      item.group.setAttribute("aria-pressed", current);
      item.group.querySelector("rect").setAttribute("stroke-width", current ? 3.5 : highlighted.has(item) ? 2 : 1.4);
      item.group.querySelector("rect").setAttribute("stroke", current ? "#fff" : color(item));
      if (item.edge) item.edge.setAttribute("stroke-width", current || highlighted.has(item) ? 3.5 : 2);
    }
    detail.replaceChildren();
    if (!n) {
      add(detail, "small", "Zkus jiný tah nebo zapni historii.");
      return;
    }
    detail.style.setProperty("--color", color(n));
    const subject = add(detail, "div", null);
    add(subject, "b", n.id + " · " + n.kind + " · " + n.label).style.color = color(n);
    add(subject, "div", n.text);
    const evidence = add(detail, "div", null);
    if (n.quote) {
      add(evidence, "b", "Citace uživatele");
      add(evidence, "div", "„" + n.quote + "“");
    } else {
      add(evidence, "b", "Souvislosti");
      if (n.status === "potvrzeno") add(evidence, "div", "Potvrzeno v panelu.");
      else if (!n.related.length) add(evidence, "div", "Bod nemá přímou vazbu na další zobrazené body.");
    }
    if (n.related.length) {
      const links = add(evidence, "div", null, {class: "links"});
      for (const [to, label] of n.related) {
        const button = add(links, "button", label + " " + to.id, {title: to.text});
        button.onclick = () => {
          select(to);
          if (board.classList.contains("listing")) {
            to.row.focus({preventScroll: true});
            get("list").scrollTop = to.row.offsetTop;
          } else {
            fit();
            to.group.focus({preventScroll: true});
          }
        };
      }
    }
    detail.scrollTop = 0;
  }

  function viewport() {
    const w = map.clientWidth, h = map.clientHeight;
    if (!w || !h) return;
    const scale = Math.min(w / width, Math.max(h - 46, 1) / height, 1.65) * zoom;
    graph.setAttribute("transform", "translate(" + ((w-width*scale)/2+dx) + " " +
      ((h-38-height*scale)/2+dy) + ") scale(" + scale + ")");
    get("fit").textContent = Math.round(zoom * 100) + " %";
  }
  function fit() { dx = dy = 0; zoom = 1; viewport(); }
  function magnify(ratio) { zoom = Math.min(12, Math.max(.5, zoom * ratio)); viewport(); }

  function render() {
    const all = layout();
    map.replaceChildren();
    get("list").replaceChildren();
    graph = add(map, "g", null, {"font-family": "Segoe UI, sans-serif"});
    for (const parent of all) {
      for (const n of parent.children) {
        const x = parent.x + W, mid = x + gap / 2;
        n.edge = add(graph, "path", null, {d: "M" + x + " " + parent.y + " C" + mid + " " + parent.y +
          " " + mid + " " + n.y + " " + n.x + " " + n.y, fill: "none", stroke: color(n),
          "stroke-dasharray": active.includes(n.status) ? "none" : "5 5"});
      }
    }
    if (nodes.size) all.forEach(drawNode);
    get("empty").hidden = !!nodes.size;
    get("save").disabled = !nodes.size;
    const legend = get("legend");
    legend.replaceChildren();
    for (const status of Object.keys(colors)) {
      const group = all.filter(n => n.status === status);
      if (group.length) add(legend, "span", group[0].label + " " + group.length).style.setProperty("--color", colors[status]);
    }
    Array.from(get("steps").children).forEach((el, i) => el.setAttribute("aria-pressed", i === index));
    select(nodes.get(selection) || [...nodes.values()].find(n => n.status === "potvrzeno" && n.related.length)
           || nodes.get(main.id) || nodes.values().next().value);
    fit();
  }

  get("steps").replaceChildren();
  frames.forEach((frame, i) => {
    const btn = add(get("steps"), "button", frame.label);
    btn.onclick = () => { index = i; render(); };
  });
  get("source").textContent = data.source;
  function showList(enabled) {
    board.classList.toggle("listing", enabled);
    get("listToggle").setAttribute("aria-pressed", enabled);
    get("listToggle").textContent = enabled ? "Zobrazit mapu" : "Seznam";
    if (!enabled) fit();
  }
  get("listToggle").onclick = () => showList(!board.classList.contains("listing"));
  get("archive").onchange = render;
  get("more").onclick = () => magnify(1.25);
  get("less").onclick = () => magnify(.8);
  get("fit").onclick = fit;
  map.onwheel = e => {
    if (e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    magnify(e.deltaY < 0 ? 1.15 : 1/1.15);
  };
  map.onpointerdown = e => {
    if (e.target.closest("g[role]")) return;
    map.setPointerCapture(e.pointerId);
    drag = [e.clientX - dx, e.clientY - dy];
  };
  map.onpointermove = e => {
    if (drag) { dx = e.clientX - drag[0]; dy = e.clientY - drag[1]; viewport(); }
  };
  map.onlostpointercapture = () => { drag = null; };

  get("save").onclick = () => {
    const copy = map.cloneNode(false);
    copy.setAttribute("viewBox", "0 0 " + width + " " + height);
    copy.setAttribute("width", width);
    copy.setAttribute("height", height);
    add(copy, "rect", null, {width, height, fill: "#111621"});
    const drawing = graph.cloneNode(true);
    drawing.removeAttribute("transform");
    copy.append(drawing);
    const blob = new Blob([new XMLSerializer().serializeToString(copy)], {type: "image/svg+xml"});
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "mapa-zameru-" + (index + 1) + ".svg";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };

  function resizeLabel() {
    get("full").querySelector("span").textContent = board.matches(":fullscreen, [popover]") ? "Zmenšit" : "Celá obrazovka";
    fit();
  }
  board.onfullscreenchange = resizeLabel;
  get("full").onclick = async () => {
    if (board.hasAttribute("popover")) {
      board.hidePopover();
      board.removeAttribute("popover");
      resizeLabel();
    } else if (board.matches(":fullscreen")) await document.exitFullscreen();
    else {
      try { await board.requestFullscreen(); }
      catch {
        if (!board.showPopover) { get("source").textContent = "Pro celou obrazovku použij F11."; return; }
        board.setAttribute("popover", "manual");
        board.showPopover();
        resizeLabel();
      }
    }
  };
  board.onkeydown = e => {
    if (e.key === "Escape" && board.hasAttribute("popover")) get("full").click();
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      const next = index + (e.key === "ArrowRight" ? 1 : -1);
      if (frames[next]) { e.preventDefault(); get("steps").children[next].click(); }
    }
  };
  render();
  showList(board.clientWidth > 0 && board.clientWidth < 610);
  const observer = new ResizeObserver(viewport);
  observer.observe(map);
  return () => observer.disconnect();
}
