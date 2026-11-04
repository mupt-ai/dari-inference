import { useId, useLayoutEffect, useRef, useState } from "react";

/*
 * Text underlined in the page's green, drawn rather than left to the browser. Where a letter's
 * tail dips through the line (the g in "Done Right"), the line keeps the same distance from the
 * ink all the way around it, so the gap is a clean arc following the letter rather than a square
 * cut. It is all vector: a line, masked by the letters grown by that distance with round joins,
 * so it stays sharp at any zoom.
 */

/** The line's thickness in pixels, and in em its distance below the baseline and its clearance from the ink. */
const THICK = 1.5;
const BELOW = 0.08;
const CLEAR = 0.06;

type Shape = { width: number; top: number; baseline: number; size: number; font: string; weight: string; letters: { ch: string; x: number }[] };

export function Underlined({ text }: { text: string }) {
  const mark = useRef<HTMLSpanElement>(null);
  const base = useRef<HTMLSpanElement>(null);
  const [shape, setShape] = useState<Shape | null>(null);
  const cut = `dc-cut-${useId().replace(/:/g, "")}`;

  useLayoutEffect(() => {
    const el = mark.current!;
    const measure = () => {
      // Measured against the page's font, never a fallback it is about to swap out.
      if (document.fonts.status !== "loaded") return;
      const style = getComputedStyle(el);
      const size = parseFloat(style.fontSize);
      const box = el.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      // The baseline: an empty inline-block sits on it. The line's top lands on a device pixel.
      const baseline = base.current!.getBoundingClientRect().bottom - box.top;
      const top = Math.round((box.top + baseline + BELOW * size) * dpr) / dpr - box.top;
      const node = el.firstChild as Text;
      const range = document.createRange();
      const letters = [...text].flatMap((ch, i) => {
        if (ch === " ") return [];
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        return [{ ch, x: range.getBoundingClientRect().left - box.left }];
      });
      setShape({ width: box.width, top, baseline, size, font: style.fontFamily, weight: style.fontWeight, letters });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    void document.fonts.ready.then(measure);
    return () => observer.disconnect();
  }, [text]);

  return (
    <span ref={mark} className="dc-underlined">
      {text}
      <span ref={base} className="dc-baseline" />
      {shape && (
        <svg className="dc-underline" width={shape.width} height={shape.top + THICK} aria-hidden="true">
          <mask id={cut} maskUnits="userSpaceOnUse" x={0} y={0} width={shape.width} height={shape.top + THICK}>
            <rect width={shape.width} height={shape.top + THICK} fill="#fff" />
            <text
              fontFamily={shape.font}
              fontWeight={shape.weight}
              fontSize={shape.size}
              fill="#000"
              stroke="#000"
              strokeWidth={CLEAR * shape.size * 2}
              strokeLinejoin="round"
            >
              {shape.letters.map((l, i) => (
                <tspan key={i} x={l.x} y={shape.baseline}>
                  {l.ch}
                </tspan>
              ))}
            </text>
          </mask>
          <rect y={shape.top} width={shape.width} height={THICK} mask={`url(#${cut})`} />
        </svg>
      )}
    </span>
  );
}
