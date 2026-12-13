export default function ({parentElement: root, data, setTriggerValue}) {
  const box = root.querySelector(".tree");
  // SVG sestavuje server, všechny názvy jsou escapované jako text.
  const svg = new DOMParser().parseFromString(data.svg, "image/svg+xml").documentElement;
  box.replaceChildren(document.importNode(svg, true));
  const graph = box.querySelector("svg");
  if (!graph) return;
  const active = graph.querySelector('[data-path="' + data.active + '"]');
  for (const node of graph.querySelectorAll("[data-path]")) {
    const id = Number(node.dataset.path);
    node.setAttribute("aria-pressed", String(node === active));
    node.onclick = () => {
      if (!data.disabled && node !== active) setTriggerValue("pick", id);
    };
    node.onkeydown = e => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); node.onclick(); }
    };
  }
  function focus() {
    if (!active || !box.clientWidth) return;
    const rect = active.getBoundingClientRect(), parent = box.getBoundingClientRect();
    box.scrollLeft += rect.left - parent.left + (rect.width - box.clientWidth) / 2;
    box.scrollTop += rect.top - parent.top + (rect.height - box.clientHeight) / 2;
  }
  const observer = new ResizeObserver(focus);
  observer.observe(box);
  return () => observer.disconnect();
}
