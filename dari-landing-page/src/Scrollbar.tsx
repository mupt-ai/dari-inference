import { type PointerEvent, useEffect, useRef, useState } from "react";

/**
 * The page's own scrollbar, in place of the browser's (hidden in styles.css): a thin bar on the
 * right edge in the site's grey, which widens under the pointer and turns green while dragged.
 * Drag it, or click above or below it to jump there; the wheel, keys and touch scroll the page as
 * usual. On touch screens it only shows the position (styles.css), and a touch that lands on it
 * anyway never jumps the page. It hides when the page fits the window.
 */
export function Scrollbar() {
  const track = useRef<HTMLDivElement>(null);
  const thumb = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);

  /** The window's height, the page's, and the thumb's: how far the page and the thumb can move. */
  const sizes = () => {
    const view = window.innerHeight;
    const total = document.documentElement.scrollHeight;
    const size = Math.max(32, (view / total) * view);
    return { view, total, size, range: total - view, travel: view - size };
  };

  useEffect(() => {
    let frame = 0;
    const place = () => {
      frame = 0;
      const { view, total, size, range, travel } = sizes();
      track.current!.hidden = total <= view + 1;
      thumb.current!.style.height = `${size}px`;
      thumb.current!.style.transform = `translateY(${range > 0 ? (window.scrollY / range) * travel : 0}px)`;
    };
    const queue = () => {
      if (!frame) frame = requestAnimationFrame(place);
    };
    place();
    window.addEventListener("scroll", queue, { passive: true });
    window.addEventListener("resize", queue);
    const grows = new ResizeObserver(queue);
    grows.observe(document.body);
    return () => {
      window.removeEventListener("scroll", queue);
      window.removeEventListener("resize", queue);
      grows.disconnect();
      cancelAnimationFrame(frame);
    };
  }, []);

  /** Drags the thumb: the page follows the pointer, at the page's scale. */
  const grab = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const [from, start] = [e.clientY, window.scrollY];
    const { range, travel } = sizes();
    setDragging(true);
    const move = (m: globalThis.PointerEvent) => window.scrollTo({ top: start + ((m.clientY - from) / travel) * range, behavior: "instant" });
    const drop = () => {
      setDragging(false);
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", drop);
      el.removeEventListener("pointercancel", drop);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", drop);
    el.addEventListener("pointercancel", drop);
  };

  /** A click on the track brings the thumb's middle to it. Only a mouse's main button: a touch there is the page's. */
  const jump = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    e.preventDefault();
    const { size, range, travel } = sizes();
    window.scrollTo({ top: ((e.clientY - size / 2) / travel) * range, behavior: "smooth" });
  };

  return (
    <div ref={track} className="sb" aria-hidden="true" data-dragging={dragging || undefined} onPointerDown={jump}>
      <div ref={thumb} className="sb-thumb" onPointerDown={grab} />
    </div>
  );
}
