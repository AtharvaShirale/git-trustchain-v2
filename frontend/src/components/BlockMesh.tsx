import { useEffect, useRef } from "react";

type Point = [number, number];
const blocks = [
  [.14, .31, 43, "66,133,244"], [.31, .2, 27, "121,80,199"],
  [.49, .36, 58, "66,133,244"], [.73, .17, 39, "121,80,199"],
  [.83, .38, 47, "66,133,244"], [.30, .61, 49, "121,80,199"],
  [.62, .65, 57, "66,133,244"], [.88, .71, 33, "251,188,5"],
  [.12, .8, 33, "66,133,244"], [.47, .87, 32, "121,80,199"],
  [.57, .13, 24, "66,133,244"], [.69, .46, 23, "66,133,244"],
] as const;
const edges = [[0,1],[0,2],[0,5],[1,10],[1,2],[2,3],[2,5],[2,6],[2,11],[3,4],[3,10],
  [4,7],[4,11],[5,6],[5,8],[5,9],[6,7],[6,9],[6,11],[8,9]];
const rgba = (color: string, opacity: number) => `rgba(${color},${opacity})`;

export function BlockMesh() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    let width = 0, height = 0, frame = 0;
    let visible = false;
    let previousStamp: number | null = null;
    let elapsed = 0;
    let pointer: Point = [0, 0];
    let offset: Point = [0, 0];
    const polygon = (points: Point[], fill: string | CanvasGradient, stroke: string) => {
      context.beginPath();
      points.forEach(([x, y], i) => i === 0 ? context.moveTo(x, y) : context.lineTo(x, y));
      context.closePath();
      context.fillStyle = fill;
      context.fill();
      context.strokeStyle = stroke;
      context.stroke();
    };
    const dot = (x: number, y: number, radius: number, fill: string | CanvasGradient) => {
      context.beginPath();
      context.arc(x, y, radius, 0, Math.PI * 2);
      context.fillStyle = fill;
      context.fill();
    };
    const draw = (delta = 0) => {
      const still = reduced.matches;
      const t = still ? 3.8 : elapsed;
      const scale = Math.min(width / 690, height / 427);
      context.clearRect(0, 0, width, height);
      if (!width || !height) return;
      const ease = 1 - Math.exp(-delta * 2.7);
      offset = still ? [0, 0] : [offset[0] + (pointer[0] - offset[0]) * ease, offset[1] + (pointer[1] - offset[1]) * ease];
      const nodes = blocks.map(([px, py, size, color], i) => {
        const depth = size / 58;
        return {
          x: px * width + offset[0] * depth,
          y: py * height + offset[1] * depth + Math.sin(t * .77 + i * 1.4) * 4 * scale,
          s: size * scale, color, flash: 0,
        };
      });
      edges.forEach(([from, to], index) => {
        const travel = t / (4.4 + (index % 5) * .70) + index * .37;
        const cycle = travel % 1;
        const reverse = Math.floor(travel) % 2 !== 0;
        const a = nodes[from], b = nodes[to];
        const ay = a.y + a.s * .42, by = b.y + b.s * .42;
        const dx = b.x - a.x, dy = by - ay;
        const bend = (index % 2 ? -1 : 1) * 14 * scale;
        const cx = a.x + dx * .5, cy = ay + dy * .5 + bend;
        context.beginPath();
        context.moveTo(a.x, ay);
        context.quadraticCurveTo(cx, cy, b.x, by);
        context.lineWidth = 1;
        context.strokeStyle = rgba(index % 3 ? "66,133,244" : "121,80,199", .43);
        context.stroke();
        const travelEnd = .84;
        if (cycle >= travelEnd) {
          const arrival = (reverse ? a : b);
          const pulse = .48 * Math.sin(Math.PI * (cycle - travelEnd) / (1 - travelEnd)) ** 2;
          arrival.flash = Math.max(arrival.flash, pulse);
          return;
        }
        const p = cycle / travelEnd;
        const opacity = Math.min(1, p / .09, (1 - p) / .11);
        for (let trail = 2; trail >= 0; trail--) {
          const position = Math.max(0, p - trail * .05);
          const f = reverse ? 1 - position : position, g = 1 - f;
          const x = g * g * a.x + 2 * g * f * cx + f * f * b.x;
          const y = g * g * ay + 2 * g * f * cy + f * f * by;
          const color = index % 7 === 0 ? "251,188,5" : index % 3 ? "66,133,244" : "121,80,199";
          const glow = context.createRadialGradient(x, y, 0, x, y, Math.max(1, 14 * scale));
          glow.addColorStop(0, rgba(color, (.58 - trail * .15) * opacity));
          glow.addColorStop(1, rgba(color, 0));
          dot(x, y, 14 * scale, glow);
          dot(x, y, (3.8 - trail * .70) * scale, rgba(color, (.95 - trail * .21) * opacity));
          if (!trail) dot(x - scale, y - scale, 1.05 * scale, rgba("255,255,255", opacity));
        }
      });
      nodes.sort((a, b) => a.y - b.y).forEach(({ x, y, s, color, flash }, i) => {
        const h = s * .78;
        const glow = context.createRadialGradient(x, y + h, 0, x, y + h, s * 1.9);
        glow.addColorStop(0, rgba(color, .23 + flash * .28));
        glow.addColorStop(1, rgba(color, 0));
        dot(x, y + h, s * 1.9, glow);
        const left: Point = [x - s, y], top: Point = [x, y - s * .48];
        const right: Point = [x + s, y], center: Point = [x, y + s * .49];
        const bottom: Point = [x, center[1] + h];
        const face = context.createLinearGradient(x, y, x, y + h * 1.5);
        face.addColorStop(0, rgba(color, .85 + flash * .13));
        face.addColorStop(.48, rgba(color, .55 + flash * .24));
        face.addColorStop(1, rgba(color, .16));
        const side = context.createLinearGradient(x + s, y, x, y + h * 1.5);
        side.addColorStop(0, rgba(color, .70 + flash * .22));
        side.addColorStop(1, rgba(color, .25));
        const lid = context.createLinearGradient(x, top[1], x, center[1]);
        lid.addColorStop(0, "rgba(255,255,255,.84)");
        lid.addColorStop(1, rgba(color, .85 + flash * .14));
        context.save();
        context.shadowColor = rgba(color, .54 + flash * .24);
        context.shadowBlur = s * .13;
        context.lineWidth = Math.max(.8, scale);
        polygon([left, center, bottom, [x - s, y + h]], face, "rgba(255,255,255,.85)");
        polygon([center, right, [x + s, y + h], bottom], side, "rgba(255,255,255,.93)");
        polygon([left, top, right, center], lid, "rgba(255,255,255,.98)");
        context.restore();
        for (let j = 0; j < 3; j++) {
          const f = .18 + j * .16;
          dot(x - s * f, y + h * .56 + s * .49 * (1 - f), Math.max(.65, s * .037),
            `rgba(255,255,255,${.45 + .4 * Math.sin(t * 2.2 + i + j) ** 2})`);
        }
      });
    };
    const animate = (stamp: number) => {
      const delta = previousStamp === null ? 0 : Math.min(.05, (stamp - previousStamp) / 1000);
      previousStamp = stamp;
      elapsed += delta;
      draw(delta);
      frame = requestAnimationFrame(animate);
    };
    const update = () => {
      cancelAnimationFrame(frame);
      previousStamp = null;
      if (visible && !document.hidden && !reduced.matches) frame = requestAnimationFrame(animate);
      else if (visible) draw();
    };
    const resize = new ResizeObserver(() => {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (visible) draw();
    });
    const intersection = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); });
    const move = (event: PointerEvent) => {
      const box = canvas.getBoundingClientRect();
      if (width && height) pointer = [((event.clientX - box.left) / width - .5) * 13, ((event.clientY - box.top) / height - .5) * 8];
    };
    const reset = () => { pointer = [0, 0]; };
    resize.observe(canvas);
    intersection.observe(canvas);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerleave", reset);
    reduced.addEventListener("change", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      intersection.disconnect();
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerleave", reset);
      reduced.removeEventListener("change", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);
  return <canvas ref={ref} className="block-mesh" aria-hidden="true" />;
}
